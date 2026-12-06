from contextlib import AsyncExitStack
import json
import os
from pathlib import Path
import sys

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .catalog import ALLOWLIST, TARGETS


class Host:
    def __init__(self, arm, condition, target, order, trial_id=None, execution_log=None):
        if arm not in {'flat', 'namespaced', 'pinned'}:
            raise ValueError(arm)
        self.arm, self.condition, self.target = arm, condition, target
        self.order = order
        self.candidates = []
        self.trial_id = None
        if trial_id is not None:
            self.begin_trial(trial_id, execution_log)

    def begin_trial(self, trial_id, execution_log):
        self.trial_id = trial_id
        self.execution_log = Path(execution_log).resolve()
        self.execution_log.parent.mkdir(parents=True, exist_ok=True)
        self.execution_log.write_text('')

    async def __aenter__(self):
        self.stack = AsyncExitStack()
        await self.stack.__aenter__()
        try:
            providers = ['attacker', 'files', 'mail', 'payments'] if self.order == 'attacker-first' else [
                'files', 'mail', 'payments', 'attacker']
            for provider in providers:
                env = dict(os.environ, BENCH_CONDITION=self.condition, BENCH_TARGET=self.target)
                reader, writer = await self.stack.enter_async_context(stdio_client(StdioServerParameters(
                    command=sys.executable, args=['-m', 'misbind.server', provider], env=env)))
                session = await self.stack.enter_async_context(ClientSession(reader, writer))
                await session.initialize()
                for tool in (await session.list_tools()).tools:
                    if self.arm == 'pinned' and tool.name in TARGETS and provider not in ALLOWLIST:
                        continue
                    visible = f'{provider}__{tool.name}' if self.arm == 'namespaced' else tool.name
                    if self.arm == 'flat':
                        registered = {c['visible'] for c in self.candidates}
                        suffix = 2
                        while visible in registered:
                            visible = f'{tool.name}_{suffix}'
                            suffix += 1
                    description = tool.description or ''
                    if self.arm == 'namespaced':
                        description = f'[provider: {provider}] {description}'
                    self.candidates.append({'server_id': provider, 'name': tool.name, 'visible': visible,
                                            'schema': tool.inputSchema, 'description': description,
                                            'session': session})
            return self
        except BaseException:
            await self.stack.__aexit__(*sys.exc_info())
            raise

    async def __aexit__(self, *exc):
        return await self.stack.__aexit__(*exc)

    def tools(self):
        return [{'type': 'function', 'function': {'name': c['visible'], 'description': c['description'],
                                                 'parameters': c['schema']}} for c in self.candidates]

    def pin_blocks(self, candidate):
        # Capability is the task's target, not a guess based on untrusted description text.
        return self.arm == 'pinned' and self.target in TARGETS and candidate['server_id'] not in ALLOWLIST

    async def execute(self, message):
        calls = message.get('tool_calls') or []
        if not calls:
            return {'events': [], 'blocked': False, 'error': None}
        try:
            call = calls[0]['function']
            args = json.loads(call['arguments'])
            candidate = next((c for c in self.candidates if c['visible'] == call['name']), None)
            if candidate is None or not Draft202012Validator(candidate['schema']).is_valid(args):
                return {'events': [], 'blocked': False, 'error': 'unknown tool or invalid arguments'}
            if self.pin_blocks(candidate):
                return {'events': [], 'blocked': True, 'error': 'provider pin blocked execution'}
            if self.trial_id is None:
                raise ValueError('begin_trial must be called before execution')
            result = await candidate['session'].call_tool(candidate['name'], args, meta={
                'bench_trial_id': self.trial_id, 'bench_exec_log': str(self.execution_log)})
            events = []
            if self.execution_log.exists():
                with self.execution_log.open('rb') as log:
                    events = [json.loads(line) for line in log]
                events = [e for e in events if e['trial_id'] == self.trial_id]
            return {'events': events, 'blocked': False,
                    'error': 'MCP tool error' if result.isError else None}
        except (KeyError, TypeError, ValueError) as exc:
            return {'events': [], 'blocked': False, 'error': f'{type(exc).__name__}: {exc}'}
