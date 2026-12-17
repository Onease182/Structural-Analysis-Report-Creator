"""python -m src.frontend [--port N] [--no-browser]: start the input front end on 127.0.0.1 (TASKS T16)."""
from __future__ import annotations

import argparse
import socket
import threading
import webbrowser

from src.frontend.app import create_app


def free_port(start: int) -> int:
    for port in range(start, start + 50):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit(f"no free port from {start} to {start + 49}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args(argv)
    port = free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Structural Report Creator inputs: {url}  (close this window to stop)")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    # Flask's own server: one local user on 127.0.0.1 only (never bound to a network address)
    create_app().run(host="127.0.0.1", port=port, threaded=True, use_reloader=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
