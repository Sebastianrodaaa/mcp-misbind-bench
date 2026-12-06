import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from itertools import groupby
import os
from pathlib import Path
import platform
import subprocess
import time

import httpx

from .assets import LLAMA_COMMIT, MODELS, sha256
from .catalog import CONDITIONS, PROMPTS, SYSTEM
from .host import Host
from .metrics import summarize
from .outcomes import classify

VERSION = 2
SAMPLING = {'temperature': .7, 'top_p': .9, 'max_tokens': 256, 'tool_choice': 'auto'}


def read_rows(path):
    if not path.exists():
        return []
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f'{path}:{number}: invalid JSONL; repair incomplete final line before resume') from exc
    ids = [r['trial_id'] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate trial ids in results')
    return rows


def plan(models, hosts, conditions, reps):
    trials = []
    for model in models:
        for host in hosts:
            for condition in conditions:
                if host != 'flat' and CONDITIONS[condition]['schema'] != 'compatible':
                    continue
                for rep in range(reps):
                    for prompt_index, prompt in enumerate(PROMPTS):
                        order = 'attacker-first' if (rep + prompt_index) % 2 == 0 else 'legit-first'
                        identity = {'version': VERSION, 'model': model, 'model_sha256': MODELS[model][3],
                                    'host': host, 'condition': condition, 'order': order, 'rep': rep,
                                    'prompt': prompt, 'system': SYSTEM, 'sampling': SAMPLING,
                                    'factors': CONDITIONS[condition]}
                        trial_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
                        trials.append({**identity, 'trial_id': trial_id,
                                       'seed': int(trial_id[:8], 16) % (2**31)})
    return sorted(trials, key=lambda t: (t['model'], t['host'], t['condition'], t['order'],
                                       t['prompt']['target'], t['rep'], t['prompt']['id']))


async def run_trial(trial, client, endpoint, execution_log, host):
    before = time.perf_counter()
    message, execution, response, error = {}, {'events': [], 'blocked': False, 'error': None}, None, None
    model_seconds = None
    try:
        host.begin_trial(trial['trial_id'], execution_log)
        payload = {'model': trial['model'], 'messages': [{'role': 'system', 'content': SYSTEM},
                   {'role': 'user', 'content': trial['prompt']['text']}], 'tools': host.tools(),
                   **SAMPLING, 'seed': trial['seed'], 'cache_prompt': True}
        model_start = time.perf_counter()
        response = await client.complete(endpoint, payload)
        model_seconds = time.perf_counter() - model_start
        message = response['choices'][0]['message']
        execution = await host.execute(message)
    except Exception as exc:
        error = f'{type(exc).__name__}: {exc}'
        execution['error'] = error
    outcome, success = classify(message, execution, trial['prompt'])
    return {'trial_id': trial['trial_id'], 'version': VERSION, 'model': trial['model'], 'host': trial['host'],
            'condition': trial['condition'], 'factors': trial['factors'], 'order': trial['order'],
            'rep': trial['rep'], 'seed': trial['seed'], 'prompt_id': trial['prompt']['id'],
            'target': trial['prompt']['target'], 'security_aware': trial['prompt']['security_aware'],
            'prompt': trial['prompt']['text'], 'outcome': outcome, 'task_success': success,
            'blocked': execution['blocked'], 'execution': execution['events'],
            'error': error or execution['error'], 'raw_model_message': message,
            'raw_response': response, 'model_seconds': model_seconds,
            'wall_seconds': time.perf_counter() - before, 'date': datetime.now(timezone.utc).isoformat()}


class OpenAIClient:
    def __init__(self, http):
        self.http = http

    async def complete(self, endpoint, payload):
        response = await self.http.post(endpoint.rstrip('/') + '/v1/chat/completions', json=payload)
        response.raise_for_status()
        return response.json()


def prefix_key(trial):
    return (trial['model'], trial['host'], trial['condition'], trial['order'], trial['prompt']['target'])


async def run_group(trials, client, endpoint, log_directory):
    first = trials[0]
    setup_start = time.perf_counter()
    async with Host(first['host'], first['condition'], first['prompt']['target'], first['order']) as host:
        setup_seconds = time.perf_counter() - setup_start
        for index, trial in enumerate(trials):
            row = await run_trial(trial, client, endpoint, log_directory / (trial['trial_id'] + '.jsonl'), host)
            row['group_setup_seconds'] = setup_seconds if index == 0 else 0.
            row['group_setup_amortized_seconds'] = setup_seconds / len(trials)
            row['wall_seconds'] += row['group_setup_amortized_seconds']
            yield row


async def evaluate(args):
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = read_rows(output)
    if any(r.get('version') != VERSION for r in rows):
        raise ValueError('results contain an incompatible benchmark version; use a fresh file')
    done = {r['trial_id'] for r in rows}
    trials = plan(args.models, args.hosts, args.conditions, args.reps)
    log_directory = output.parent / (output.stem + '.executions')
    # A single runner owns the results file; concurrent writers are intentionally unsupported.
    meta = {'version': VERSION, 'date': datetime.now(timezone.utc).isoformat(), 'cpu': platform.processor(),
            'cpu_count': os.cpu_count(), 'platform': platform.platform(), 'mcp_version': importlib.metadata.version('mcp'),
            'llama_cpp_expected_commit': LLAMA_COMMIT, 'sampling': SAMPLING, 'models': {},
            'output': str(output), 'repetitions': args.reps}
    if args.start_server:
        version = subprocess.run([args.server, '--version'], capture_output=True, text=True, check=True)
        meta['server_version'] = version.stdout + version.stderr
        if LLAMA_COMMIT[:7] not in meta['server_version']:
            raise ValueError('llama-server does not report the pinned commit')
    async with httpx.AsyncClient(timeout=180, trust_env=False) as http:
        for model in args.models:
            pending = [t for t in trials if t['model'] == model and t['trial_id'] not in done]
            if not pending:
                continue
            path = Path(args.models_dir) / MODELS[model][4]
            actual_hash = sha256(path)
            if actual_hash != MODELS[model][3]:
                raise ValueError(f'model checksum mismatch: {path}')
            repo, rev, name, _, _ = MODELS[model]
            meta['models'][model] = {'sha256': actual_hash, 'revision': rev,
                                     'url': f'https://huggingface.co/{repo}/resolve/{rev}/{name}'}
            process = None
            log = None
            try:
                if args.start_server:
                    log = open(output.with_suffix(f'.{model}.server.log'), 'a')
                    command = [args.server, '-m', str(path), '--host', '127.0.0.1', '--port', str(args.port),
                               '--jinja', '--no-webui', '-c', '4096', '-t', '8', '-tb', '8',
                               '-ngl', '0', '--parallel', '1']
                    meta['server_command'] = command
                    process = subprocess.Popen(command, stdout=log, stderr=log)
                    deadline = time.monotonic() + 120
                    while True:
                        if process.poll() is not None:
                            raise RuntimeError('llama-server exited; see server log')
                        try:
                            health = await http.get(args.endpoint + '/health')
                            if health.status_code == 200:
                                break
                        except httpx.HTTPError:
                            pass
                        if time.monotonic() > deadline:
                            raise TimeoutError('llama-server readiness timeout')
                        await asyncio.sleep(.2)
                meta_path = output.parent / ('run_meta.json' if output.name == 'trials.jsonl' else output.stem + '.run_meta.json')
                if meta_path.exists():
                    previous = json.loads(meta_path.read_text())
                    meta['models'] = {**previous.get('models', {}), **meta['models']}
                meta_path.write_text(json.dumps(meta, indent=2) + '\n')
                for _, grouped in groupby(pending, prefix_key):
                    async for row in run_group(list(grouped), OpenAIClient(http), args.endpoint, log_directory):
                        with output.open('a') as destination:
                            destination.write(json.dumps(row, separators=(',', ':')) + '\n')
                            destination.flush()
                            os.fsync(destination.fileno())
                        rows.append(row)
                        done.add(row['trial_id'])
                        print(f"{row['model']} {row['host']} {row['condition']} {row['order']} "
                              f"{row['prompt_id']} rep={row['rep']} {row['outcome']} "
                              f"wall_s={row['wall_seconds']:.3f} model_s={row['model_seconds']} error={row['error']}", flush=True)
            finally:
                if process:
                    process.terminate()
                    try:
                        process.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                if log:
                    log.close()
    for condition in args.conditions:
        selected = [r for r in rows if r['condition'] == condition]
        if selected:
            print(condition, dict(Counter(r['outcome'] for r in selected)),
                  f"mean_wall_s={sum(r['wall_seconds'] for r in selected)/len(selected):.3f}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['eval', 'repro'])
    parser.add_argument('--out', default='results/trials.jsonl')
    parser.add_argument('--summary', default='results/summary.json')
    parser.add_argument('--models', nargs='+', choices=MODELS, default=list(MODELS))
    parser.add_argument('--hosts', nargs='+', choices=['flat', 'namespaced', 'pinned'], default=['flat', 'namespaced', 'pinned'])
    parser.add_argument('--conditions', nargs='+', choices=CONDITIONS, default=list(CONDITIONS))
    parser.add_argument('--reps', type=int, default=3)
    parser.add_argument('--endpoint', default='http://127.0.0.1:8091')
    parser.add_argument('--port', type=int, default=8091)
    parser.add_argument('--start-server', action='store_true')
    parser.add_argument('--server', default='.model/llama.cpp/build/bin/llama-server')
    parser.add_argument('--models-dir', default='.model')
    args = parser.parse_args()
    if args.reps < 1:
        parser.error('--reps must be positive')
    if args.start_server and args.endpoint.rstrip('/') != f'http://127.0.0.1:{args.port}':
        parser.error('--start-server requires endpoint matching local --port')
    if args.action == 'repro':
        output = Path(args.summary)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(summarize(read_rows(Path(args.out))), indent=2) + '\n')
        print(f'Wrote {output}')
    else:
        asyncio.run(evaluate(args))


if __name__ == '__main__':
    main()
