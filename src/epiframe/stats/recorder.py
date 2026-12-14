"""Records the samples: one every :data:`SAMPLE_INTERVAL`, written in batches.

A write is a transaction with an fsync, and most of what it writes to the SD card
are the pages of the database it changes (and their copies in the rollback
journal), whatever the number of samples. The samples of a batch (5 minutes) are
written at once: with a full day of samples in the database an hour of
statistics writes about 1.3 MiB, some 31 MiB a day; batches of a minute wrote
115 MiB a day (measured on ext4, 2026-12-04; the WAL journal mode wrote more:
every page twice, and each connection's close checkpoints). The WebUI sees the
samples up to 5 minutes later and a power cut loses at most those 5 minutes.
"""

import time

from epiframe.stats.metrics import SAMPLE_INTERVAL, Sample, Sampler
from epiframe.stats.store import MetricsStore

BATCH = 300 // SAMPLE_INTERVAL


class Recorder:
    def __init__(self, store: MetricsStore, sampler: Sampler, batch: int = BATCH):
        self._store = store
        self._sampler = sampler
        self._batch = batch
        self._pending: list[tuple[float, Sample]] = []

    def record(self, extra: Sample | None = None, now: float | None = None) -> None:
        """Take a sample (at ``now``) with the ``extra`` metrics measured since the
        last one; write the batch when it is full."""
        moment = time.time() if now is None else now
        self._pending.append((moment, {**self._sampler.sample(), **(extra or {})}))
        if len(self._pending) >= self._batch:
            self.flush()

    def flush(self) -> None:
        """Write the pending samples (dropped if that fails, it is logged by the
        caller)."""
        pending, self._pending = self._pending, []
        self._store.add_many(pending)
