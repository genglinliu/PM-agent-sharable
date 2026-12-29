"""Suspend the shared core across a native runner's tool/message turns."""
import threading


class NativeTurns:
    def __init__(self, core, channel):
        self.core, self.channel = core, channel
        self.worker, self.pending = None, None

    def _work(self):
        try:
            self.core.run_ready(stop_after_message=True)
            self.channel.actions.put({'kind': 'idle'})
        except BaseException as error:
            self.channel.actions.put({'kind': 'error', 'error': str(error)})

    def receive_user(self, text, source, native_id=None):
        if self.worker is not None:
            raise ValueError('New input while a native external effect remains pending')
        self.core.observe(text, source=source, native_id=native_id)

    def receive_tool(self, identity, result=None, error=None):
        if self.pending != identity:
            raise ValueError('Unexpected native tool receipt')
        self.channel.accept(identity, result=result, error=error)
        self.pending = None

    def next(self):
        if self.worker is None:
            self.worker = threading.Thread(target=self._work, daemon=True)
            self.worker.start()
        action = self.channel.actions.get(timeout=240)
        if action['kind'] == 'tool':
            self.pending = action['id']
            return action
        if action['kind'] == 'message':
            self.channel.accept(action['id'], result={'status': 'delivered_by_native_transport'})
            self.worker.join(timeout=30)
            if self.worker.is_alive():
                raise RuntimeError('Core failed to yield after native message')
            ending = self.channel.actions.get(timeout=5)
            self.worker = None
            if ending['kind'] != 'idle':
                raise RuntimeError(ending.get('error', 'Unexpected extra action'))
            return action
        self.worker = None
        raise RuntimeError(action.get('error', 'Core ended without a native response'))

    def close(self):
        self.core.stopping.set()
        self.channel.close()
        if self.worker:
            self.worker.join(timeout=15)
        self.core.close()
