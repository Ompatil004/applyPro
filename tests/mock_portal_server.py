"""Standalone local mock Workday and Greenhouse career portal server for safe live UI dry-runs."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.test_automation_e2e import CAPTCHA_MOCK_HTML, GENERIC_PORTAL_HTML, WORKDAY_MOCK_HTML


class MockPortalHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/workday"):
            body = WORKDAY_MOCK_HTML.encode("utf-8")
        elif self.path.startswith("/captcha"):
            body = CAPTCHA_MOCK_HTML.encode("utf-8")
        else:
            body = GENERIC_PORTAL_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


def main(host: str = "127.0.0.1", port: int = 8099) -> None:
    server = ThreadingHTTPServer((host, port), MockPortalHandler)
    print(f"Mock portals listening at http://{host}:{port}/workday and http://{host}:{port}/greenhouse", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
