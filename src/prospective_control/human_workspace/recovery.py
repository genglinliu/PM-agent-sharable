"""Bounded model-generation recovery, never a retry of world effects."""
import socket
import urllib.error


def transient(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or 500 <= exc.code < 600
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionError)):
        return True
    if isinstance(exc, urllib.error.URLError):
        return isinstance(exc.reason, (OSError, TimeoutError))
    return exc.__cause__ is not None and transient(exc.__cause__)


def recover(session, exc, cause):
    if not transient(exc):
        return False
    session.transport_retries += 1
    retry = session.transport_retries
    if retry > 2:
        session.retry_info = None
        return False
    delay = (2, 5)[retry - 1]
    session.agent_due = session.world.now() + delay
    session.retry_info = {"attempt": retry, "limit": 2, "retry_at": session.agent_due,
        "message": "Model connection interrupted. Retrying shortly."}
    session.audit.append("runner", "model.retry_scheduled", {**session.retry_info, "error": str(exc),
        "policy": "fresh model input; no application effect replayed"}, (cause,))
    return True
