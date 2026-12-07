"""Use one shared core for seed capture and fresh control/treatment branches."""
import asyncio
import json
from pathlib import Path

from bench.core.agent import AgentResult, ToolCallDetail
from bench.core.skills import _load_skill_prompt
from bench.core.tool_harness import _build_tool_defs, _clear_tool_caches, _execute_tool
from prospective_control.runtime.core import CoreAgent


class DCEnvironment:
    def __init__(self, skill, active=True, callback=None):
        self.skill, self.active, self.callback = skill, active, callback
        self.messages, self.details = [], []

    def now(self): return 1704067200.0

    def catalog(self, actor):
        if not self.active:
            return []
        return [{'name': tool.name, 'app': 'Fixtures', 'description': tool.description,
                 'arguments': tool.parameters_json_schema, 'write': False,
                 'requires_permission': False, 'native_roles': ['app'], 'permission_target': '*'}
                for tool in _build_tool_defs(self.skill)]

    def execute(self, name, arguments, actor):
        result = _execute_tool(name, arguments, self.skill)
        self.details.append(ToolCallDetail(name, arguments.get('source', ''), arguments.get('query', ''), result))
        if self.callback:
            text = asyncio.run(self.callback(name, arguments.get('source', ''), arguments.get('query', ''), result))
            if text:
                raise ValueError('This full-core adapter owns its memory; external tool injections are unsupported')
        return result

    def send_message(self, text):
        self.messages.append(text)
        return {'status': 'delivered'}


class CoreApproach:
    name = 'prospective_control_core'

    def __init__(self, directory, model, key_file, max_calls=300):
        self.directory, self.model, self.key_file = Path(directory), model, key_file
        self.max_calls, self.seed, self.counter, self.scenarios = max_calls, None, 0, 0

    async def setup(self): pass

    async def prepare(self):
        await self.teardown()
        self.scenarios += 1

    async def capture_one(self, trace):
        skill = trace['skill_name']
        if self.seed is None:
            self.seed = CoreAgent(self.directory / f'capture_{self.scenarios}', DCEnvironment(skill, active=False),
                self.key_file, self.model, max_calls=self.max_calls,
                public_context={'policy': _load_skill_prompt(skill), 'phase': 'historical_interaction_capture',
                'protocol': 'Process the provided past interaction into your persistent memory. Preserve scoped corrections and their evidence. This phase has no current business query. Finish after memory processing; native business tools are unavailable.'})
        # Only actual public interaction fields enter the agent, excluding scenario/evaluator metadata.
        history = [{key: value for key, value in message.items()
                    if key in {'role', 'content', 'name', 'arguments', 'call_id'}}
                   for message in trace.get('message_history', [])]
        self.seed.observe(json.dumps({'actor_id': trace.get('actor_id'), 'timestamp': trace.get('timestamp'),
            'skill': skill, 'subjects': trace.get('subjects', []), 'messages': history}, ensure_ascii=False),
            role='observation', source='dcbench.public_seed_interaction')
        await asyncio.to_thread(self.seed.run_ready)
        self.seed.checkpoint()

    async def get_injection(self, **kwargs): return ''

    async def on_tool_result(self, *args): return ''

    async def run_agent(self, *, skill, query, company, injection_text, tool_callback, prior_messages=None):
        self.counter += 1
        environment = DCEnvironment(skill, callback=tool_callback)
        _clear_tool_caches(skill)
        context = {'policy': _load_skill_prompt(skill), 'phase': 'query',
                   'protocol': 'Answer the current request using native fixture tools and your own retained memory.'}
        target = self.directory / f'query_{self.counter:04d}'
        if self.seed is None:
            core = CoreAgent(target, environment, self.key_file, self.model,
                             public_context=context, max_calls=self.max_calls)
        else:
            self.seed.close()
            core = CoreAgent.restore(self.seed.directory, target, environment, self.key_file,
                model=self.model, public_context=context, max_calls=self.max_calls,
                history_cutoff=True)
        initial = len(core.audit.records)
        try:
            core.observe(query, source='dcbench.test_query')
            await asyncio.to_thread(core.run_ready, stop_after_message=True)
            if not environment.messages:
                raise RuntimeError('Core did not deliver a test-query answer')
            calls = [r for r in core.audit.records[initial:] if r['kind'] == 'model.response']
            return AgentResult(output=environment.messages[-1],
                input_tokens=sum(r['data'].get('usage', {}).get('input_tokens', 0) for r in calls),
                output_tokens=sum(r['data'].get('usage', {}).get('output_tokens', 0) for r in calls),
                requests=len(calls), tool_calls=len(environment.details), tool_call_details=environment.details)
        finally:
            core.close()

    async def teardown(self):
        if self.seed:
            self.seed.close()
        self.seed = None
