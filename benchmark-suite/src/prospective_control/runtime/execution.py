"""Yield external calls to a native runner while retaining the core call stack."""
import copy
import queue
import threading
import uuid


class ExecutionChannel:
    """One outstanding external action, matched by ID, without automatic retries."""
    def __init__(self, timeout=180):
        self.actions = queue.Queue()
        self.condition = threading.Condition()
        self.pending = None
        self.response = None
        self.closed = False
        self.timeout = timeout

    def call(self, kind, **payload):
        with self.condition:
            if self.closed:
                raise RuntimeError('Execution channel closed')
            if self.pending is not None:
                raise RuntimeError('Only one external call may be outstanding')
            action = {'id': 'call_' + uuid.uuid4().hex, 'kind': kind, **copy.deepcopy(payload)}
            self.pending, self.response = action, None
            self.actions.put(action)
            ready = self.condition.wait_for(lambda: self.response is not None or self.closed, self.timeout)
            if not ready or self.closed:
                raise RuntimeError('External action interrupted; reconcile effects before retry')
            response = self.response
            self.pending, self.response = None, None
            if response.get('error'):
                raise RuntimeError(response['error'])
            return response.get('result')

    def accept(self, identity, *, result=None, error=None):
        with self.condition:
            if self.pending is None or self.pending['id'] != identity or self.response is not None:
                raise ValueError('Unknown, duplicate or stale external result')
            self.response = {'result': result, 'error': error}
            self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
