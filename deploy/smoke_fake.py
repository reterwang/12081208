"""Synthetic endpoints used only by the isolated container smoke test."""
from __future__ import annotations

import argparse
import hmac
import json
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


USER_CONFIG = {"listen_host": "0.0.0.0", "listen_port": 8080, "key_file": "/run/trade-secrets/api.key",
               "group_id": "R:synthetic-room"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen-host", default=USER_CONFIG["listen_host"])
    parser.add_argument("--listen-port", type=int, default=USER_CONFIG["listen_port"])
    parser.add_argument("--key-file", default=USER_CONFIG["key_file"])
    parser.add_argument("--group-id", default=USER_CONFIG["group_id"])
    arguments = parser.parse_args(argv)
    counts = Counter()
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *values):
            return

        def respond(self, status, body):
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def authorized(self):
            key = Path(arguments.key_file).read_text(encoding="utf-8").strip()
            return hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + key)

        def do_GET(self):
            if self.path == "/healthz":
                return self.respond(200, {"ok": True})
            if self.path == "/metrics" and self.authorized():
                with lock:
                    return self.respond(200, dict(counts))
            return self.respond(403, {"error": "forbidden"})

        def do_POST(self):
            if not self.authorized():
                return self.respond(403, {"error": "forbidden"})
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            try:
                body = json.loads(raw)
            except ValueError:
                return self.respond(400, {"error": "invalid JSON"})
            with lock:
                counts[self.path] += 1
            if self.path == "/v1/chat/completions":
                result = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "synthetic-finish", "type": "function", "function": {"name": "finish", "arguments": json.dumps({
                        "intents": [{"intent": "buy", "filters": {"model": "iPhone 14", "price_max": 2500}}]})}},
                ]}}]}
            elif self.path == "/v1/trade/resolve-member":
                result = {"approved": True, "merchant_id": "synthetic-buyer"}
            elif self.path == "/v1/trade/query-goods":
                result = {"permission_checked": True, "quantity_reliable": True, "products": [
                    {"id": "synthetic-product", "stock_id": "synthetic-stock", "model": "iPhone 14", "price": 2000,
                     "quantity": 2, "status": "available", "version": 1, "seller_id": "synthetic-seller", "group_id": arguments.group_id},
                ]}
            elif self.path == "/v1/trade/result-link":
                result = {"url": "https://example.invalid/results/" + str(body.get("result_id", "synthetic"))}
            elif self.path == "/v1/trade/product-link":
                result = {"url": "https://example.invalid/goods/synthetic"}
            elif self.path == "/v1/trade/private-channel":
                result = {"allowed": False}
            elif self.path in {"/v1/trade/execute", "/v1/channel/send"}:
                return self.respond(403, {"error": "writes disabled in synthetic fixture"})
            else:
                return self.respond(404, {"error": "unknown fixture endpoint"})
            return self.respond(200, result)

    ThreadingHTTPServer((arguments.listen_host, arguments.listen_port), Handler).serve_forever()


if __name__ == "__main__":
    main()
