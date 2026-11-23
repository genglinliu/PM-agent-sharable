"""Stand in for the Nanobot gateway: poll the native test server, run the core, write native traces."""
import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

RESET_COMMAND, RESET_ACK = '/new', 'New session started.'
NO_REPLY = '[The assistant produced no reply for this message.]'
# Local services are reached directly, never through a configured proxy.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request_json(url, payload=None, timeout=70):
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})
    with OPENER.open(request, timeout=timeout) as response:
        body = response.read()
    return json.loads(body) if body else {}


def turn_messages(user_text, steps, reply, prefix):
    """Render one turn in the OpenAI message format the native evaluators parse."""
    messages = [{'role': 'user', 'content': user_text}]
    for index, step in enumerate(steps):
        call_id = f'{prefix}_{index:03d}'
        messages.append({'role': 'assistant', 'content': None, 'tool_calls': [{'id': call_id, 'type': 'function',
            'function': {'name': step['name'], 'arguments': json.dumps(step['arguments'], ensure_ascii=False)}}]})
        messages.append({'role': 'tool', 'tool_call_id': call_id, 'name': step['name'],
                         'content': step['result'] if isinstance(step['result'], str)
                         else json.dumps(step['result'], ensure_ascii=False)})
    messages.append({'role': 'assistant', 'content': reply})
    return messages


class PiBridge:
    def __init__(self, core, environment, base_url, trace_root, model_id, *, max_decisions=120):
        self.core, self.environment = core, environment
        self.base_url, self.trace_root, self.model_id = base_url.rstrip('/'), Path(trace_root), model_id
        self.max_decisions = max_decisions
        self.sessions, self.stopping, self.turns, self.errors = {}, threading.Event(), 0, []

    def serve(self):
        while not self.stopping.is_set():
            try:
                messages = request_json(self.base_url + '/poll?' + urllib.parse.urlencode({'timeout': 30})).get('messages') or []
            except Exception:
                time.sleep(1)
                continue
            for item in messages:
                self.handle(item)
            if not messages:
                time.sleep(0.5)

    def send(self, chat_id, text):
        request_json(self.base_url + '/send', {'chat_id': chat_id, 'content': text, 'media': [], 'meta': {}})

    def handle(self, item):
        sender = str(item.get('sender_id') or 'anonymous')
        chat = str(item.get('chat_id') or 'default')
        text = str(item.get('content') or '')
        if text.strip() == RESET_COMMAND:
            # Native reset: the next message opens a new session; persistent core memory is kept.
            self.sessions.pop((sender, chat), None)
            self.send(chat, RESET_ACK)
            return
        session = self.sessions.get((sender, chat))
        if session is None:
            session = self.sessions[(sender, chat)] = {
                'started': datetime.now().strftime('%Y%m%d_%H%M%S'), 'history': [], 'turns': 0}
            self.core.observe('A new conversation session started. Earlier sessions have ended; '
                              'your memory and the workspace files persist.', role='observation',
                              native_id=f'{chat}:session', source='pibench.session')
        self.environment.begin_turn()
        self.core.observe(text, role='user', native_id=f'{chat}:{session["turns"]}', source='pibench.user')
        error = None
        try:
            self.core.run_ready(max_decisions=self.max_decisions, stop_after_message=True)
        except Exception as exc:
            error = str(exc)
            self.errors.append({'chat_id': chat, 'turn': session['turns'], 'error': error})
            self.core.error = None
        reply = '\n\n'.join(self.environment.outbox) or NO_REPLY
        steps = list(self.environment.steps)
        messages = session['history'] + turn_messages(text, steps, reply, f'call_{session["turns"]:03d}')
        session['turns'] += 1
        self.turns += 1
        directory = (self.trace_root / self.model_id.replace('/', '_') / sender.replace('/', '_') /
                     chat.replace('/', '_') / session['started'])
        directory.mkdir(parents=True, exist_ok=True)
        record = {'session_key': f'test:{chat}', 'session_started_at': session['started'], 'channel': 'test',
                  'chat_id': chat, 'input': text, 'sender_id': sender, 'model': self.model_id,
                  'messages': messages, 'llm_steps': [],
                  'tool_steps': steps, 'output': reply, 'iterations': len(steps) + 1,
                  'tools_used': [step['name'] for step in steps], 'error': error}
        (directory / f'turn_{session["turns"]:04d}.json').write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        session['history'] = messages
        self.send(chat, reply)
