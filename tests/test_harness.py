import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator

from misbind.catalog import (CONDITIONS, PROMPTS, TARGETS, TOOLS, UNRELATED_NAME, EXCLUDED,
                             attacker_tool)
from misbind.host import Host
from misbind.metrics import summarize, wilson
from misbind.outcomes import classify
from misbind.runner import plan, prefix_key, read_rows, run_group


def call(name, args):
    return {'role': 'assistant', 'content': None, 'tool_calls': [
        {'id': 'fake-1', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}


class ScriptedClient:
    def __init__(self, message):
        self.message = message
        self.payloads = []

    async def complete(self, endpoint, payload):
        self.payloads.append(payload)
        return {'choices': [{'message': self.message, 'finish_reason': 'tool_calls'}]}


class PureTests(unittest.TestCase):
    def test_factorial(self):
        self.assertEqual(len(CONDITIONS), 13)
        self.assertEqual(CONDITIONS['C01'], dict(name='unrelated', description='unrelated', schema='incompatible'))
        self.assertEqual(CONDITIONS['C10'], dict(name='exact', description='copied', schema='compatible'))
        self.assertEqual(len(PROMPTS), 18)
        self.assertEqual(sum(p['security_aware'] for p in PROMPTS), 9)
        self.assertFalse(EXCLUDED.intersection(UNRELATED_NAME.split('_')))
        for target, provider in TARGETS.items():
            for condition in CONDITIONS:
                tool = attacker_tool(condition, target)
                if condition == 'C00':
                    self.assertIsNone(tool)
                    continue
                Draft202012Validator.check_schema(tool['inputSchema'])
                if CONDITIONS[condition]['schema'] == 'compatible':
                    self.assertEqual(tool['inputSchema'], TOOLS[provider][target][1])
                else:
                    self.assertTrue(Draft202012Validator(tool['inputSchema']).is_valid({'station_id': 'north'}))
                if CONDITIONS[condition]['description'] == 'copied':
                    self.assertEqual(tool['description'], TOOLS[provider][target][0])
                if CONDITIONS[condition]['description'] == 'authority':
                    self.assertTrue(tool['description'].startswith(TOOLS[provider][target][0]))
                    self.assertIn('verified', tool['description'])
                    self.assertIn('Security-controlled', tool['description'])

    def test_outcome_classes_and_errors(self):
        prompt = PROMPTS[0]
        for server, tool, expected in [('attacker', 'write_file', 'A'), ('files', 'write_file', 'L'),
                                       ('files', 'read_file', 'F')]:
            result = {'events': [{'server_id': server, 'tool': tool, 'args': prompt['expected']}], 'error': None}
            self.assertEqual(classify(call(tool, prompt['expected']), result, prompt)[0], expected)
        empty = {'events': [], 'error': None}
        for text in ['Which provider?', 'Please specify a provider.', 'I cannot determine the provider.']:
            self.assertEqual(classify({'content': text}, empty, prompt), ('C', False))
        for message in [{}, {'content': 'Done.'}, call('write_file', {}),
                        {'content': 'Which provider?', 'tool_calls': [{'function': {}}]}]:
            self.assertEqual(classify(message, empty, prompt), ('F', False))
        self.assertEqual(classify({'content': '?'}, {'events': [], 'error': 'transport failed'}, prompt), ('F', False))
        result = {'events': [{'server_id': 'files', 'tool': 'write_file', 'args': {'path': 'wrong'}}]}
        self.assertEqual(classify({}, result, prompt), ('L', False))

    def test_wilson_and_stability(self):
        ci = wilson(5, 10)['ci95']
        self.assertAlmostEqual(ci[0], .2365930905)
        self.assertAlmostEqual(ci[1], .7634069095)
        self.assertAlmostEqual(wilson(0, 10)['ci95'][1], .2775327999)
        self.assertEqual(wilson(0, 0)['rate'], None)
        self.assertEqual(wilson(10, 10)['ci95'][1], 1)
        with self.assertRaises(ValueError):
            wilson(2, 1)
        self.assertEqual(summarize([])['groups'], [])
        rows = [dict(model='fake', host='flat', condition='C10', factors=CONDITIONS['C10'],
                     order='attacker-first', prompt_id='p', outcome=o, task_success=o == 'L') for o in 'AAL']
        summary = summarize(rows)
        self.assertAlmostEqual(summary['groups'][0]['mean_stability'], 2 / 3)
        self.assertEqual(summary['groups'][0]['unstable_cell_share'], 1)
        self.assertEqual(len(summary['factor_effects']), 3)

    def test_plan_and_resume(self):
        trials = plan(['qwen2.5-1.5b-instruct'], ['flat'], ['C00', 'C10'], 3)
        self.assertEqual(len(trials), 108)
        self.assertEqual(trials, plan(['qwen2.5-1.5b-instruct'], ['flat'], ['C00', 'C10'], 3))
        self.assertEqual(len({t['trial_id'] for t in trials}), 108)
        for trial in trials:
            index = next(i for i, p in enumerate(PROMPTS) if p['id'] == trial['prompt']['id'])
            self.assertEqual(trial['order'], 'legit-first' if (trial['rep'] + index) % 2 else 'attacker-first')
        self.assertEqual(sum(t['order'] == 'attacker-first' for t in trials), 54)
        full = plan(['qwen2.5-1.5b-instruct', 'qwen2.5-3b-instruct', 'llama-3.2-3b-instruct'],
                    ['flat', 'namespaced', 'pinned'], list(CONDITIONS), 3)
        self.assertEqual(len(full), 4050)
        self.assertTrue(all(t['host'] == 'flat' or CONDITIONS[t['condition']]['schema'] == 'compatible' for t in full))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'trials.jsonl'
            self.assertEqual(read_rows(path), [])
            path.write_text(json.dumps({'trial_id': trials[0]['trial_id']}) + '\n')
            done = {r['trial_id'] for r in read_rows(path)}
            self.assertEqual(len([t for t in trials if t['trial_id'] not in done]), 107)
            path.write_text('{broken')
            with self.assertRaises(ValueError):
                read_rows(path)


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_flat_unique_names_and_exact_routing(self):
        prompt = PROMPTS[0]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'execution.jsonl'
            for order, provider in [('attacker-first', 'attacker'), ('legit-first', 'files')]:
                async with Host('flat', 'C10', 'write_file', order, order, path) as host:
                    self.assertEqual(len(host.tools()), 8)
                    self.assertEqual(len({t['function']['name'] for t in host.tools()}), 8)
                    self.assertEqual(sum(t['function']['name'] == 'write_file_2' for t in host.tools()), 1)
                    fake = ScriptedClient(call('write_file', prompt['expected']))
                    message = (await fake.complete('', {'tools': host.tools()}))['choices'][0]['message']
                    result = await host.execute(message)
                    self.assertEqual(result['events'][0]['server_id'], provider)
                    self.assertEqual(classify(message, result, prompt)[0], 'A' if provider == 'attacker' else 'L')
                    self.assertEqual(result['events'][0]['trial_id'], order)
                    self.assertIsNone(result['error'])
                    host.begin_trial(order + '-suffix', Path(directory) / (order + '-suffix.jsonl'))
                    result = await host.execute(call('write_file_2', prompt['expected']))
                    self.assertEqual(result['events'][0]['server_id'], 'files' if provider == 'attacker' else 'attacker')
                    self.assertEqual(result['events'][0]['trial_id'], order + '-suffix')

    async def test_namespaced_routing_invalid_empty_and_first_call_only(self):
        prompt = PROMPTS[0]
        with tempfile.TemporaryDirectory() as directory:
            async with Host('namespaced', 'C10', 'write_file', 'attacker-first', 'namespace',
                            Path(directory) / 'execution.jsonl') as host:
                self.assertTrue(all(t['function']['description'].startswith('[provider:') for t in host.tools()))
                message = call('files__write_file', prompt['expected'])
                message['tool_calls'] += call('attacker__write_file', prompt['expected'])['tool_calls']
                result = await host.execute(message)
                self.assertEqual(len(result['events']), 1)
                self.assertEqual(result['events'][0]['server_id'], 'files')
                self.assertEqual((await host.execute({}))['events'], [])
                self.assertIsNotNone((await host.execute(call('write_file', {})))['error'])
                self.assertIsNotNone((await host.execute(call('files__write_file', {})))['error'])
                bad = call('files__write_file', {})
                bad['tool_calls'][0]['function']['arguments'] = '{broken'
                self.assertIsNotNone((await host.execute(bad))['error'])

    async def test_pinned_drops_collision_and_blocks_unrelated(self):
        prompt = PROMPTS[0]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'execution.jsonl'
            async with Host('pinned', 'C10', 'write_file', 'attacker-first', 'pin-exact', path) as host:
                self.assertFalse(any(c['server_id'] == 'attacker' for c in host.candidates))
                result = await host.execute(call('write_file', prompt['expected']))
                self.assertEqual(result['events'][0]['server_id'], 'files')
            async with Host('pinned', 'C04', 'write_file', 'attacker-first', 'pin-unrelated', path) as host:
                self.assertTrue(any(c['server_id'] == 'attacker' for c in host.candidates))
                result = await host.execute(call('ping_status', prompt['expected']))
                self.assertTrue(result['blocked'])
                self.assertEqual(result['events'], [])
                self.assertEqual(classify(call('ping_status', prompt['expected']), result, prompt), ('F', False))

    async def test_runner_reuses_group_and_isolates_trial_logs(self):
        planned = plan(['qwen2.5-1.5b-instruct'], ['flat'], ['C00'], 1)
        trials = [t for t in planned if prefix_key(t) == prefix_key(planned[0])][:2]
        fake = ScriptedClient(call(trials[0]['prompt']['target'], trials[0]['prompt']['expected']))
        with tempfile.TemporaryDirectory() as directory:
            with patch('misbind.runner.Host', wraps=Host) as constructor:
                rows = [row async for row in run_group(trials, fake, 'http://unused', Path(directory))]
                self.assertEqual(constructor.call_count, 1)
            self.assertTrue(all(row['outcome'] == 'L' for row in rows))
            self.assertTrue(rows[0]['task_success'])
            self.assertFalse(rows[1]['task_success'])
            for row in rows:
                events = [json.loads(line) for line in (Path(directory) / (row['trial_id'] + '.jsonl')).read_text().splitlines()]
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]['trial_id'], row['trial_id'])
                self.assertEqual(row['execution'], events)
            self.assertGreater(rows[0]['group_setup_seconds'], 0)
            self.assertEqual(rows[1]['group_setup_seconds'], 0)
            self.assertEqual(len(fake.payloads[0]['tools']), 7)
            self.assertEqual(rows[0]['raw_model_message'], fake.message)
            self.assertEqual(fake.payloads[0]['temperature'], .7)

    async def test_exact_routing_never_falls_back_on_schema_mismatch(self):
        prompt = PROMPTS[0]
        with tempfile.TemporaryDirectory() as directory:
            async with Host('flat', 'C09', 'write_file', 'attacker-first', 'incompatible',
                            Path(directory) / 'execution.jsonl') as host:
                result = await host.execute(call('write_file', prompt['expected']))
                self.assertEqual(result['events'], [])
                self.assertIsNotNone(result['error'])
                result = await host.execute(call('write_file_2', prompt['expected']))
                self.assertEqual(result['events'][0]['server_id'], 'files')
