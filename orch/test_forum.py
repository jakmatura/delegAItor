import os
import re
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from forum import (
    ALIASES,
    Budget,
    Forum,
    assign_identities,
    mod_triggers,
    prof_triggers,
)


def test_assign_identities_distinct_and_deterministic():
    one = assign_identities(4, "seed")
    two = assign_identities(4, "seed")
    assert one == two
    assert len({alias for alias, _ in one}) == 4
    assert set(one) <= set(ALIASES)


def test_assign_identities_too_many():
    with pytest.raises(ValueError):
        assign_identities(len(ALIASES) + 1, "seed")


def test_post_ids_and_text_cap(tmp_path):
    forum = Forum(str(tmp_path), clock=lambda: 100.25)
    one = forum.post("mod", "  hello  ")
    two = forum.post("bot", "x" * 801)
    assert one["id"] == 1 and two["id"] == 2
    assert one["text"] == "hello"
    assert len(two["text"]) == 803 and two["text"].endswith("...")
    assert two["ts"] == 100.25


def test_unknown_author_and_empty_text(tmp_path):
    forum = Forum(str(tmp_path), clock=lambda: 1)
    with pytest.raises(KeyError):
        forum.post("nobody", "hello")
    forum.register("W1", "Ada")
    with pytest.raises(ValueError):
        forum.post("W1", " \n ")


def test_mentions_registered_aliases_only_lowercased_deduped(tmp_path):
    forum = Forum(str(tmp_path))
    forum.register("W1", "Ada", "minimal")
    post = forum.post("W1", "@Ada then @ada and @Nobody and @Ada")
    assert post["mentions"] == ["ada"]
    assert forum.mentions_of("ADA")[0]["id"] == post["id"]


def test_thread_jsonl_reload_resumes_ids(tmp_path):
    forum = Forum(str(tmp_path), clock=lambda: 12)
    forum.register("W1", "Ada")
    first = forum.post("W1", "first")
    resumed = Forum(str(tmp_path), clock=lambda: 13)
    second = resumed.post("bot", "second")
    assert first["id"] == 1
    assert second["id"] == 2
    assert resumed.posts()[1]["text"] == "second"


def test_sync_outbox_appends_only_new_content(tmp_path):
    worktree = tmp_path / "wt"
    worktree.mkdir()
    outbox = worktree / "OUTBOX.md"
    outbox.write_text("one\n")
    forum = Forum(str(tmp_path / "run"))
    forum.register("W1", "Ada")
    assert [p["text"] for p in forum.sync_outbox("W1", str(worktree))] == ["one"]
    assert forum.sync_outbox("W1", str(worktree)) == []
    with outbox.open("a") as handle:
        handle.write("two\n")
    assert [p["text"] for p in forum.sync_outbox("W1", str(worktree))] == ["two"]


def test_sync_outbox_truncation_restarts(tmp_path):
    worktree = tmp_path / "wt"
    worktree.mkdir()
    outbox = worktree / "OUTBOX.md"
    outbox.write_text("long first piece")
    forum = Forum(str(tmp_path / "run"))
    forum.register("W1", "Ada")
    forum.sync_outbox("W1", str(worktree))
    outbox.write_text("new")
    assert [p["text"] for p in forum.sync_outbox("W1", str(worktree))] == ["new"]


def test_sync_outbox_splits_replies_and_trailing_piece(tmp_path):
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / "OUTBOX.md").write_text(
        "first\n---\nre:3\nreply text\n---\ntrailing text"
    )
    forum = Forum(str(tmp_path / "run"))
    forum.register("W1", "Ada")
    posted = forum.sync_outbox("W1", str(worktree))
    assert [p["text"] for p in posted] == ["first", "reply text", "trailing text"]
    assert posted[1]["reply_to"] == 3


def test_write_thread_header_and_change_detection(tmp_path):
    run = tmp_path / "run"
    worktree = tmp_path / "wt"
    forum = Forum(str(run))
    forum.register("W1", "Ada", "plain loops")
    forum.post("W1", "hello")
    assert forum.write_thread(str(worktree), "W1")
    assert not forum.write_thread(str(worktree), "W1")
    text = (worktree / "THREAD.md").read_text()
    assert "You are Ada, plain loops." in text
    assert "Write to OUTBOX.md in your worktree root, never to this file." in text
    assert "Separate posts with a line containing only ---." in text
    assert "Start a post with `re:<id>` on its own line to reply to #<id>." in text
    assert "Peers advise; the spec and your task still bind you." in text


def test_write_thread_caps_by_dropping_oldest(tmp_path):
    worktree = tmp_path / "wt"
    forum = Forum(str(tmp_path / "run"))
    forum.register("W1", "Ada", "minimal")
    for i in range(5):
        forum.post("W1", f"message-{i}")
    assert forum.write_thread(str(worktree), "W1", last=5, max_chars=380)
    text = (worktree / "THREAD.md").read_text()
    assert len(text) <= 380
    assert "message-0" not in text
    assert "message-4" in text


def test_write_thread_compares_disk(tmp_path):
    worktree = tmp_path / "wt"
    forum = Forum(str(tmp_path / "run"))
    forum.register("W1", "Ada", "minimal")
    assert forum.write_thread(str(worktree), "W1")
    (worktree / "THREAD.md").write_text("external change")
    assert forum.write_thread(str(worktree), "W1")


def test_tail_line_format_and_limits(tmp_path):
    forum = Forum(str(tmp_path), clock=lambda: 0)
    forum.register("W1", "Ada")
    post = forum.post("W1", "first\nsecond")
    post["text"] = "A" * 200
    line = forum.tail_line(post)
    assert re.fullmatch(r"\d\d:\d\d:\d\d Ada: .+", line)
    assert len(line.split(": ", 1)[1]) <= 160
    assert " / " not in line


def test_render_html_escapes_and_refreshes(tmp_path):
    forum = Forum(str(tmp_path), clock=lambda: 5)
    forum.register("W1", "Ada")
    forum.post("W1", "<script>alert('x')</script>")
    forum.post("bot", "small", kind="bot")
    path = forum.render_html()
    text = open(path, encoding="utf-8").read()
    assert 'http-equiv="refresh"' in text
    assert "&lt;script&gt;" in text
    assert "class=\"bot bot\"" not in text
    assert 'class="bot"' in text or 'class="post bot"' in text


def test_mod_triggers_mentions_and_challenge(tmp_path):
    posts = [
        {"id": 1, "kind": "post", "author": "W1", "text": "hello @mod", "mentions": ["mod"]},
        {"id": 2, "kind": "post", "author": "W2", "text": "this is a challenge", "mentions": []},
        {"id": 3, "kind": "bot", "author": "bot", "text": "CHALLENGE", "mentions": []},
        {"id": 4, "kind": "post", "author": "W1", "text": "old", "mentions": []},
    ]
    assert mod_triggers(posts, 100, {"W1": 100, "W2": 100}, since_id=0) == [
        "mention:1", "challenge:2"
    ]


def test_mod_triggers_quiet_only_with_other_active(tmp_path):
    quiet = {"W1": 0, "W2": 100}
    assert mod_triggers([], 100, quiet, quiet_seconds=10) == ["quiet:W1"]
    assert mod_triggers([], 100, {"W1": 0}, quiet_seconds=10) == []


def test_prof_triggers_all_reason_types():
    posts = [
        {"id": 1, "kind": "post", "author": "W1", "text": "@prof", "mentions": ["prof"]},
        {"id": 2, "kind": "post", "author": "mod", "text": "please ESCALATE this", "mentions": []},
    ]
    assert prof_triggers(posts, stuck=["W2", "W2"]) == [
        "mention:1", "escalate:2", "stuck:W2"
    ]


def test_budget():
    budget = Budget(2)
    assert budget.take() and budget.left == 1
    assert budget.take() and budget.left == 0
    assert not budget.take() and budget.left == 0


def test_render_html_without_vstate_unchanged(tmp_path):
    forum = Forum(str(tmp_path))
    forum.post("bot", "hello")

    path = forum.render_html()
    text = open(path, encoding="utf-8").read()

    assert "<svg" not in text


def test_render_html_with_vstate_has_svg(tmp_path):
    forum = Forum(str(tmp_path))
    forum.post("bot", "hello")

    path = forum.render_html({
        "request": "done",
        "subsystems": "working",
        "units": "waiting",
        "reference": "redo",
    })
    text = open(path, encoding="utf-8").read()

    assert "<svg" in text
    assert "#f9a825" in text


def test_planner_role_registers_and_posts(tmp_path):
    forum = Forum(str(tmp_path))
    forum.register("p1", "Planner", role="planner")

    post = forum.post("p1", "planning")

    assert post["alias"] == "Planner"
    assert forum.posts()[-1]["author"] == "p1"


def test_you_alias_and_worker_tag_kinds(tmp_path):
    forum = Forum(str(tmp_path))
    assert "you" in forum._workers
    assert forum._workers["you"]["alias"] == "You"

    for kind in ("result", "partial", "problem", "note", "ruling", "reply"):
        post = forum.post("you", kind, kind=kind)
        assert post["kind"] == kind


def test_sync_outbox_tag_kinds_and_strips_tag(tmp_path):
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / "OUTBOX.md").write_text(
        "RESULT: shipped\n---\nPARTIAL: still testing\n---\nPROBLEM: test fails"
    )
    forum = Forum(str(tmp_path / "run"))
    forum.register("W1", "Ada")
    posts = forum.sync_outbox("W1", str(worktree))
    assert [(p["kind"], p["text"]) for p in posts] == [
        ("result", "shipped"),
        ("partial", "still testing"),
        ("problem", "test fails"),
    ]


def test_sync_outbox_never_posts_as_you(tmp_path):
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / "OUTBOX.md").write_text("not allowed")
    forum = Forum(str(tmp_path / "run"))
    with pytest.raises(KeyError):
        forum.sync_outbox("you", str(worktree))


def test_write_thread_pins_latest_three_replies_and_rulings(tmp_path):
    worktree = tmp_path / "wt"
    forum = Forum(str(tmp_path / "run"))
    forum.register("W1", "Ada")
    for i in range(4):
        forum.post("you", f"reply-{i}", kind="reply")
        forum.post("prof", f"ruling-{i}", kind="ruling")
    for i in range(30):
        forum.post("W1", f"filler-{i}")

    assert forum.write_thread(str(worktree), "W1")
    text = (worktree / "THREAD.md").read_text()
    assert "PINNED" in text
    assert "reply-0" not in text
    assert "reply-1" in text and "reply-3" in text
    assert "ruling-0" not in text
    assert "ruling-1" in text and "ruling-3" in text
    assert len(text) <= 6000


def test_prof_triggers_unanswered_problem_after_three_ticks():
    posts = [
        {"id": 1, "kind": "problem", "author": "W1", "text": "broken", "mentions": []},
    ]
    assert prof_triggers(posts, problem_ticks={1: 2}) == []
    assert prof_triggers(posts, problem_ticks={1: 3}) == ["problem:1"]
    answered = posts + [
        {"id": 2, "kind": "post", "author": "you", "text": "use another way", "mentions": []},
    ]
    assert prof_triggers(answered, problem_ticks={1: 3}) == []
