"""Keep audit evidence complete while enforcing an explicit model history window."""
from prospective_control.personal_world.audit import Audit


class WindowAudit(Audit):
    history_start = 0

    def append(self, *args, **kwargs):
        guard = getattr(self, 'before_append', None)
        if guard is not None:
            guard()
        return super().append(*args, **kwargs)

    def model_visible(self, ref):
        row = self.index.get(ref, {})
        return not (row.get('sequence', -1) < self.history_start and
                    row.get('kind') in {'dialogue', 'tool.result', 'tool.call',
                                        'memory.source_read', 'memory.read', 'model.request', 'model.response'})

    def history(self, actor):
        return [row for row in super().history(actor) if self.model_visible(row['event_id'])]
