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

    def __init__(self, ttl_seconds: float | None = None, subdir: str | None = None) -> None:
        """A store with its own keep time lives in its own folder: files are
        swept by the keep time of the folder they are in, so in the shared
        folder a longer-lived value would be removed after 15 minutes."""
        if ttl_seconds is not None and not subdir:
            raise ValueError("a cache with its own keep time needs its own folder")
        base = Path(settings.cache_dir)
        self._dir = base / subdir if subdir else base
        self._dir.mkdir(parents=True, exist_ok=True)
        self._ttl = ttl_seconds if ttl_seconds is not None else settings.cache_ttl_minutes * 60

    def _path(self, key: str) -> Path:
        hashed = hashlib.md5(key.encode()).hexdigest()
        return self._dir / f"{hashed}.pkl"

    def get(self, key: str, max_age: float | None = None):
        """The stored value, or None. `max_age` (seconds) is for a caller that
        needs a newer value than the usual keep time: an older one is not
        given to that caller, and stays for the others."""
        path = self._path(key)
        if not path.exists():
            return None
        try:
            with open(path, "rb") as f:
                ts, data = pickle.load(f)
            age = time.time() - ts
            if age > self._ttl:
                path.unlink(missing_ok=True)
                return None
            if max_age is not None and age > max_age:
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

    Three kinds of entry, each with its own limit so that one kind cannot
    push out another:

    * Ordinary entries: dropped after `max_age` seconds; past `max_entries`
      of them the oldest go.
    * Costly entries, `keep`: {key prefix: seconds to keep}. Results that
      cost money to make (AI answers). Each prefix is kept as long as its
      reader uses it and no longer; past `max_kept` of them the oldest go.
      An ordinary entry never pushes one out, and one that has outlived its
      use does not take an ordinary entry's place.
    * Fixed slots, `pinned`: exact keys that are never dropped. A background
      loop writes them and other code reads them at any age (the last daily
      scan): a slot that is not rewritten for a while (the data source is
      down) must still be there.
    """

    def __init__(self, max_entries: int = 128, max_age: float = 3600.0,
                 keep: dict[str, float] | None = None, max_kept: int = 200,
                 pinned: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.max_entries, self.max_age = max_entries, max_age
        self.keep, self.max_kept = dict(keep or {}), max_kept
        self.pinned = frozenset(pinned)
        self._lock = threading.Lock()

    def _keep_age(self, key) -> float | None:
        """Seconds a costly entry is kept; None for an ordinary one."""
        if isinstance(key, str):
            for prefix, age in self.keep.items():
                if key.startswith(prefix):
                    return age
        return None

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
                if k in self.pinned:
                    continue
                age = self._keep_age(k)
                if now - self._stored_at(v) >= (self.max_age if age is None else age):
                    super().pop(k, None)
            if key not in self and key not in self.pinned:
                costly = self._keep_age(key) is not None
                same = [(k, v) for k, v in self.items()
                        if k not in self.pinned and (self._keep_age(k) is not None) == costly]
                limit = self.max_kept if costly else self.max_entries
                if len(same) >= limit:
                    same.sort(key=lambda kv: self._stored_at(kv[1]))        # oldest first
                    for k, _ in same[:len(same) - limit + 1]:
                        super().pop(k, None)
            super().__setitem__(key, value)
