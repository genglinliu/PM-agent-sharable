"""Encode actual native app results recursively at the transport boundary."""
import base64
import dataclasses
from datetime import date, datetime
from enum import Enum


def public_result(value):
    if hasattr(value, 'model_dump'):
        return public_result(value.model_dump(mode='json'))
    if dataclasses.is_dataclass(value):
        return {f.name: public_result(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Enum): return public_result(value.value)
    if isinstance(value, (date, datetime)): return value.isoformat()
    if isinstance(value, bytes):
        return {'encoding': 'base64', 'data': base64.b64encode(value).decode()}
    if isinstance(value, dict): return {str(k): public_result(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)): return [public_result(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)): return value
    raise TypeError('Unsupported native app result: ' + type(value).__name__)
