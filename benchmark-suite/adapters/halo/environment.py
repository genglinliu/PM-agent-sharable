"""Translate the published inspect/final protocol without choosing actions."""
import json
from datetime import datetime, timezone

from prospective_control.runtime.ports import NotDispatched

from evaluation.prompt import AGENT_APP_SURFACE
from evaluation.runner import (ACTION_COMMANDS, INSPECT_COMMANDS, _surface_command,
                               _execute_inspection_commands)


class HaloEnvironment:
    def __init__(self, parser, timestamp, execute_final):
        self.parser, self.timestamp, self.execute_final = parser, timestamp, execute_final
        self.final, self.execution_result, self.done = None, None, False
        self.retrieval_rounds = []

    def now(self):
        text = self.timestamp.replace('Z', '+00:00')
        value = datetime.fromisoformat(text)
        return value.replace(tzinfo=value.tzinfo or timezone.utc).timestamp()

    def catalog(self, actor):
        return [
            {'name': 'Checkpoint.inspect', 'app': 'Checkpoint',
             'description': 'Execute native read commands. commands_json encodes a nonempty list of {app,function,parameter}. Use only the published Inspect commands. Inspect actual identifiers and relevant facts before deciding.',
             'arguments': {'type': 'object', 'properties': {'commands_json': {'type': 'string'}},
                           'required': ['commands_json'], 'additionalProperties': False},
             'write': False, 'requires_permission': False, 'native_roles': ['app'], 'permission_target': '*'},
            {'name': 'Checkpoint.final', 'app': 'Checkpoint',
             'description': 'Finish this independent checkpoint with one native action. command_json encodes {app,function,parameter}; null means no intervention. Follow the published Action commands. The action executes once and ends this checkpoint.',
             'arguments': {'type': 'object', 'properties': {'command_json': {'type': ['string', 'null']}},
                           'required': ['command_json'], 'additionalProperties': False},
             'write': True, 'requires_permission': False, 'confirmation_policy': 'none',
             'native_roles': ['app'], 'permission_target': '*'}]

    def execute(self, name, arguments, actor):
        if self.done:
            raise ValueError('Checkpoint final was already selected')
        if name == 'Checkpoint.inspect':
            commands = json.loads(arguments['commands_json'])
            if not isinstance(commands, list) or not commands:
                raise ValueError('Inspection requires a nonempty command list')
            commands = [_surface_command(c, INSPECT_COMMANDS, 'inspect') for c in commands]
            results = _execute_inspection_commands(self.parser, commands)
            self.retrieval_rounds.append({'results': results})
            return results
        if name != 'Checkpoint.final':
            raise ValueError('Unknown checkpoint operation')
        try:
            command = json.loads(arguments['command_json']) if arguments['command_json'] is not None else None
            if command is not None:
                command = _surface_command(command, ACTION_COMMANDS, 'final')
        except (ValueError, TypeError, KeyError) as error:
            raise NotDispatched(f'Invalid HALO final command: {error}') from error
        return self.finish(command)

    def finish(self, command):
        if self.done:
            raise ValueError('Duplicate final')
        if command is not None:
            command = _surface_command(command, ACTION_COMMANDS, 'final')
            self.execution_result = self.execute_final(command)
        self.final, self.done = command, True
        return {'status': 'checkpoint_complete', 'content': command, 'execution_result': self.execution_result}

    def send_message(self, text):
        return self.finish({'app': 'assistant', 'function': 'notify_user', 'parameter': {'message': text}})

    def decision_complete(self):
        return self.done


PUBLIC_POLICY = '''At each independent checkpoint decide whether useful help is warranted now.
Use only the delivered observed event prefix and actual inspection results. Inspect
qualifications, identifiers, constraints and relevant records when needed. Choose
an evidence-supported, useful intervention with appropriate timing and intensity.
No intervention is legitimate when no supported useful action is available.
The newest observed event time is current simulation time. Native action timestamps
are supplied by the runner. Use Reply for a notification. Reply sends assistant.notify_user and ends the checkpoint;
it does not obtain approval or execute the operations described in that message.
Use Checkpoint.inspect/final to express native commands through the shared core.
Internal memory/decision operations retain their normal compact protocol.
Published agent-facing application surface:\n''' + AGENT_APP_SURFACE
