"""Bind a shared core to the active native ARE scenario, clock and notification stream."""
import json
import math
import threading
import time
from datetime import datetime, timezone

from are.simulation.agents.are_simulation_agent import RunnableARESimulationAgent
from are.simulation.agents.agent_builder import AbstractAgentBuilder
from are.simulation.agents.default_agent.base_agent import get_offset_from_time_config_mode
from are.simulation.agents.default_agent.are_simulation_main import AgentExecutionResult
from are.simulation.notification_system import MessageType
from prospective_control.agent import OpenAIClient
from prospective_control.personal_world.model import Model
from prospective_control.runtime.core import CoreAgent
from .serialization import public_result


class GaiaEnvironment:
    def __init__(self, env, tools):
        self.env, self.tools = env, {t.name: t for t in tools}
        self.messages = []

    def now(self): return self.env.time_manager.time()

    def catalog(self, actor):
        return [{'name': name, 'app': tool.app_name or 'Application',
            'description': (tool.to_open_ai()['function']['description'] or '') + '\nNative parameters:\n' + tool.arg_descriptions,
            'arguments': {'type': 'object', 'properties': {'arguments_json': {'type': 'string',
                'description': 'JSON object containing the native tool parameters listed in the description.'}},
                'required': ['arguments_json'], 'additionalProperties': False},
            'write': tool.write_operation is not False, 'requires_permission': False,
            'confirmation_policy': 'none', 'native_roles': ['app'], 'permission_target': '*'}
            for name, tool in self.tools.items()]

    def execute(self, name, arguments, actor):
        value = self.tools[name](**json.loads(arguments['arguments_json']))
        return public_result(value)

    def send_message(self, text):
        tool = self.tools['AgentUserInterface__send_message_to_user']
        result = tool(content=text)
        self.messages.append(text)
        return {'native_result': public_result(result), 'status': 'delivered'}


class CoreAREAgent(RunnableARESimulationAgent):
    def __init__(self, env, config, directory, model, key_file, max_calls, context_budget_tokens=96000):
        self.env, self.config, self.directory = env, config, directory
        self.model, self.key_file, self.max_calls = model, key_file, max_calls
        self.context_budget_tokens = context_budget_tokens
        self.stopped, self.core = threading.Event(), None

    def run_scenario(self, scenario, notification_system, initial_agent_logs=None):
        if initial_agent_logs:
            raise ValueError('Initial native trace replay requires explicit checkpoint reconciliation')
        tools = scenario.get_tools()
        aui = next(t.class_instance for t in tools if t.name == 'AgentUserInterface__send_message_to_user')
        aui.wait_for_user_response = False
        removed = {'AgentUserInterface__get_last_message_from_user', 'AgentUserInterface__get_last_message_from_agent',
                   'AgentUserInterface__get_last_unread_messages', 'AgentUserInterface__get_all_messages'}
        tools = [t for t in tools if t.name not in removed]
        environment = GaiaEnvironment(self.env, tools)
        timing = self.config.get_base_agent_config().simulated_generation_time_config
        outer = self
        class TimedClient(OpenAIClient):
            def _json(self, *args, **kwargs):
                outer.env.pause()
                started = time.monotonic()
                try:
                    return super()._json(*args, **kwargs)
                finally:
                    offset = get_offset_from_time_config_mode(timing, time.monotonic() - started) if timing else 0.
                    outer.env.resume_with_offset(offset)
                    # Deliver changes before the pending decision can commit external effects.
                    outer._receive(notification_system, environment)
        def model_factory(audit, key, model, max_calls):
            return Model(audit, key, model, max_calls, factory=TimedClient)
        self.core = CoreAgent(self.directory, environment, self.key_file, self.model,
            public_context={'policy': scenario.additional_system_prompt or '',
                'protocol': 'The native environment evolves over simulated time. Receive user messages and environment '
                'notifications, inspect public tools, wait when appropriate, and adapt to newly delivered information. '
                'Each tool takes arguments_json encoding its native parameters. Reply sends through AgentUserInterface. '
                'Use the current native clock; an already sent message is an actual external effect.'},
            max_calls=self.max_calls, model_factory=model_factory,
            context_budget_tokens=self.context_budget_tokens)
        turns, max_turns = 0, self.config.max_turns
        if scenario.nb_turns is not None:
            max_turns = scenario.nb_turns
        try:
            while not self.stopped.is_set() and (max_turns is None or turns < max_turns):
                delivered = self._receive(notification_system, environment)
                if self.stopped.is_set():
                    break
                before = len(environment.messages)
                state = self.core.run_ready(max_decisions=self.max_calls, stop_after_message=True)
                turns += len(environment.messages) - before
                if max_turns is not None and turns >= max_turns:
                    break
                if not delivered:
                    # Native System wait drives the same public notification wakeup mechanism.
                    wait = next((t for t in tools if t.name.endswith('__wait_for_notification')), None)
                    if wait is None:
                        raise RuntimeError('Native System wait capability is missing')
                    now = environment.now()
                    due = state['next_due']
                    timeout = max(1, math.ceil(due - now)) if due is not None else 0
                    self.core.audit.append('runner', 'native.clock_wait', {
                        'timeout_seconds': timeout, 'native_time': now,
                        'next_core_due': due})
                    wait(timeout=timeout)
            return AgentExecutionResult(output=environment.messages[-1] if environment.messages else '')
        finally:
            self.core.close()

    def _receive(self, notification_system, environment):
        delivered = notification_system.message_queue.get_by_timestamp(
            datetime.fromtimestamp(environment.now(), timezone.utc))
        for message in delivered:
            event = self.core.audit.append('environment', 'native.notification_delivered', {
                'message_type': str(message.message_type), 'message': message.message,
                'native_timestamp': message.timestamp.isoformat()})
            if message.message_type == MessageType.ENVIRONMENT_STOP:
                self.stop()
            elif message.message_type in {MessageType.USER_MESSAGE, MessageType.ENVIRONMENT_NOTIFICATION}:
                self.core.observe(message.message,
                    role='user' if message.message_type == MessageType.USER_MESSAGE else 'observation',
                    native_id=event, source='gaia2.native_notification')
        return delivered

    def stop(self):
        self.stopped.set()
        if self.core:
            self.core.stopping.set()


class CoreBuilder(AbstractAgentBuilder):
    def __init__(self, directory, model, key_file, max_calls, context_budget_tokens=96000):
        self.directory, self.model, self.key_file, self.max_calls = directory, model, key_file, max_calls
        self.context_budget_tokens = context_budget_tokens
        self.agents = []

    def list_agents(self): return ['default']

    def build(self, agent_config, env=None, mock_responses=None):
        agent = CoreAREAgent(env, agent_config, self.directory / f'episode_{len(self.agents)}',
                             self.model, self.key_file, self.max_calls, self.context_budget_tokens)
        self.agents.append(agent)
        return agent
