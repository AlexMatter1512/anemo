"""Expose a private, seekable source to FFmpeg over loopback."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from secrets import token_urlsafe
from threading import Event, Lock, Thread
from typing import BinaryIO


CHUNK_SIZE = 1024 * 1024
BYTE_RANGE = re.compile(r"bytes=(\d{0,20})-(\d{0,20})", re.ASCII)


def _byte_range(value: str, size: int) -> tuple[int, int] | None:
    match = BYTE_RANGE.fullmatch(value)
    if not match or not size:
        return None
    first, last = match.groups()
    if first:
        start = int(first)
        end = min(int(last), size - 1) if last else size - 1
        return (start, end) if start <= end else None
    if last and int(last):
        return max(0, size - int(last)), size - 1
    return None


class _VideoServer(ThreadingHTTPServer):
    # Finish serving in-flight requests before the caller closes the borrowed source.
    daemon_threads = False


@contextmanager
def seekable_video_url(source: BinaryIO) -> Iterator[str]:
    """Serve one borrowed binary stream at a random, temporary path."""
    try:
        source.seek(0, 2)
        size = source.tell()
    except Exception:
        raise OSError("Could not seek the video source.") from None
    token = token_urlsafe(32)
    path = f"/{token}"
    source_lock = Lock()
    source_failed = Event()

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(30)
            super().setup()

        def log_message(self, format, *args):
            pass

        def do_GET(self):
            self._serve(body=True)

        def do_HEAD(self):
            self._serve(body=False)

        def _serve(self, *, body: bool):
            try:
                self._send_video(body)
            except OSError:
                # FFmpeg can abandon an old connection when it seeks.
                pass

        def _send_video(self, body: bool):
            if self.path != path:
                self.send_error(HTTPStatus.NOT_FOUND)
                return

            start, end = 0, size - 1
            value = self.headers.get("Range")
            if value is None:
                self.send_response(HTTPStatus.OK)
            else:
                bounds = _byte_range(value, size)
                if bounds is None:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                start, end = bounds
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            if not body:
                return

            while start <= end:
                try:
                    with source_lock:
                        source.seek(start)
                        chunk = source.read(min(CHUNK_SIZE, end - start + 1))
                except Exception:
                    source_failed.set()
                    return
                if not chunk:
                    source_failed.set()
                    return
                self.wfile.write(chunk)
                start += len(chunk)

    server = _VideoServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}{path}"
    try:
        with server:
            serving = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
            serving.start()
            try:
                yield url
            finally:
                server.shutdown()
                serving.join()
    except Exception as error:
        if source_failed.is_set():
            # A truncated HTTP response is a source failure when the read failed.
            raise OSError("Could not read the video source.") from None
        message = str(error)
        if token in message:
            message = message.replace(url, "the video source").replace(token, "[redacted]")
            if isinstance(error, ValueError):
                raise ValueError(message) from None
            raise RuntimeError(message) from None
        raise
    if source_failed.is_set():
        raise OSError("Could not read the video source.")
