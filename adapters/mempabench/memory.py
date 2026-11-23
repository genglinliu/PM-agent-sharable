"""MemPABench MemoryAdapter over the core Markdown memory store (state-in-files condition)."""
import asyncio
import os
import shutil
import time
from pathlib import Path

from memory.adapter import PromptHistoryEvictionPolicy
from memory.events import MemoryEvent
from memory.results import (BackendHealth, ConsistencyModel, HealthStatus, ModeReceipt, ResetReceipt,
                            RetrieveResult, Trace, WriteReceipt, WriteStatus)
from memory.scope import AdapterMode, MemoryScope, RetrieveRequest

from adapters.mempabench.store import CONDITION, ProspectiveMemoryStore

KEY_FILE_ENV = 'PROSPECTIVE_KEY_FILE'
MODEL_ENV = 'PROSPECTIVE_MEMORY_MODEL'


class ProspectiveControlFileAdapter:
    """All state lives in state_dir, which the harness copies into checkpoints and probe branches."""

    backend_name: str = CONDITION
    # The PA drops a turn from its prompt only after this backend committed it; Nanobot's own
    # file memory stays off under this policy.
    prompt_history_eviction_policy = PromptHistoryEvictionPolicy.after_adapter_commit

    def __init__(self, state_dir, model=None, key_file=None):
        self._state_dir = Path(state_dir)
        self._model = os.environ.get(MODEL_ENV) or model
        if not self._model:
            raise ValueError('The memory writer model is required')
        self._key_file = key_file or os.environ.get(KEY_FILE_ENV)
        self._mode = AdapterMode()
        self._store = None

    def _open(self):
        if self._store is None:
            # A read-only probe never needs the writer client or its key.
            self._store = ProspectiveMemoryStore(self._state_dir, model=self._model,
                key_file=None if self._mode.read_only else self._key_file)
        return self._store

    async def setup_scope(self, scope: MemoryScope) -> None:
        pass

    async def set_mode(self, mode: AdapterMode) -> ModeReceipt:
        previous, self._mode = self._mode, mode
        if previous.read_only != mode.read_only:
            self._store = None
        return ModeReceipt(mode=mode, previous_mode=previous)

    async def record_event(self, event: MemoryEvent) -> WriteReceipt:
        scope = MemoryScope(run_id=event.run_id, persona_id=event.persona_id)
        if self._mode.read_only:
            return WriteReceipt(status=WriteStatus.skipped_read_only, trace=self._trace(scope, 'record_event'))
        started = time.monotonic()
        receipt = await asyncio.to_thread(self._open().write_turn, event.messages, timestamp=event.timestamp)
        committed = receipt['status'] == 'committed'
        # A rejected update leaves memory unchanged, exactly as a rejected decision does in the
        # core; the rejection stays in the store audit and is surfaced as a trace warning.
        warnings = ['memory update rejected after retries: ' + str(receipt.get('error'))] \
            if receipt['status'] == 'failed' else []
        trace = self._trace(scope, 'record_event', native_ids=receipt['event_ids'] if committed else [],
                            latency_ms=(time.monotonic() - started) * 1000, native_events=receipt['paths'])
        trace.warnings.extend(warnings)
        return WriteReceipt(status=WriteStatus.committed if committed else WriteStatus.accepted_no_change,
            native_ids=receipt['event_ids'] if committed else [], native_events=receipt['paths'], trace=trace)

    async def retrieve(self, request: RetrieveRequest) -> RetrieveResult:
        started = time.monotonic()
        rows = await asyncio.to_thread(self._open().retrieve, request.query,
                                       max_tokens=request.budget.max_tokens or 4000)
        if request.budget.max_items:
            rows = rows[:request.budget.max_items]
        return RetrieveResult(raw=rows, trace=self._trace(request.scope, 'retrieve', retrieved_count=len(rows),
            latency_ms=(time.monotonic() - started) * 1000,
            native_ids=[row['path'] + ('#' + row['fragment_id'] if row['fragment_id'] else '') for row in rows]))

    def format_context(self, result: RetrieveResult) -> str:
        parts = []
        for row in result.raw:
            title = row['path'] + ('#' + row['fragment_id'] if row['fragment_id'] else '')
            parts.append(f"## {title}\n\n{row['text'].strip()}")
        return '\n\n'.join(parts)

    async def reset_scope(self, scope: MemoryScope) -> ResetReceipt:
        if self._mode.read_only:
            raise PermissionError('Read-only Markdown memory cannot be reset')
        self._store = None
        if self._state_dir.exists():
            shutil.rmtree(self._state_dir)
        return ResetReceipt(scope=scope)

    async def health(self) -> BackendHealth:
        return BackendHealth(status=HealthStatus.ok, backend_name=self.backend_name, latency_ms=0.0,
                             consistency_model=ConsistencyModel.immediate)

    def _trace(self, scope, operation, *, native_ids=(), latency_ms=0.0, retrieved_count=None, native_events=()):
        return Trace(backend_name=self.backend_name, scope=scope, native_operation=operation,
                     native_ids=list(native_ids), latency_ms=latency_ms,
                     consistency_model=ConsistencyModel.immediate, native_events=list(native_events),
                     retrieved_count=retrieved_count)
