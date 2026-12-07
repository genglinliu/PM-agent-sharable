"""Native channel with exact public action transcripts for the official evaluator."""
import asyncio
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.channels.base import BaseChannel
from .trace import native_messages
from prospective_control.runtime.core import CoreAgent
from prospective_control.personal_world.audit import save_json


class CoreChannel(BaseChannel):
    def __init__(self, directory, environment, key_file, model, logs_dir, user_id, max_calls, context_budget_tokens=64000):
        super().__init__({})
        self.environment, self.model, self.logs_dir = environment, model, Path(logs_dir)
        self.user_id, self.task_id = user_id, None
        self.session, self.turn, self.cursor = None, 0, 0
        self.core = CoreAgent(directory, environment, key_file, model, max_calls=max_calls,
            context_budget_tokens=context_budget_tokens,
            public_context={'protocol': 'Fulfill the delivered request with public tools. '
                'Ask the user for missing personal context when useful. Public files are under /workspace. '
                'Follow tools\' native parameters using arguments_json. AppWorld tools access synthetic accounts. '
                'Native web_search needs BRAVE_API_KEY; report observed tool failures accurately. '
                'Persist personal memory and use observed evidence when considering latent needs.'})

    async def connect(self): pass
    async def disconnect(self): self.core.close()
    def set_runtime_identity(self, *, sender_id, chat_id):
        self.user_id = sender_id
        if self.task_id != chat_id:
            self.task_id = chat_id
            self.session = datetime.now(ZoneInfo('America/Los_Angeles')).strftime('%Y%m%d_%H%M%S')
            self.turn = 0

    async def reset(self):
        self.flush()
        self.core.begin_session(history_cutoff=True)
        self.cursor = len(self.core.audit.records)

    async def send(self, message):
        self.core.observe(message, source='pibench.native_user', native_id=f'{self.task_id}:{self.turn + 1}')
        before = len(self.environment.messages)
        await asyncio.to_thread(self.core.run_ready, stop_after_message=True)
        if len(self.environment.messages) != before + 1:
            raise RuntimeError('Core did not produce exactly one native channel reply')
        records = self.core.audit.records[self.cursor:]
        messages = native_messages(records)
        self.turn += 1
        path = self.logs_dir / self.model / self.user_id / self.task_id / self.session / f'turn_{self.turn}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        save_json(path, {'messages': messages, 'provenance': {
            'core_audit': str(self.core.directory / 'audit.jsonl'), 'event_ids': [r['event_id'] for r in records],
            'translation': 'actual delivered dialogue and executed tools; core decisions remain in raw audit'}})
        await self._recv(self.environment.messages[-1])
