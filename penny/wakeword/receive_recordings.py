"""Receive "Hey Penny" recordings on this Mac, over the family's own network (Tailscale), for a few minutes.

    python3 receive_recordings.py ADDRESS [--port 8765] [--minutes 5]     # saves to ~/penny-wakeword/real_raw

The page that has Home Assistant open fetches each recording (view_assist.penny_voice, action wake_samples) and
posts it here. Only listens on ADDRESS, only takes small WAV files with the names Penny gives them, never sends
anything back, and stops by itself.
"""

import argparse
import os
import re
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

NAME = re.compile(r"/([a-z0-9]{1,20}_\d{8}T\d{9}_[a-z]{1,12}\.wav)")
FOLDER = Path(os.environ.get("WORK", Path.home() / "penny-wakeword")) / "real_raw"


class Handler(BaseHTTPRequestHandler):
    def _answer(self, code):
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", "http://homeassistant.local")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_OPTIONS(self):  # noqa: N802
        self._answer(204)

    def do_POST(self):  # noqa: N802
        match, size = NAME.fullmatch(self.path), int(self.headers.get("Content-Length") or 0)
        if not match or not 44 < size < 1_500_000:
            return self._answer(400)
        data = self.rfile.read(size)
        if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            return self._answer(400)
        FOLDER.mkdir(parents=True, exist_ok=True)
        (FOLDER / match[1]).write_bytes(data)
        self._answer(204)


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("address")
    a.add_argument("--port", type=int, default=8765)
    a.add_argument("--minutes", type=float, default=5)
    o = a.parse_args()
    server = HTTPServer((o.address, o.port), Handler)
    server.timeout = 5
    print(f"listening on {o.address}:{o.port} for {o.minutes:g} minutes", flush=True)
    end = time.time() + o.minutes * 60
    while time.time() < end:
        server.handle_request()
    print(f"done, {len(list(FOLDER.glob('*.wav')))} recordings in {FOLDER}")
