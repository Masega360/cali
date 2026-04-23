"""Local development server for the Cali WhatsApp Calendar Assistant.

Exposes the same webhook routes as the Lambda handler so the assistant can be
tested locally without deploying to AWS.

Routes:
  GET  /webhook  — Meta webhook verification challenge
  POST /webhook  — Inbound WhatsApp message

Run with:
  python infra/server/app.py

Requirements: 8.6
"""
from __future__ import annotations

import json
import sys
import os

# Ensure the project root is on sys.path so that `infra.lambda.handler` and
# the core/adapters packages can be imported when running this file directly.
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from infra.lambda.handler import webhook_handler  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers: translate between Flask / http.server and API Gateway proxy format
# ---------------------------------------------------------------------------

def _flask_request_to_lambda_event(request) -> dict:
    """Convert a Flask Request object into an API Gateway proxy event dict."""
    raw_body = request.get_data(as_text=True)
    return {
        "httpMethod": request.method,
        "path": request.path,
        "queryStringParameters": dict(request.args) or None,
        "headers": dict(request.headers),
        "body": raw_body,
        "isBase64Encoded": False,
    }


def _lambda_response_to_flask(response_dict: dict, make_response, Response):
    """Convert a Lambda response dict into a Flask Response object."""
    status_code = response_dict.get("statusCode", 200)
    body = response_dict.get("body", "")
    headers = response_dict.get("headers", {})
    resp = make_response(body, status_code)
    for key, value in headers.items():
        resp.headers[key] = value
    return resp


# ---------------------------------------------------------------------------
# Flask server (preferred)
# ---------------------------------------------------------------------------

def _create_flask_app():
    from flask import Flask, request, make_response, Response

    app = Flask(__name__)

    @app.route("/webhook", methods=["GET"])
    def webhook_get():
        event = _flask_request_to_lambda_event(request)
        result = webhook_handler(event, context=None)
        return _lambda_response_to_flask(result, make_response, Response)

    @app.route("/webhook", methods=["POST"])
    def webhook_post():
        event = _flask_request_to_lambda_event(request)
        result = webhook_handler(event, context=None)
        return _lambda_response_to_flask(result, make_response, Response)

    return app


# ---------------------------------------------------------------------------
# Stdlib fallback server (http.server)
# ---------------------------------------------------------------------------

def _run_stdlib_server(host: str = "0.0.0.0", port: int = 8080) -> None:
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import urlparse, parse_qs

    class WebhookHandler(BaseHTTPRequestHandler):
        def _build_event(self, method: str) -> dict:
            parsed = urlparse(self.path)
            raw_qs = parse_qs(parsed.query, keep_blank_values=True)
            # parse_qs returns lists; flatten to single values
            qs = {k: v[0] for k, v in raw_qs.items()} if raw_qs else None

            headers = {k: v for k, v in self.headers.items()}

            body = ""
            if method == "POST":
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode("utf-8") if length else ""

            return {
                "httpMethod": method,
                "path": parsed.path,
                "queryStringParameters": qs,
                "headers": headers,
                "body": body,
                "isBase64Encoded": False,
            }

        def _send_lambda_response(self, result: dict) -> None:
            status_code = result.get("statusCode", 200)
            body = result.get("body", "")
            extra_headers = result.get("headers", {})

            encoded = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status_code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            for k, v in extra_headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self):  # noqa: N802
            if urlparse(self.path).path == "/webhook":
                event = self._build_event("GET")
                result = webhook_handler(event, context=None)
                self._send_lambda_response(result)
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):  # noqa: N802
            if urlparse(self.path).path == "/webhook":
                event = self._build_event("POST")
                result = webhook_handler(event, context=None)
                self._send_lambda_response(result)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, fmt, *args):  # suppress default access log noise
            print(f"[server] {fmt % args}")

    server = HTTPServer((host, port), WebhookHandler)
    print(f"[server] Listening on http://{host}:{port} (stdlib http.server fallback)")
    server.serve_forever()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    HOST = os.environ.get("SERVER_HOST", "0.0.0.0")
    PORT = int(os.environ.get("SERVER_PORT", "8080"))

    try:
        import flask  # noqa: F401
        app = _create_flask_app()
        print(f"[server] Listening on http://{HOST}:{PORT} (Flask)")
        app.run(host=HOST, port=PORT, debug=False)
    except ImportError:
        print("[server] Flask not available, falling back to stdlib http.server")
        _run_stdlib_server(host=HOST, port=PORT)
