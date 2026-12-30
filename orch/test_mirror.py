from types import SimpleNamespace
import json
import urllib.request

import pytest

from mirror import (
    ForgejoMirror,
    GitHubMirror,
    Mirror,
    format_comment,
    format_v_line,
    make_mirror,
    parse_target,
)


def post(post_id, text="hello", kind="post", reply_to=None, alias="Ada"):
    return {"id": post_id, "ts": "2026-01-01", "author": "ada",
            "alias": alias, "text": text, "reply_to": reply_to,
            "kind": kind, "mentions": []}


class FakeRun:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, args, capture_output=False, text=False):
        self.calls.append((args, capture_output, text))
        return self.responses.pop(0)


def result(stdout="", stderr="", returncode=0):
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


class FakeHttp:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, request, timeout=None):
        self.calls.append((request, timeout))
        return FakeResponse(self.responses.pop(0))


def test_format_comment_plain_and_reply():
    assert format_comment(post(7, "world", reply_to=3)) == "**Ada** (#7, re #3):\n\nworld"


def test_format_comment_bot_is_italic():
    assert format_comment(post(8, "done", kind="bot", alias="Bot")) == "_Bot: done_"


def test_github_private_check_passes():
    run = FakeRun([result("true\n")])
    mirror = GitHubMirror("Release", "acme/private", run=run)
    assert run.calls[0][0][:3] == ["gh", "repo", "view"]


@pytest.mark.parametrize("stdout", ["false", ""])
def test_github_refuses_public_or_empty_repo(stdout):
    run = FakeRun([result(stdout)])
    with pytest.raises(PermissionError):
        GitHubMirror("Release", "acme/private", run=run)


def test_github_private_check_command_failure():
    run = FakeRun([result(stderr="denied", returncode=1)])
    with pytest.raises(PermissionError):
        GitHubMirror("Release", "acme/private", run=run)


def test_github_open_parses_last_url_and_issue_number():
    run = FakeRun([result("true"), result("warning\nhttps://github.com/acme/private/issues/42\n")])
    mirror = GitHubMirror("Release", "acme/private", run=run)
    assert mirror.open("body") == "https://github.com/acme/private/issues/42"
    assert mirror.issue_number == 42


def test_github_comment_uses_formatted_body():
    run = FakeRun([result("true"), result()])
    mirror = GitHubMirror("Release", "acme/private", run=run)
    mirror.issue_number = 42
    mirror.comment(post(9, "hello", reply_to=4))
    assert run.calls[-1][0] == [
        "gh", "issue", "comment", "42", "--repo", "acme/private",
        "--body", "**Ada** (#9, re #4):\n\nhello",
    ]


def test_push_is_ordered_and_idempotent():
    mirror = Mirror("T")
    seen = []

    def comment(item):
        seen.append(item["id"])

    mirror.comment = comment
    posts = [post(5), post(2), post(3), post(2)]
    assert mirror.push(posts) == 3
    assert seen == [2, 3, 5]
    assert mirror.push(posts) == 0


def test_push_stops_on_failure_and_keeps_last_success():
    mirror = Mirror("T")
    seen = []

    def comment(item):
        seen.append(item["id"])
        if item["id"] == 3:
            raise RuntimeError("failed")

    mirror.comment = comment
    assert mirror.push([post(3), post(2), post(4)]) == 1
    assert seen == [2, 3]
    assert mirror.last_id == 2


def test_parse_target_github_and_forgejo():
    assert parse_target("github:owner/repo") == ("github", {"repo": "owner/repo"})
    assert parse_target("forgejo:http://localhost:3000/owner/repo") == (
        "forgejo", {"base_url": "http://localhost:3000", "repo": "owner/repo"}
    )


@pytest.mark.parametrize("spec", ["gitlab:x/y", "github:repo", "forgejo:localhost/owner/repo"])
def test_parse_target_rejects_invalid(spec):
    with pytest.raises(ValueError):
        parse_target(spec)


def test_forgejo_open_request_url_headers_and_payload():
    http = FakeHttp([{"number": 12, "html_url": "http://localhost:3000/owner/repo/issues/12"}])
    mirror = ForgejoMirror("Release", "http://localhost:3000", "owner/repo", "secret", http=http)
    assert mirror.open("body") == "http://localhost:3000/owner/repo/issues/12"
    request, timeout = http.calls[0]
    assert timeout == 20
    assert request.full_url == "http://localhost:3000/api/v1/repos/owner/repo/issues"
    assert request.method == "POST"
    assert request.headers["Authorization"] == "token secret"
    assert request.headers["Content-type"] == "application/json"
    assert json.loads(request.data) == {"title": "Release", "body": "body"}


def test_forgejo_comment_request_payload():
    http = FakeHttp([{}])
    mirror = ForgejoMirror("Release", "http://localhost:3000", "owner/repo", "secret", http=http)
    mirror.issue_number = 12
    mirror.comment(post(7, "world"))
    request, timeout = http.calls[0]
    assert request.full_url.endswith("/issues/12/comments")
    assert request.method == "POST"
    assert json.loads(request.data) == {"body": "**Ada** (#7):\n\nworld"}


def test_github_close_comments_then_closes():
    run = FakeRun([result("true"), result(), result()])
    mirror = GitHubMirror("Release", "acme/private", run=run)
    mirror.issue_number = 42
    mirror.close("done")
    assert run.calls[-2][0][-2:] == ["--body", "done"]
    assert run.calls[-1][0] == ["gh", "issue", "close", "42", "--repo", "acme/private"]


def test_make_mirror_missing_forgejo_token():
    with pytest.raises(ValueError):
        make_mirror("forgejo:http://localhost:3000/owner/repo", "T", env={})


def test_format_v_line_state_symbols():
    assert format_v_line({
        "request": "done",
        "subsystems": "working",
        "units": "waiting",
        "reference": "redo",
    }) == "request ✓ → subsystems ● → units ○ → reference ↻"


def test_mirror_set_v_stores_and_noops_when_unchanged():
    mirror = Mirror("T")
    mirror.set_v("request ✓")
    assert mirror.v_line == "request ✓"
    mirror.set_v("request ✓")
    assert mirror.v_line == "request ✓"


def test_github_set_v_edits_issue_with_original_body_prefix():
    run = FakeRun([result("true"), result("https://github.com/acme/private/issues/42\n"), result()])
    mirror = GitHubMirror("Release", "acme/private", run=run)
    mirror.open("original")
    mirror.set_v("request ✓")
    assert run.calls[-1][0] == [
        "gh", "issue", "edit", "42", "--repo", "acme/private",
        "--body", "V: request ✓\noriginal",
    ]
    mirror.set_v("request ✓")
    assert len(run.calls) == 3


def test_github_set_v_failure_never_raises():
    run = FakeRun([result("true"), result("https://github.com/acme/private/issues/42\n"),
                   result(stderr="denied", returncode=1)])
    mirror = GitHubMirror("Release", "acme/private", run=run)
    mirror.open("original")
    mirror.set_v("request ✓")


def test_forgejo_set_v_patches_issue_body():
    http = FakeHttp([
        {"number": 12, "html_url": "http://localhost:3000/owner/repo/issues/12"},
        {},
    ])
    mirror = ForgejoMirror("Release", "http://localhost:3000", "owner/repo", "secret", http=http)
    mirror.open("original")
    mirror.set_v("request ●")
    request, timeout = http.calls[-1]
    assert timeout == 20
    assert request.full_url.endswith("/issues/12")
    assert request.method == "PATCH"
    assert json.loads(request.data) == {"body": "V: request ●\noriginal"}


def test_forgejo_set_v_failure_never_raises():
    http = FakeHttp([
        {"number": 12, "html_url": "http://localhost:3000/owner/repo/issues/12"},
    ])

    def failing_http(request, timeout=None):
        raise RuntimeError("offline")

    mirror = ForgejoMirror("Release", "http://localhost:3000", "owner/repo", "secret", http=failing_http)
    mirror.issue_number = 12
    mirror.original_body = "original"
    mirror.set_v("request ○")
