from __future__ import annotations

import html
import hashlib
import threading
import json
import os
import random
import re
import time


ALIASES = [
    ("Ada", "the minimalist: plain loops, fewest moving parts"),
    ("Bram", "the precomputer: tables and caches first"),
    ("Cleo", "the sceptic: validates inputs and writes edge-case tests first"),
    ("Dov", "the architect: small composable pieces"),
    ("Edda", "the literalist: mirrors the spec section by section"),
    ("Finn", "the vectoriser: array operations, few loops"),
]


def assign_identities(n: int, seed: str) -> list[tuple[str, str]]:
    if n < 0 or n > len(ALIASES):
        raise ValueError("n must be between 0 and 6")
    return random.Random(seed).sample(ALIASES, n)


class Forum:
    _lock = threading.RLock()  # board server thread and board loop both post

    def __init__(self, run_dir: str, clock=time.time):
        self.run_dir = os.path.abspath(os.fspath(run_dir))
        os.makedirs(self.run_dir, exist_ok=True)
        self.clock = clock
        self._thread_path = os.path.join(self.run_dir, "thread.jsonl")
        self._log_path = os.path.join(self.run_dir, "thread.log")
        self._html_path = os.path.join(self.run_dir, "thread.html")
        self._workers = {}
        self._posts = []
        self._outbox_offsets = {}
        self._thread_writes = {}

        self.register("mod", "Mod", "", "mod")
        self.register("prof", "Prof", "", "prof")
        self.register("bot", "Bot", "", "bot")
        self.register("planner", "Planner", "", "planner")
        self.register("you", "You", "", "you")
        self._load()

    def register(self, wid: str, alias: str, persona: str = "", role: str = "worker") -> None:
        self._workers[wid] = {
            "alias": alias,
            "persona": persona,
            "role": role,
        }

    def _load(self) -> None:
        if not os.path.exists(self._thread_path):
            return
        with open(self._thread_path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    post = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(post, dict):
                    self._posts.append(post)

    def _next_id(self) -> int:
        if not self._posts:
            return 1
        return max(post.get("id", 0) for post in self._posts) + 1

    def post(self, *args, **kw) -> dict:
        with self._lock:
            return self._post(*args, **kw)

    def _post(
        self,
        author: str,
        text: str,
        reply_to: int | None = None,
        kind: str = "post",
    ) -> dict:
        if author not in self._workers:
            raise KeyError(author)
        stripped = str(text).strip()
        if not stripped:
            raise ValueError("text is empty")
        if len(stripped) > 800:
            stripped = stripped[:800] + "..."

        registered_aliases = {
            record["alias"].lower(): record["alias"]
            for record in self._workers.values()
            if record["alias"]
        }
        mentions = []
        seen = set()
        for match in re.finditer(r"(?<![\w])@([A-Za-z]+)", stripped):
            candidate = match.group(1).lower()
            if candidate in registered_aliases and candidate not in seen:
                seen.add(candidate)
                mentions.append(candidate)

        record = self._workers[author]
        post = {
            "id": self._next_id(),
            "ts": float(self.clock()),
            "author": author,
            "alias": record["alias"],
            "text": stripped,
            "reply_to": reply_to,
            "kind": kind,
            "mentions": mentions,
        }
        self._posts.append(post)
        with open(self._thread_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(post, ensure_ascii=False) + "\n")
        with open(self._log_path, "a", encoding="utf-8") as handle:
            handle.write(self.tail_line(post) + "\n")
        return dict(post)

    def posts(self, since_id: int = 0) -> list[dict]:
        return [dict(post) for post in self._posts if post["id"] > since_id]

    def mentions_of(self, alias: str, since_id: int = 0) -> list[dict]:
        needle = alias.lower()
        return [
            dict(post)
            for post in self._posts
            if post["id"] > since_id and needle in post.get("mentions", [])
        ]

    def sync_outbox(self, wid: str, worktree: str) -> list[dict]:
        if wid not in self._workers:
            raise KeyError(wid)
        if wid == "you":
            raise KeyError("you")
        path = os.path.join(os.fspath(worktree), "OUTBOX.md")
        if not os.path.exists(path):
            return []

        size = os.path.getsize(path)
        offset = self._outbox_offsets.get(wid, 0)
        if size < offset:
            offset = 0
        with open(path, "rb") as handle:
            handle.seek(offset)
            new_bytes = handle.read()
        self._outbox_offsets[wid] = offset + len(new_bytes)
        new_text = new_bytes.decode("utf-8", errors="replace")

        pieces = []
        current = []
        for line in new_text.splitlines():
            if line == "---":
                pieces.append("\n".join(current).strip())
                current = []
            else:
                current.append(line)
        if current:
            pieces.append("\n".join(current).strip())

        posted = []
        for piece in pieces:
            if not piece:
                continue
            lines = piece.splitlines()
            reply_to = None
            if lines and re.fullmatch(r"re:(\d+)", lines[0]):
                reply_to = int(lines[0][3:])
                lines = lines[1:]
            text = "\n".join(lines).strip()
            if not text:
                continue
            kind = "reply" if reply_to is not None else "post"
            if text.startswith("RESULT:"):
                kind, text = "result", text[len("RESULT:"):].strip()
            elif text.startswith("PARTIAL:"):
                kind, text = "partial", text[len("PARTIAL:"):].strip()
            elif text.startswith("PROBLEM:"):
                kind, text = "problem", text[len("PROBLEM:"):].strip()
            if text:
                posted.append(self.post(wid, text, reply_to=reply_to, kind=kind))
        return posted

    def write_thread(self, worktree: str, wid: str, last: int = 25, max_chars: int = 6000) -> bool:
        worktree = os.path.abspath(os.fspath(worktree))
        if wid not in self._workers:
            raise KeyError(wid)
        record = self._workers[wid]
        alias = record["alias"]
        persona = record["persona"]
        header_lines = [
            f"You are {alias}, {persona}.",
            "Write to OUTBOX.md in your worktree root, never to this file.",
            "Separate posts with a line containing only ---.",
            "Start a post with `re:<id>` on its own line to reply to #<id>.",
            "Peers advise; the spec and your task still bind you.",
        ]
        header = "\n".join(header_lines) + "\n"

        selected = self._posts[-max(last, 0):] if last > 0 else []
        post_lines = []
        for post in selected:
            author_record = self._workers.get(post["author"])
            role = author_record["role"] if author_record else "worker"
            reply = f" re:#{post['reply_to']}:" if post.get("reply_to") is not None else ":"
            post_lines.append(
                f"[#{post['id']}] {post['alias']} ({role}){reply} {post['text']}"
            )

        pinned_lines = []
        for kind in ("reply", "ruling"):
            chosen = [post for post in self._posts if post.get("kind") == kind][-3:]
            for post in chosen:
                author_record = self._workers.get(post["author"])
                role = author_record["role"] if author_record else "worker"
                pinned_lines.append(
                    f"[#{post['id']}] {post['alias']} ({role}): {post['text']}"
                )
        pinned_section = "PINNED\n" + "\n".join(pinned_lines) if pinned_lines else ""

        if max_chars < 0:
            max_chars = 0
        while post_lines:
            middle = pinned_section + ("\n" if pinned_section else "")
            content = header + ("\n" if pinned_section or post_lines else "") + middle + "\n".join(post_lines)
            if len(content) <= max_chars:
                break
            post_lines.pop(0)
        middle = pinned_section + ("\n" if pinned_section else "")
        content = header + ("\n" if pinned_section or post_lines else "") + middle + "\n".join(post_lines)
        if len(content) > max_chars:
            content = content[:max_chars]

        path = os.path.join(worktree, "THREAD.md")
        os.makedirs(worktree, exist_ok=True)
        disk_text = None
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as handle:
                disk_text = handle.read()
        previous = self._thread_writes.get(worktree)
        changed = content != previous or content != disk_text
        if disk_text != content:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        self._thread_writes[worktree] = content
        return changed

    def tail_line(self, post: dict) -> str:
        stamp = time.strftime("%H:%M:%S", time.localtime(post["ts"]))
        text = post["text"].replace("\n", " / ").replace("\r", " ")
        text = text[:160]
        return f"{stamp} {post['alias']}: {text}"

    def render_html(self, vstate: dict | None = None) -> str:
        parts = [
            "<!doctype html>",
            '<html><head><meta charset="utf-8">',
            '<meta http-equiv="refresh" content="5">',
            "<title>Forum Thread</title></head><body>",
        ]
        if vstate is not None:
            try:
                from .vplan import render_v_svg
            except ImportError:
                from vplan import render_v_svg

            parts.append(render_v_svg(vstate))
        for post in self._posts:
            alias = post["alias"]
            digest = hashlib.sha256(alias.lower().encode("utf-8")).digest()
            hue = int.from_bytes(digest[:2], "big") % 360
            style = f"border-left: 6px solid hsl({hue}, 65%, 45%)"
            classes = "post"
            if post.get("kind") == "bot":
                classes += " bot"
                style += ";color: #666;font-size: small"
            kind = str(post.get("kind", "post"))
            tag = ""
            if kind in {"result", "partial", "problem", "note", "ruling", "reply"}:
                tag = f'<small> {html.escape(kind.upper())}</small>'
            parts.append(
                f'<div class="{classes}" style="{style}" data-id="{post["id"]}">'
                f'<strong>{html.escape(alias)}</strong>{tag} '
                f'{html.escape(post["text"])}</div>'
            )
        parts.append("</body></html>")
        with open(self._html_path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(parts))
        return self._html_path


def mod_triggers(
    posts: list[dict],
    now: float,
    last_post_ts: dict,
    quiet_seconds: float = 240,
    since_id: int = 0,
) -> list[str]:
    unseen = [post for post in posts if post["id"] > since_id]
    reasons = []
    for post in unseen:
        if "mod" in post.get("mentions", []):
            reasons.append(f"mention:{post['id']}")
    for post in unseen:
        if post.get("kind") == "post" and "CHALLENGE" in post.get("text", "").upper():
            reasons.append(f"challenge:{post['id']}")

    active = [
        wid
        for wid, ts in last_post_ts.items()
        if now - ts <= quiet_seconds
    ]
    for wid, ts in last_post_ts.items():
        if now - ts > quiet_seconds and any(other != wid for other in active):
            reason = f"quiet:{wid}"
            if reason not in reasons:
                reasons.append(reason)
    return reasons


def prof_triggers(
    posts: list[dict],
    since_id: int = 0,
    stuck: list[str] | None = None,
    problem_ticks: dict[int, int] | None = None,
) -> list[str]:
    unseen = [post for post in posts if post["id"] > since_id]
    reasons = []
    for post in unseen:
        if "prof" in post.get("mentions", []):
            reasons.append(f"mention:{post['id']}")
    for post in unseen:
        if post.get("author") == "mod" and "ESCALATE" in post.get("text", "").upper():
            reasons.append(f"escalate:{post['id']}")
    seen = set()
    for wid in stuck or []:
        reason = f"stuck:{wid}"
        if reason not in seen:
            seen.add(reason)
            reasons.append(reason)
    for post in posts:
        if post.get("kind") != "problem":
            continue
        ticks = (problem_ticks or {}).get(post["id"], 0)
        if ticks < 3:
            continue
        has_later_response = any(
            later["id"] > post["id"] and later.get("author") in {"mod", "prof", "you"}
            for later in posts
        )
        if not has_later_response:
            reasons.append(f"problem:{post['id']}")
    return reasons


class Budget:
    def __init__(self, n: int):
        self._left = max(0, int(n))

    @property
    def left(self) -> int:
        return self._left

    def take(self) -> bool:
        if self._left <= 0:
            return False
        self._left -= 1
        return True
