"""Serve a single immutable offline atlas on the local IPv4 network for a limited time."""

import argparse
import ipaddress
import os
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def serve(path, network, port, hours):
    if (
        not network.ip.is_private
        or network.ip.is_unspecified
        or network.network.prefixlen < 24
    ):
        raise ValueError("Choose a private LAN address with a /24 or narrower subnet")
    page = path.read_bytes()
    route = "/" + (os.getenv("TEMPO_ATLAS_TOKEN") or secrets.token_urlsafe(16))
    host = f"{network.ip}:{port}"

    class Atlas(BaseHTTPRequestHandler):
        def do_GET(self):
            if (
                self.path != route
                or self.headers.get("Host") != host
                or ipaddress.ip_address(self.client_address[0]) not in network.network
            ):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer((str(network.ip), port), Atlas) as server:
        server.timeout = 2
        print(f"http://{host}{route}", flush=True)
        end = time.monotonic() + 3600 * hours
        while time.monotonic() < end:
            server.handle_request()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("address", type=ipaddress.IPv4Interface)
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--hours", type=int, default=12)
    args = parser.parse_args()
    serve(args.path, args.address, args.port, args.hours)
