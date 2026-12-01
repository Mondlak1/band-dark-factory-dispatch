"""Small threaded HTTP adapter; decision logic lives in service.py."""

import gc
import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from model import ApiError
from service import Service, error_response
from storage import Store

LOCK = threading.RLock()
# State and request data are acyclic. Keep collection outside the one-second
# request path; reset and import have their own ten-second timeout.
gc.disable()
APP = Service(Store(os.environ.get("DATA_DIR", "/data")))
STATIC_ROOT = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "/console": ("console.html", "text/html; charset=utf-8"),
    "/static/console.css": ("console.css", "text/css; charset=utf-8"),
    "/static/console.js": ("console.js", "text/javascript; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def do_GET(self):
        resource = STATIC_FILES.get(urlsplit(self.path).path)
        if resource is not None:
            filename, content_type = resource
            data = (STATIC_ROOT / filename).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'self'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)
            return
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def handle_request(self, method):
        raw_json = None
        try:
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ApiError(422, "validation_failed") from None
            if size < 0 or size > 20_000_000:
                raise ApiError(422, "validation_failed")
            raw = self.rfile.read(size) if method == "POST" else b""
            url = urlsplit(self.path)
            with LOCK:
                if method == "GET" and url.path == "/_test/export":
                    status, body = 200, None
                    raw_json = APP.export_json()
                else:
                    status, body = APP.handle(method, url.path, url.query,
                                              self.headers.get("Authorization"), raw,
                                              self.headers.get("Idempotency-Key"))
                if status == 204 and url.path in ("/_test/reset", "/_test/import"):
                    gc.collect()
        except ApiError as exc:
            status, body = error_response(exc)
        except Exception:
            self.log_exception()
            status, body = 500, {"error": {"code": "internal_error", "message": "internal error"}}
        data = (raw_json if raw_json is not None else b"" if body is None else
                json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def log_exception(self):
        import traceback
        traceback.print_exc()


class Server(ThreadingHTTPServer):
    request_queue_size = 128


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    Server(("0.0.0.0", port), Handler).serve_forever()
