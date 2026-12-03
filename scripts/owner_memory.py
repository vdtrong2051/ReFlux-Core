"""Process-local GC policy for the single real-map workspace owner.
Freeze only at idle/pre-start boundaries; cyclic GC stays enabled. CPython freeze
is process-wide, so use only in the dedicated simulator owner process. Unfreeze
all on release (preexisting permanent membership cannot be reconstructed).
"""
import gc
from collections import deque


class OwnerMemory:
    _holder = None

    def __init__(self, audit=False):
        self.active = False
        self.audit = audit
        self.entries = 0
        self.releases = 0
        self.events = deque(maxlen=32)
        self.initial_enabled = gc.isenabled()
        self.initial_threshold = gc.get_threshold()
        self.initial_freeze_count = gc.get_freeze_count()

    def prepare(self, eligible, reason):
        if not eligible or self.active:
            return
        if not gc.isenabled():
            raise RuntimeError('owner requires cyclic GC enabled')
        if OwnerMemory._holder is not None:
            raise RuntimeError('GC policy already owned by another session')
        # Collect unreachable cycles before protecting the stable working set.
        gc.collect(2)
        gc.freeze()
        self.active = True
        OwnerMemory._holder = self
        self.entries += 1
        self.events.append({'action': 'freeze', 'reason': reason, 'count': gc.get_freeze_count()})

    def release(self, reason):
        if not self.active:
            return
        try:
            gc.unfreeze()
            gc.collect(2)
        finally:
            self.active = False
            OwnerMemory._holder = None
            self.releases += 1
            self.events.append({'action': 'unfreeze', 'reason': reason, 'count': gc.get_freeze_count()})

    def report(self):
        return {'entries': self.entries, 'releases': self.releases, 'active': self.active,
                'initial_enabled': self.initial_enabled, 'enabled_after': gc.isenabled(),
                'initial_threshold': list(self.initial_threshold), 'threshold_after': list(gc.get_threshold()),
                'initial_freeze_count': self.initial_freeze_count,
                'freeze_count_after': gc.get_freeze_count(), 'events': list(self.events),
                'scope': 'single simulator owner process; permanent membership not restored; full unfreeze on release'}


def real_manual(mode, controller):
    return mode == 'manual' and isinstance(controller.urban, dict) and controller.urban.get('world_kind') == 'real_l1'
