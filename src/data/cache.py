import hashlib
import logging
import os
import pickle
import threading
import time
from pathlib import Path

from config.settings import settings

logger = logging.getLogger("mse.cache")


class Cache:
    """Pickled values on disk, kept `cache_ttl_minutes`.

    The directory is swept as values are stored: nothing used to remove a
    file except a later read of the same key, so every key ever asked for
    stayed on disk (about 1,500 requests with made-up tickers and day counts
    left 108 MB), and a full disk then failed every price fetch, because
    callers have no guard around `set`."""

    PRUNE_EVERY = 300.0     # seconds between sweeps of the directory
    MAX_FILES = 10_000      # a backstop: past this the oldest files go, whatever their age
    WARN_EVERY = 60.0       # a failed write is logged this often at most

    _sweep_lock = threading.Lock()
    _last_sweep: dict[str, float] = {}      # {directory: when it was last swept}
    _last_warning = 0.0

    def __init__(self) -> None:
        self._dir = Path(settings.cache_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._ttl = settings.cache_ttl_minutes * 60

    def _path(self, key: str) -> Path:
        hashed = hashlib.md5(key.encode()).hexdigest()
        return self._dir / f"{hashed}.pkl"

    def get(self, key: str):
        path = self._path(key)
        if not path.exists():
            return None
        try:
            with open(path, "rb") as f:
                ts, data = pickle.load(f)
            if time.time() - ts > self._ttl:
                path.unlink(missing_ok=True)
                return None
            return data
        except Exception:
            path.unlink(missing_ok=True)
            return None

    def set(self, key: str, data) -> None:
        """Store `data`. Written to a temporary file and moved into place, so
        a reader never sees half a file. A write that fails (a full disk) is
        logged and otherwise ignored: the cache only saves work."""
        path = self._path(key)
        tmp = path.with_name(f"{path.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(tmp, "wb") as f:
                pickle.dump((time.time(), data), f)
            os.replace(tmp, path)
        except Exception as e:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            now = time.time()
            if now - Cache._last_warning >= self.WARN_EVERY:
                Cache._last_warning = now
                logger.warning("Cache write failed (%s: %s); carrying on without it", type(e).__name__, str(e)[:120])
            return
        self._sweep_if_due()

    def _sweep_if_due(self) -> None:
        now = time.time()
        key = str(self._dir)
        if now - Cache._last_sweep.get(key, 0.0) < self.PRUNE_EVERY:
            return
        if not Cache._sweep_lock.acquire(blocking=False):
            return                          # another thread is sweeping
        try:
            Cache._last_sweep[key] = now
            self.sweep(now)
        except Exception as e:
            logger.debug("Cache sweep failed: %s", e)
        finally:
            Cache._sweep_lock.release()

    def sweep(self, now: float | None = None) -> int:
        """Remove files past the keep time (a read would discard them anyway)
        and temporary files left by a crash; then, past MAX_FILES, the oldest.
        Returns how many were removed."""
        now = time.time() if now is None else now
        kept: list[tuple[float, Path]] = []
        removed = 0
        with os.scandir(self._dir) as entries:
            for entry in entries:
                name = entry.name
                if not (name.endswith(".pkl") or name.endswith(".tmp")):
                    continue
                try:
                    age = now - entry.stat().st_mtime
                except OSError:
                    continue
                if age > (self._ttl if name.endswith(".pkl") else 60.0):
                    removed += _remove(Path(entry.path))
                elif name.endswith(".pkl"):
                    kept.append((age, Path(entry.path)))
        if len(kept) > self.MAX_FILES:
            kept.sort(key=lambda x: x[0], reverse=True)         # oldest first
            for _, path in kept[:len(kept) - self.MAX_FILES]:
                removed += _remove(path)
        if removed:
            logger.info("Cache: %d old files removed", removed)
        return removed

    def clear(self) -> None:
        for path in self._dir.glob("*.pkl"):
            path.unlink(missing_ok=True)


def _remove(path: Path) -> int:
    try:
        path.unlink(missing_ok=True)
        return 1
    except OSError:
        return 0


class BoundedCache(dict):
    """An in-memory {key: (time stored, value)} that cannot grow without
    limit. Used like the plain dict it replaces; storing a value first drops
    what is too old and, when full, the oldest entries.

    Keys built from a caller's parameters (a price floor, a day count, a
    limit) made a new entry for every value ever sent, and nothing removed
    one: 500 requests pinned 111 MB on a 512 MB host.

    * Entries older than `max_age` seconds are dropped.
    * Past `max_entries`, the oldest are dropped first.
    * Keys starting with one of `keep` hold results that cost money to make
      (AI summaries). They are kept `keep_age` seconds and are the last to go
      when the cache is full.
    * The exact keys in `pinned` are never dropped. They are the fixed slots
      a background loop writes and other code reads at any age (the last
      daily scan): a slot that is not rewritten for a while (the data source
      is down) must still be there.
    """

    def __init__(self, max_entries: int = 128, max_age: float = 3600.0,
                 keep: tuple[str, ...] = (), keep_age: float = 7 * 24 * 3600.0,
                 pinned: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.max_entries, self.max_age = max_entries, max_age
        self.keep, self.keep_age = tuple(keep), keep_age
        self.pinned = frozenset(pinned)
        self._lock = threading.Lock()

    def _kept(self, key) -> bool:
        return isinstance(key, str) and key.startswith(self.keep) if self.keep else False

    @staticmethod
    def _stored_at(value) -> float:
        try:
            return float(value[0])
        except (TypeError, ValueError, IndexError, KeyError):
            return 0.0

    def __setitem__(self, key, value) -> None:
        with self._lock:
            now = time.time()
            for k, v in list(self.items()):
                if k not in self.pinned and \
                        now - self._stored_at(v) >= (self.keep_age if self._kept(k) else self.max_age):
                    super().pop(k, None)
            others = [(k, v) for k, v in self.items() if k not in self.pinned]
            if key not in self and key not in self.pinned and len(others) >= self.max_entries:
                # the oldest go first; the costly ones only when nothing else is left
                others.sort(key=lambda kv: (self._kept(kv[0]), self._stored_at(kv[1])))
                for k, _ in others[:len(others) - self.max_entries + 1]:
                    super().pop(k, None)
            super().__setitem__(key, value)
