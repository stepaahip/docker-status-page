"""
Fake Docker socket for testing the proxy: answers every request with 200 "stub".

The proxy is tested against this stub instead of the real Docker socket, so a request that
the proxy wrongly lets through (e.g. DELETE /containers/...) reaches nothing real.

Usage: python3 stub_docker.py /path/to/docker.sock
"""

from __future__ import annotations

import os
import socketserver
import sys
from http.server import BaseHTTPRequestHandler


class StubHandler(BaseHTTPRequestHandler):
    def answer(self) -> None:
        # Read a request body, if any, so the connection stays usable
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        body = b"stub"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # Every method gets the same answer: the proxy, not the stub, must refuse
    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = answer

    def address_string(self) -> str:
        return "proxy"  # unix sockets have no client address

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - name from the base class
        pass  # quiet: the test script prints the results


class StubServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main() -> None:
    path = sys.argv[1]
    if os.path.exists(path):
        os.unlink(path)
    with StubServer(path, StubHandler) as server:
        # The proxy runs as another user (haproxy, UID 99) and must be able to connect
        os.chmod(path, 0o666)  # noqa: S103 - temporary test socket, answers only "stub"
        server.serve_forever()


if __name__ == "__main__":
    main()
