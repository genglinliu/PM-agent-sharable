"""Public capabilities and observations; no simulator objects cross this port."""
import copy
from typing import Protocol


class NotDispatched(RuntimeError):
    """Adapter guarantee: this attempt never reached an external effect."""


class UncertainEffect(RuntimeError):
    """Dispatch may have taken effect; reconcile before attempting it again."""


class Environment(Protocol):
    """send_message returns only after the transport accepts delivery.

    An exception or an explicitly negative receipt leaves the effect uncertain;
    returning is a channel-level acknowledgement, never proof of human reading.
    The host owns clock advancement and future wake scheduling.
    """
    def now(self) -> float: ...
    def catalog(self, actor: str) -> list[dict]: ...
    def execute(self, name: str, arguments: dict, actor: str): ...
    def send_message(self, text: str): ...


class PublicWorld:
    """Compatibility view for the existing task controller, containing public I/O."""
    def __init__(self, environment):
        self.environment = environment
        self.version = 0
        self.registry = {c['name']: c for c in environment.catalog('agent')}

    def now(self):
        return self.environment.now()

    def catalog(self, actor):
        return copy.deepcopy(self.environment.catalog(actor))

    def execute(self, name, arguments, actor):
        return self.environment.execute(name, arguments, actor)
