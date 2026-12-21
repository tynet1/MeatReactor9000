"""A stand-in for the Nucleares webserver that serves made-up sample data.

It imitates the behaviour described in RESEARCH.md. It does not simulate the
game: it steps through a fixed list of frames.
"""

import argparse
import json
import threading
import time
from fnmatch import fnmatchcase
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, urlsplit

from .variables import VARIABLES, Kind

# Not 8785, so it can never be mistaken for the real game on the same PC.
DEFAULT_PORT = 8786


def load_sample_frames() -> list[dict[str, str]]:
    """Return the sample frames, each a complete set of raw variable values."""
    path = resources.files(__package__) / "sample_data" / "synthetic_feed.json"
    feed = json.loads(path.read_text(encoding="utf-8"))
    return [{**feed["base"], **frame} for frame in feed["frames"]]


class FakeNucleares:
    """Run the fake server in a background thread. Use as a context manager."""

    def __init__(self, port: int = 0, frames: list[dict[str, str]] | None = None):
        self.frames = frames if frames is not None else load_sample_frames()
        self.frame = 0
        self.requests: list[tuple[str, str]] = []
        """Every request received, as (method, path)."""

        self.delay = 0.0
        """Seconds to wait before answering."""

        self.override: tuple[int, bytes] | None = None
        """If set, answer every GET with this status and body."""

        self._server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}"

    def advance(self) -> None:
        """Move to the next frame, going back to the first after the last."""
        self.frame = (self.frame + 1) % len(self.frames)

    def __enter__(self) -> "FakeNucleares":
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self._server.shutdown()
        self._server.server_close()

    def answer(self, variable: str, value: str) -> str:
        values = self.frames[self.frame]
        if variable == "WEBSERVER_LIST_VARIABLES":
            return "GET:" + ",".join(values) + "\nPOST:RODS_ALL_POS_ORDERED"
        if variable == "WEBSERVER_BATCH_GET":
            patterns = [pattern.strip().upper() for pattern in value.split(",")]
            found = {
                name: self._batch_text(name, text)
                for name, text in values.items()
                if any(fnmatchcase(name, pattern) for pattern in patterns)
            }
            return json.dumps({"values": found, "errors": {}})
        return values.get(variable, "NOT FOUND")

    @staticmethod
    def _batch_text(name: str, text: str) -> str:
        # NuCon found that batch reads return numeric codes for text variables.
        return "0" if VARIABLES.get(name) is Kind.TEXT else text

    def _handler(fake) -> type[BaseHTTPRequestHandler]:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fake.requests.append((self.command, self.path))
                time.sleep(fake.delay)
                if fake.override is not None:
                    self._send(*fake.override)
                    return
                query = parse_qs(urlsplit(self.path).query)
                variable = query.get("variable", [""])[0].upper()
                value = query.get("value", [""])[0]
                self._send(200, fake.answer(variable, value).encode())

            def _refuse(self):
                fake.requests.append((self.command, self.path))
                self._send(405, b"this fake server is read-only")

            do_POST = do_PUT = do_PATCH = do_DELETE = _refuse

            def _send(self, status: int, body: bytes):
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except ConnectionError:
                    pass  # The client gave up waiting.

            def log_message(self, *args):
                pass

        return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve made-up Nucleares sample data.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between frames")
    args = parser.parse_args()
    with FakeNucleares(args.port) as fake:
        print(f"Serving synthetic sample data at {fake.url} (Ctrl+C to stop)", flush=True)
        try:
            while True:
                time.sleep(args.interval)
                fake.advance()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
