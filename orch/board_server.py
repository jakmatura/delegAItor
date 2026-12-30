from __future__ import annotations

import html
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs


def serve(forum, run_dir, port=0):
    """Start a loopback-only HTTP board server and return (server, port)."""
    run_dir = os.path.abspath(os.fspath(run_dir))
    os.makedirs(run_dir, exist_ok=True)
    write_lock = threading.Lock()

    class BoardHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _host_is_local(self):
            # hostname only: an SSH tunnel may use a different local port; DNS-rebinding hosts still fail
            host = self.headers.get("Host", "").lower().rsplit(":", 1)[0].strip("[]")
            return host in ("127.0.0.1", "localhost")

        def do_GET(self):
            if self.path != "/":
                self.send_error(404)
                return
            if not self._host_is_local():
                self.send_error(403)
                return

            vstate = None
            state_path = os.path.join(run_dir, "vstate.json")
            if os.path.exists(state_path):
                try:
                    import json
                    with open(state_path, "r", encoding="utf-8") as handle:
                        vstate = json.load(handle)
                except (OSError, json.JSONDecodeError):
                    vstate = None

            try:
                page_path = forum.render_html(vstate=vstate)
                with open(page_path, "r", encoding="utf-8") as handle:
                    page = handle.read()
            except Exception:
                page = "<!doctype html><html><body></body></html>"
            form = (
                '<form method="POST" action="/reply">'
                '<textarea name="text" maxlength="2000"></textarea><br>'
                '<select name="stage">'
                '<option value="everyone">everyone</option>'
                '<option value="request">request</option>'
                '<option value="subsystems">subsystems</option>'
                '<option value="units">units</option>'
                '<option value="reference">reference</option>'
                '</select><br><button type="submit">Reply</button></form>'
            )
            if "</body>" in page:
                page = page.replace("</body>", form + "</body>")
            else:
                page += form
            body = page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self._host_is_local():
                self.send_error(403)
                return
            if self.path != "/reply":
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length > 8192:  # 2000 chars after percent-encoding; reject before reading
                self.send_error(413, "payload too large")
                return
            raw = self.rfile.read(length)
            fields = parse_qs(raw.decode("utf-8", errors="replace"))
            raw_text = fields.get("text", [""])[0]
            text = raw_text.strip()
            stage = fields.get("stage", ["everyone"])[0].strip()
            if not text:
                self.send_error(400, "text is empty")
                return
            if len(raw_text) > 2000:
                self.send_error(400, "text is too long")
                return
            if stage not in {"everyone", "request", "subsystems", "units", "reference"}:
                self.send_error(400, "invalid stage")
                return

            with write_lock:
                with open(os.path.join(run_dir, "inbox.md"), "a", encoding="utf-8") as handle:
                    handle.write("---\n")
                    if stage != "everyone":
                        handle.write("re:" + stage + "\n")
                    handle.write(text + "\n")
                forum.post("you", text, kind="reply")

            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", int(port)), BoardHandler)
    actual_port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, actual_port
