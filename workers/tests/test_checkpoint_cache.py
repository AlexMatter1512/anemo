"""Exercise the shared detector cache without contacting Azure."""

import errno
import multiprocessing
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ml import checkpoint_cache


def checkpoint_key(number):
    return f"models/imports/{number:032x}/weights.pt"


def container(query="sig=first", *, name="anemo"):
    return SimpleNamespace(url=f"https://test.blob.core.windows.net/{name}?{query}")


def stage_in_process(destination, download_log, start):
    def download(key, path, *, container):
        with download_log.open("a") as log:
            log.write(f"{key}\n")
        time.sleep(0.1)
        path.write_bytes(b"shared")

    with patch.object(checkpoint_cache.azure_storage, "download_file", side_effect=download):
        start.wait()
        checkpoint_cache.stage_checkpoint(checkpoint_key(1), destination, container())


def stop_process(process):
    if process.is_alive():
        process.terminate()
        process.join(timeout=5)
    process.close()


class CheckpointCacheTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "cache")}))
        self.cache = self.root / "cache" / "anemo" / "detector-checkpoints"
        self.blobs = {checkpoint_key(number): str(number).encode() for number in range(1, 8)}
        self.download = self.enterContext(
            patch.object(checkpoint_cache.azure_storage, "download_file", side_effect=self.download_blob)
        )

    def download_blob(self, key, destination, *, container):
        destination.write_bytes(self.blobs[key])

    def stage(self, number, scratch, *, source=None):
        path = self.root / scratch / "weights.pt"
        path.parent.mkdir()
        result = checkpoint_cache.stage_checkpoint(checkpoint_key(number), path, source or container())
        self.assertEqual(Path(result), path)
        self.assertEqual(path.read_bytes(), self.blobs[checkpoint_key(number)])
        return path

    def test_reuses_checkpoint_across_jobs_and_token_renewal(self):
        self.stage(1, "first")
        self.stage(1, "second", source=container("sig=renewed"))

        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(len(list(self.cache.rglob("*.pt"))), 1)

    def test_isolates_checkpoints_with_same_key_in_different_containers(self):
        first = self.stage(1, "first")
        self.blobs[checkpoint_key(1)] = b"different container"
        self.stage(1, "second", source=container(name="other"))

        self.assertEqual(self.download.call_count, 2)
        self.assertEqual(first.read_bytes(), b"1")

    def test_reuses_checkpoint_when_cache_and_job_are_on_different_filesystems(self):
        with patch.object(checkpoint_cache.os, "link", side_effect=OSError(errno.EXDEV, "different mounts")):
            self.stage(1, "first")
            self.stage(1, "second")

        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(len(list(self.cache.glob("*.pt"))), 1)

    def test_evicts_least_recently_used_checkpoint_at_count_limit(self):
        original_paths = [self.stage(number, f"initial-{number}") for number in range(1, 6)]
        self.stage(1, "touch-first")
        self.stage(6, "sixth")

        self.assertEqual(len(list(self.cache.rglob("*.pt"))), 5)
        self.assertEqual(original_paths[1].read_bytes(), self.blobs[checkpoint_key(2)])
        self.stage(1, "retained")
        self.assertEqual(self.download.call_count, 6)
        self.stage(2, "evicted")
        self.assertEqual(self.download.call_args.args[0], checkpoint_key(2))
        self.assertEqual(self.download.call_count, 7)

    def test_respects_byte_limit_and_stages_oversized_checkpoint_uncached(self):
        for number, size in enumerate((4, 4, 3, 11), 1):
            self.blobs[checkpoint_key(number)] = bytes([number]) * size
        with patch.object(checkpoint_cache, "MAX_CACHE_BYTES", 10):
            for number in range(1, 5):
                self.stage(number, f"initial-{number}")
            self.stage(4, "oversized-again")
            self.stage(2, "retained-second")
            self.stage(3, "retained-third")

            self.assertEqual(self.download.call_count, 5)
            self.assertEqual(sum(path.stat().st_size for path in self.cache.rglob("*.pt")), 7)
            self.stage(1, "evicted-first")
            self.assertEqual(self.download.call_count, 6)

    def test_failed_download_can_retry_without_using_partial_bytes(self):
        def partial_download(key, destination, *, container):
            destination.write_bytes(b"partial")
            raise OSError("connection interrupted")

        self.download.side_effect = partial_download
        with self.assertRaisesRegex(OSError, "connection interrupted"):
            self.stage(1, "failed")

        self.assertEqual(list(self.cache.rglob("*.pt")), [])
        self.download.side_effect = self.download_blob
        self.stage(1, "retried")
        self.stage(1, "reused")
        self.assertEqual(self.download.call_count, 2)

    def test_processes_share_one_download(self):
        ctx = multiprocessing.get_context("spawn")
        start = ctx.Barrier(2, timeout=10)
        download_log = self.root / "downloads.log"
        destinations = [self.root / f"process-{number}" / "weights.pt" for number in range(2)]
        processes = []
        for destination in destinations:
            destination.parent.mkdir()
            process = ctx.Process(target=stage_in_process, args=(destination, download_log, start))
            process.start()
            self.addCleanup(stop_process, process)
            processes.append(process)

        for process in processes:
            process.join(timeout=10)
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(download_log.read_text().splitlines(), [checkpoint_key(1)])
        self.assertEqual([path.read_bytes() for path in destinations], [b"shared", b"shared"])


if __name__ == "__main__":
    unittest.main()
