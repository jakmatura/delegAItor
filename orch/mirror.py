import json
import os
import re
import subprocess
import urllib.parse
import urllib.request


def format_v_line(states: dict) -> str:
    symbols = {
        "done": "✓",
        "working": "●",
        "waiting": "○",
        "redo": "↻",
    }
    stages = ("request", "subsystems", "units", "reference")
    return " → ".join(
        "{} {}".format(stage, symbols.get(states.get(stage, "waiting"), "○"))
        for stage in stages
    )


def format_comment(post: dict) -> str:
    alias = post["alias"]
    text = post["text"]
    if post["kind"] == "bot":
        return "_{}: {}_".format(alias, text)

    reply = ""
    if post["reply_to"] is not None:
        reply = ", re #{}".format(post["reply_to"])
    return "**{}** (#{}{}):\n\n{}".format(alias, post["id"], reply, text)


class Mirror:
    def __init__(self, title: str):
        self.title = title
        self.last_id = 0
        self.issue_number = None
        self.original_body = ""
        self.v_line = None

    def set_v(self, line: str) -> None:
        if line == self.v_line:
            return
        self.v_line = line

    def open(self, body: str) -> str:
        raise NotImplementedError

    def comment(self, post: dict) -> None:
        raise NotImplementedError

    def close(self, summary: str) -> None:
        raise NotImplementedError

    def push(self, posts: list[dict]) -> int:
        pushed = 0
        for post in sorted(posts, key=lambda item: item["id"]):
            if post["id"] <= self.last_id:
                continue
            try:
                self.comment(post)
            except Exception:
                break
            self.last_id = post["id"]
            pushed += 1
        return pushed


def _run_error(result) -> None:
    if getattr(result, "returncode", 1) != 0:
        stderr = getattr(result, "stderr", "") or ""
        raise RuntimeError(stderr[:200])


class GitHubMirror(Mirror):
    def __init__(self, title, repo: str, run=subprocess.run):
        super().__init__(title)
        self.repo = repo
        self.run = run
        args = ["gh", "repo", "view", repo, "--json", "isPrivate", "-q", ".isPrivate"]
        result = run(args, capture_output=True, text=True)
        if getattr(result, "returncode", 1) != 0:
            raise PermissionError("repo is not private: refusing to mirror")
        if (getattr(result, "stdout", "") or "").strip() != "true":
            raise PermissionError("repo is not private: refusing to mirror")

    def open(self, body: str) -> str:
        self.original_body = body
        result = self.run(
            ["gh", "issue", "create", "--repo", self.repo,
             "--title", self.title, "--body", body],
            capture_output=True,
            text=True,
        )
        _run_error(result)
        lines = [line.strip() for line in (getattr(result, "stdout", "") or "").splitlines() if line.strip()]
        if not lines:
            raise RuntimeError("gh issue create returned no URL")
        url = lines[-1]
        match = re.search(r"/(\d+)\s*$", url)
        if not match:
            raise RuntimeError("gh issue create returned no issue number")
        self.issue_number = int(match.group(1))
        return url

    def set_v(self, line: str) -> None:
        if line == self.v_line:
            return
        super().set_v(line)
        if self.issue_number is None:
            return
        body = "V: " + line + "\n" + self.original_body
        try:
            result = self.run(
                ["gh", "issue", "edit", str(self.issue_number),
                 "--repo", self.repo, "--body", body],
                capture_output=True,
                text=True,
            )
            _run_error(result)
        except Exception:
            pass

    def comment(self, post: dict) -> None:
        result = self.run(
            ["gh", "issue", "comment", str(self.issue_number),
             "--repo", self.repo, "--body", format_comment(post)],
            capture_output=True,
            text=True,
        )
        _run_error(result)

    def close(self, summary: str) -> None:
        result = self.run(
            ["gh", "issue", "comment", str(self.issue_number),
             "--repo", self.repo, "--body", summary],
            capture_output=True,
            text=True,
        )
        _run_error(result)
        result = self.run(
            ["gh", "issue", "close", str(self.issue_number), "--repo", self.repo],
            capture_output=True,
            text=True,
        )
        _run_error(result)


class ForgejoMirror(Mirror):
    def __init__(self, title, base_url: str, repo: str, token: str,
                 http=urllib.request.urlopen):
        super().__init__(title)
        self.base_url = base_url.rstrip("/")
        self.repo = repo.strip("/")
        self.token = token
        self.http = http

    def _request(self, method: str, path: str, payload: dict):
        url = self.base_url + "/api/v1/repos/" + self.repo + path
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": "token " + self.token,
                "Content-Type": "application/json",
            },
        )
        with self.http(req, timeout=20) as response:
            return json.loads(response.read())

    def open(self, body: str) -> str:
        self.original_body = body
        result = self._request("POST", "/issues", {"title": self.title, "body": body})
        self.issue_number = result["number"]
        return result["html_url"]

    def set_v(self, line: str) -> None:
        if line == self.v_line:
            return
        super().set_v(line)
        if self.issue_number is None:
            return
        body = "V: " + line + "\n" + self.original_body
        try:
            self._request("PATCH", "/issues/{}".format(self.issue_number), {"body": body})
        except Exception:
            pass

    def comment(self, post: dict) -> None:
        self._request(
            "POST",
            "/issues/{}/comments".format(self.issue_number),
            {"body": format_comment(post)},
        )

    def close(self, summary: str) -> None:
        self._request(
            "POST",
            "/issues/{}/comments".format(self.issue_number),
            {"body": summary},
        )
        self._request("PATCH", "/issues/{}".format(self.issue_number), {"state": "closed"})


def parse_target(spec: str) -> tuple[str, dict]:
    if spec.startswith("github:"):
        repo = spec[len("github:"):].strip("/")
        if len(repo.split("/")) != 2 or any(not part for part in repo.split("/")):
            raise ValueError
        return "github", {"repo": repo}
    if spec.startswith("forgejo:"):
        raw = spec[len("forgejo:"):]
        parsed = urllib.parse.urlparse(raw)
        repo = parsed.path.strip("/")
        if (not parsed.scheme or not parsed.netloc or len(repo.split("/")) != 2
                or any(not part for part in repo.split("/"))):
            raise ValueError
        base_url = "{}://{}".format(parsed.scheme, parsed.netloc)
        return "forgejo", {"base_url": base_url, "repo": repo}
    raise ValueError


def make_mirror(spec: str, title: str, env=os.environ, run=subprocess.run,
                http=urllib.request.urlopen) -> Mirror:
    kind, options = parse_target(spec)
    if kind == "github":
        return GitHubMirror(title, run=run, **options)
    token = env.get("FORGEJO_TOKEN")
    if not token:
        raise ValueError("FORGEJO_TOKEN is required")
    return ForgejoMirror(title, token=token, http=http, **options)
