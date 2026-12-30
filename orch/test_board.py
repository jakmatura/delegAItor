import urllib.error
import os
import urllib.error
import threading
import urllib.parse
import urllib.request
import urllib.error
import pytest

from forum import Forum
from board_server import serve


def test_board_server_get_post_and_host_checks(tmp_path):
    forum = Forum(str(tmp_path))
    forum.post("bot", "<script>alert('x')</script>", kind="note")
    server, port = serve(forum, str(tmp_path))
    base = f"http://127.0.0.1:{port}"
    try:
        with urllib.request.urlopen(base + "/", timeout=2) as response:
            html = response.read().decode("utf-8")
        assert "&lt;script&gt;" in html
        assert 'name="stage"' in html

        data = urllib.parse.urlencode({"text": "please use request", "stage": "request"}).encode()
        request = urllib.request.Request(base + "/reply", data=data, method="POST")
        request.add_header("Host", f"127.0.0.1:{port}")
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
        with urllib.request.urlopen(request, timeout=2) as response:
            assert response.status == 200

        posts = forum.posts()
        assert posts[-1]["author"] == "you"
        assert posts[-1]["kind"] == "reply"
        inbox = (tmp_path / "inbox.md").read_text()
        assert "re:request" in inbox
        assert "please use request" in inbox
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("text", ["", "x" * 2001])
def test_board_server_rejects_bad_reply(tmp_path, text):
    forum = Forum(str(tmp_path))
    server, port = serve(forum, str(tmp_path))
    try:
        data = urllib.parse.urlencode({"text": text, "stage": "everyone"}).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/reply", data=data,
            headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(request, timeout=2)
        assert exc.value.code == 400
    finally:
        server.shutdown()
        server.server_close()


def test_board_server_rejects_an_oversized_declared_body_without_reading_it(tmp_path):
    """A huge Content-Length must not make the loopback server block or allocate."""
    import http.client
    server, port = serve(Forum(str(tmp_path)), str(tmp_path))
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.putrequest("POST", "/reply")
        conn.putheader("Host", f"127.0.0.1:{port}")
        conn.putheader("Content-Type", "application/x-www-form-urlencoded")
        conn.putheader("Content-Length", "999999999")
        conn.endheaders()  # no body: the server must answer before waiting for it
        response = conn.getresponse()
        assert response.status == 413
        conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_board_server_rejects_foreign_host(tmp_path):
    forum = Forum(str(tmp_path))
    server, port = serve(forum, str(tmp_path))
    try:
        data = urllib.parse.urlencode({"text": "hello", "stage": "everyone"}).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/reply", data=data,
            headers={"Host": "example.com", "Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(request, timeout=2)
        assert exc.value.code == 403
    finally:
        server.shutdown()
        server.server_close()


def test_host_check_accepts_loopback_names_on_any_port_and_rejects_others(tmp_path):
    import urllib.request
    from forum import Forum
    from board_server import serve
    srv, port = serve(Forum(str(tmp_path)), str(tmp_path))
    try:
        for host, ok in (("localhost:9999", True), ("127.0.0.1:1", True), ("evil.com", False), ("evil.com:8765", False)):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Host": host})
            try:
                code = urllib.request.urlopen(req).status
            except urllib.error.HTTPError as e:
                code = e.code
            assert (code == 200) == ok, host
    finally:
        srv.shutdown()


def test_board_is_live_during_vplan_and_ensure_board_is_idempotent(tmp_path):
    import types, urllib.request
    import orch2
    from forum import Forum
    from vplan import run_vplan

    orch2.ledger = open(str(tmp_path / "led.jsonl"), "w")
    a = types.SimpleNamespace(run_dir=str(tmp_path), board_port=0, task_oracle="t", src="m.py", project="p")
    forum = a._forum = Forum(str(tmp_path))
    srv, port = orch2.ensure_board(a, forum)
    try:
        assert orch2.ensure_board(a, forum) == (srv, port)
        seen = []

        class Oracle:
            def ask(self, kind, prompt):
                page = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
                seen.append((kind, "request" in page and "<svg" in page, "Planner" in page))
                return "OK" if kind == "vplan-units-review" else "PART a: x\nNOT CHECKED: y"

        run_vplan(a, Oracle(), forum, lambda n, p: "def test_x():\n    assert True\n")
        assert seen[0][1] and any(s[2] for s in seen[1:])  # V strip from the first ask; Planner notes appear mid-run
    finally:
        srv.shutdown()
