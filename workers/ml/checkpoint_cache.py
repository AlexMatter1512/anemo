"""Keep a bounded, machine-local cache of immutable Azure detector weights."""

import errno
import hashlib
import logging
import os
import shutil
import time
from contextlib import ExitStack, contextmanager
from fcntl import LOCK_EX, flock
from pathlib import Path
from urllib.parse import urlsplit

from azure.storage.blob import ContainerClient

from anemo_domain import azure_storage

from .assets import builtin_checkpoint


MAX_CHECKPOINTS = 5
MAX_CACHE_BYTES = 2_000_000_000
logger = logging.getLogger(__name__)


@contextmanager
def _locked_cache():
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    root = cache_home / "anemo" / "detector-checkpoints"
    with ExitStack() as stack:
        try:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock = stack.enter_context((root / ".lock").open("a"))
            flock(lock, LOCK_EX)
            (root / ".partial").unlink(missing_ok=True)
        except OSError as error:
            stack.close()
            logger.warning("Detector checkpoint cache unavailable errno=%s", error.errno)
            yield None
        else:
            yield root


def _link_or_copy(source: Path, destination: Path) -> None:
    try:
        os.link(source, destination)
    except OSError as error:
        if error.errno not in (errno.EXDEV, errno.EPERM, errno.EOPNOTSUPP):
            raise
        shutil.copyfile(source, destination)


def _touch(path: Path) -> None:
    now = time.time_ns()
    os.utime(path, ns=(now, now))


def _retain(source: Path, cached: Path, key: str) -> None:
    size = source.stat().st_size
    if not 0 < size <= MAX_CACHE_BYTES:
        logger.info("Detector checkpoint cache skipped key=%s bytes=%s", key, size)
        return

    cached.unlink(missing_ok=True)
    entries = []
    for path in cached.parent.glob("*.pt"):
        info = path.stat()
        entries.append((info.st_mtime_ns, path, info.st_size))
    count = len(entries)
    total = sum(entry_size for _, _, entry_size in entries)
    for _, path, entry_size in sorted(entries):
        if count < MAX_CHECKPOINTS and total + size <= MAX_CACHE_BYTES:
            break
        path.unlink()
        count -= 1
        total -= entry_size
        logger.info("Detector checkpoint cache evicted entry=%s bytes=%s", path.stem, entry_size)

    partial = cached.parent / ".partial"
    try:
        _link_or_copy(source, partial)
        _touch(partial)
        partial.replace(cached)
    finally:
        partial.unlink(missing_ok=True)


def _stage_azure_checkpoint(key: str, destination: Path, container: ContainerClient) -> None:
    with _locked_cache() as root:
        if root is None:
            azure_storage.download_file(key, destination, container=container)
            return

        endpoint = urlsplit(container.url)._replace(query="", fragment="").geturl()
        entry = hashlib.sha256(f"{endpoint}\0{key}".encode()).hexdigest()
        cached = root / f"{entry}.pt"
        try:
            if cached.is_file():
                _touch(cached)
                # The job keeps this link or copy even if a later request evicts the entry.
                _link_or_copy(cached, destination)
                logger.info("Detector checkpoint cache hit key=%s entry=%s", key, entry)
                return
        except OSError as error:
            logger.warning("Could not stage cached detector checkpoint key=%s errno=%s", key, error.errno)

        logger.info("Detector checkpoint cache miss key=%s entry=%s", key, entry)
        azure_storage.download_file(key, destination, container=container)
        try:
            _retain(destination, cached, key)
        except OSError as error:
            logger.warning("Could not cache detector checkpoint key=%s errno=%s", key, error.errno)


def stage_checkpoint(key: str, destination: Path, container: ContainerClient) -> str:
    """Stage a checkpoint for a job, downloading it from Azure on a cache miss."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.unlink(missing_ok=True)
    try:
        _stage_azure_checkpoint(key, destination, container)
        return str(destination)
    except FileNotFoundError:
        fallback = builtin_checkpoint(key)
        if fallback is None:
            raise
        return str(fallback)
