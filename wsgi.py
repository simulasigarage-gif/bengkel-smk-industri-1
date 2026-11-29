import email.message
import io
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import app  # noqa: E402

app.init_db()


class WSGIBengkelHandler(app.BengkelHandler):
    """Adapter ringan untuk menjalankan BengkelHandler di atas WSGI (PythonAnywhere)."""

    def __init__(self, environ: dict):
        self.command = environ.get("REQUEST_METHOD", "GET").upper()
        path_info = environ.get("PATH_INFO", "/")
        query_string = environ.get("QUERY_STRING", "")
        self.path = f"{path_info}?{query_string}" if query_string else path_info
        self.request_version = environ.get("SERVER_PROTOCOL", "HTTP/1.1")
        self._remote_addr = environ.get("REMOTE_ADDR", "127.0.0.1")

        headers = email.message.Message()
        if environ.get("CONTENT_TYPE"):
            headers["Content-Type"] = environ["CONTENT_TYPE"]
        if environ.get("CONTENT_LENGTH"):
            headers["Content-Length"] = environ["CONTENT_LENGTH"]
        for key, value in environ.items():
            if key.startswith("HTTP_"):
                header_name = key[5:].replace("_", "-").title()
                headers[header_name] = value
        self.headers = headers

        try:
            content_length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            content_length = 0
        wsgi_input = environ.get("wsgi.input")
        body = wsgi_input.read(content_length) if (wsgi_input and content_length > 0) else b""
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()

        self._wsgi_status = "200 OK"
        self._wsgi_headers: list[tuple[str, str]] = []

    def address_string(self) -> str:
        return self._remote_addr

    def send_response(self, code: int, message: str | None = None) -> None:
        reason = message or self.responses.get(code, ("OK", ""))[0]
        self._wsgi_status = f"{code} {reason}"

    def send_header(self, keyword: str, value: str) -> None:
        self._wsgi_headers.append((keyword, str(value)))

    def end_headers(self) -> None:
        pass


def application(environ: dict, start_response):
    handler = WSGIBengkelHandler(environ)
    method = getattr(handler, f"do_{handler.command}", None)
    if method is None:
        handler.send_json(405, {"error": f"Method {handler.command} tidak didukung."})
    else:
        method()
    start_response(handler._wsgi_status, handler._wsgi_headers)
    return [handler.wfile.getvalue()]
