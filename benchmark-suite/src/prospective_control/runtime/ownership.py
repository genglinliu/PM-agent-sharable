"""Single writable owner and persistent workspace generation on a local host."""
import fcntl
import json
import os
import uuid
from pathlib import Path

from prospective_control.personal_world.audit import save_json


class OwnershipError(RuntimeError):
    pass


class WorkspaceOwner:
    def __init__(self, directory, *, read_only=False):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'owner.json'
        self.closed = True
        self.read_only = read_only
        self.handle = (directory / 'owner.lock').open('a+')
        try:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.handle.close()
            raise OwnershipError('Workspace already has an active owner') from exc
        self.closed = False
        try:
            previous = json.loads(self.path.read_text()) if self.path.exists() else {}
            self.generation = previous.get('generation') or uuid.uuid4().hex
            self.token = uuid.uuid4().hex
            if not read_only:
                save_json(self.path, {'generation': self.generation, 'owner': self.token, 'pid': os.getpid()})
        except BaseException:
            self.close()
            raise

    def assert_current(self):
        if self.closed:
            raise OwnershipError('Workspace owner is closed; stale operations are fenced')
        if not self.read_only:
            value = json.loads(self.path.read_text())
            if value.get('generation') != self.generation or value.get('owner') != self.token:
                raise OwnershipError('Workspace generation/owner changed')

    def close(self):
        if not self.closed:
            self.closed = True
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()

    def __del__(self):
        if hasattr(self, 'closed'):
            self.close()
