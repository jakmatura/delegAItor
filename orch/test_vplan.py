import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vplan import Inbox, ULTRA_PREFIX, VState, render_v_svg, run_vplan
from forum import Forum
from orch2 import build_parser, publish_thread


def test_vstate_atomic_roundtrip(tmp_path):
    path = tmp_path / "vstate.json"
    state = VState(str(path))

    state.set("request", "working")
    state.set("subsystems", "done")

    assert state.get("request") == "working"
    assert state.get("subsystems") == "done"
    assert json.loads(path.read_text())["request"] == "working"


def test_vstate_rejects_unknown(tmp_path):
    state = VState(str(tmp_path / "vstate.json"))

    with pytest.raises(ValueError):
        state.set("bogus", "waiting")
    with pytest.raises(ValueError):
        state.set("request", "bogus")


def test_redo_from_marks_later_stages(tmp_path):
    state = VState(str(tmp_path / "vstate.json"))
    state.set("request", "done")
    state.set("subsystems", "done")
    state.set("units", "done")
    state.set("reference", "done")

    state.redo_from("subsystems")

    assert state.get("request") == "done"
    assert state.get("subsystems") == "redo"
    assert state.get("units") == "redo"
    assert state.get("reference") == "redo"


def test_inbox_reads_only_new(tmp_path):
    path = tmp_path / "inbox.md"
    inbox = Inbox(str(path))

    path.write_text("one\n")
    assert inbox.read_new() == [{"stage": None, "text": "one"}]
    assert inbox.read_new() == []

    with path.open("a", encoding="utf-8") as handle:
        handle.write("---\ntwo\n")
    assert inbox.read_new() == [{"stage": None, "text": "two"}]
    assert inbox.read_new() == []


def test_inbox_re_line(tmp_path):
    path = tmp_path / "inbox.md"
    path.write_text("re:request\nkeep noise out")

    assert Inbox(str(path)).read_new() == [
        {"stage": "request", "text": "keep noise out"}
    ]


def test_inbox_unknown_stage(tmp_path):
    path = tmp_path / "inbox.md"
    path.write_text("re:bogus\nx")

    assert Inbox(str(path)).read_new() == [
        {"stage": None, "text": "re:bogus\nx"}
    ]


def test_inbox_missing_file_empty(tmp_path):
    assert Inbox(str(tmp_path / "missing.md")).read_new() == []


def test_inbox_re_only_entry(tmp_path):
    path = tmp_path / "inbox.md"
    path.write_text("re:request")

    assert Inbox(str(path)).read_new() == [
        {"stage": "request", "text": ""}
    ]


def test_render_v_svg_colors():
    svg = render_v_svg({
        "request": "done",
        "subsystems": "working",
        "units": "redo",
        "reference": "waiting",
    })

    assert svg.startswith("<svg")
    assert "#f9a825" in svg
    assert svg.count("<rect") == 4
    for stage in ("request", "subsystems", "units", "reference"):
        assert stage in svg


class FakeForum:
    def __init__(self):
        self.posts = []

    def post(self, author, text, reply_to=None, kind="post"):
        post = {"author": author, "text": text, "reply_to": reply_to, "kind": kind}
        self.posts.append(post)
        return post


class FakeArgs:
    def __init__(self, run_dir):
        self.task_oracle = "build a tiny parser"
        self.src = "parser.py"
        self.run_dir = str(run_dir)
        self.project = "demo"


class HappyOracle:
    def __init__(self, inbox_path=None):
        self.prompts = []
        self.kinds = []
        self.inbox_path = inbox_path
        self.subsystems_calls = 0

    def ask(self, kind, prompt):
        self.kinds.append(kind)
        self.prompts.append(prompt)
        if kind == "vplan-request":
            return "Goal: parse text\nConstraints: stdlib\nBottlenecks: none\nAcceptance:\n- parser works"
        if kind == "vplan-subsystems":
            self.subsystems_calls += 1
            return ("PARTS:\nPART parser: parse one line\nPART utility: format output\n"
                    "Interfaces: parser.parse(text)\nNOT CHECKED:\n- performance")
        if kind == "vplan-units-review":
            return "OK"
        if kind == "vplan-units-edit":
            return "def test_edited():\n    assert True\n"
        raise AssertionError(kind)


def test_happy_path_order_and_opus_call_count(tmp_path):
    oracle = HappyOracle()
    forum = FakeForum()
    cheap_calls = []

    def ask_cheap(name, prompt):
        cheap_calls.append((name, prompt))
        if name == "reference":
            return "def parse(text):\n    return text\n"
        return "def test_" + name.replace("-", "_") + "():\n    assert True\n"

    spec, contract, reference, not_checked = run_vplan(
        FakeArgs(tmp_path), oracle, forum, ask_cheap
    )

    assert len(oracle.kinds) == 3
    assert oracle.kinds[:3] == ["vplan-request", "vplan-subsystems", "vplan-units-review"]
    assert "Goal: parse text" in spec
    assert "PART parser" in spec
    assert "test_unit_parser" in contract
    assert "test_unit_utility" in contract
    assert "def parse(text)" in reference
    assert "performance" in not_checked
    assert len([p for p in forum.posts if p["author"] == "planner"]) == 4

    state = VState(str(tmp_path / "vstate.json"))
    assert all(state.get(stage) == "done" for stage in ("request", "subsystems", "units", "reference"))


def test_posts_one_planner_note_per_stage(tmp_path):
    oracle = HappyOracle()
    forum = FakeForum()
    run_vplan(FakeArgs(tmp_path), oracle, forum, lambda name, prompt: "def test_x():\n    assert True\n")
    notes = [p for p in forum.posts if p["author"] == "planner"]
    assert len(notes) == 4
    assert all(len(p["text"]) <= 800 for p in notes)


def test_ultra_prefix_in_every_opus_prompt(tmp_path):
    oracle = HappyOracle()
    run_vplan(FakeArgs(tmp_path), oracle, FakeForum(), lambda name, prompt: "def test_x():\n    assert True\n")
    assert len(oracle.prompts) == 3
    assert all(prompt.startswith(ULTRA_PREFIX) for prompt in oracle.prompts)


def test_plain_spec_skips_prefix_only_for_worker_spec(tmp_path):
    oracle = HappyOracle()
    run_vplan(
        FakeArgs(tmp_path), oracle, FakeForum(),
        lambda name, prompt: "def test_x():\n    assert True\n",
        plain_spec=True,
    )
    kinds = {kind: prompt for kind, prompt in zip(oracle.kinds, oracle.prompts)}
    assert not kinds["vplan-subsystems"].startswith(ULTRA_PREFIX)
    assert kinds["vplan-request"].startswith(ULTRA_PREFIX)
    assert kinds["vplan-units-review"].startswith(ULTRA_PREFIX)


def test_reply_during_run_redoes_stage(tmp_path):
    inbox = tmp_path / "inbox.md"

    class RedoOracle(HappyOracle):
        def ask(self, kind, prompt):
            self.kinds.append(kind)
            self.prompts.append(prompt)
            if kind == "vplan-request":
                return "Goal: parser"
            if kind == "vplan-subsystems":
                self.subsystems_calls += 1
                if self.subsystems_calls == 1:
                    with inbox.open("a", encoding="utf-8") as handle:
                        handle.write("---\nre:subsystems\nkeep interface small\n")
                return "PART parser: parse text\nNOT CHECKED:\n- speed"
            return "OK"

    oracle = RedoOracle()
    run_vplan(
        FakeArgs(tmp_path), oracle, FakeForum(),
        lambda name, prompt: "def test_x():\n    assert True\n"
    )
    subsystems_prompts = [
        prompt for kind, prompt in zip(oracle.kinds, oracle.prompts)
        if kind == "vplan-subsystems"
    ]
    assert len(subsystems_prompts) == 2
    assert "keep interface small" in subsystems_prompts[1]
    assert oracle.kinds.count("vplan-request") == 1


def test_unknown_stage_reply_posts_notice(tmp_path):
    inbox = tmp_path / "inbox.md"
    inbox.write_text("re:bogus\nplease clarify")

    oracle = HappyOracle()
    forum = FakeForum()
    run_vplan(FakeArgs(tmp_path), oracle, forum, lambda name, prompt: "def test_x():\n    assert True\n")
    assert any("Unknown stage" in post["text"] and "bogus" in post["text"] for post in forum.posts)


def test_units_rejected_twice_opus_edits(tmp_path):
    class RejectOracle(HappyOracle):
        def ask(self, kind, prompt):
            self.kinds.append(kind)
            self.prompts.append(prompt)
            if kind == "vplan-request":
                return "Goal: parser"
            if kind == "vplan-subsystems":
                return "PART parser: parse text\nNOT CHECKED:\n"
            if kind == "vplan-units-review":
                return "NOTES: add edge case"
            if kind == "vplan-units-edit":
                return "```python\ndef test_parser_edited():\n    assert True\n```"
            raise AssertionError(kind)

    oracle = RejectOracle()
    forum = FakeForum()
    _, contract, _, _ = run_vplan(
        FakeArgs(tmp_path), oracle, forum,
        lambda name, prompt: "def test_parser():\n    assert True\n"
    )
    assert oracle.kinds.count("vplan-units-review") == 2
    assert oracle.kinds.count("vplan-units-edit") == 1
    assert len(oracle.kinds) == 5
    assert "test_parser_edited" in contract


def test_opus_edit_without_tests_keeps_cheap_contract(tmp_path):
    class DictOracle(HappyOracle):
        def ask(self, kind, prompt):
            self.kinds.append(kind)
            self.prompts.append(prompt)
            if kind == "vplan-request":
                return "Goal: parser"
            if kind == "vplan-subsystems":
                return "PART parser: parse text\nNOT CHECKED:\n"
            if kind == "vplan-units-review":
                return "NOTES: add edge case"
            if kind == "vplan-units-edit":
                return 'DECISIONS = {"D1": "engine"}\nCONTRACTS = {"tests": []}\n'
            raise AssertionError(kind)

    forum = FakeForum()
    cheap = "def test_a():\n    assert 1\ndef test_b():\n    assert 1\ndef test_c():\n    assert 1\n"
    _, contract, _, _ = run_vplan(FakeArgs(tmp_path), DictOracle(), forum, lambda name, prompt: cheap)
    assert "def test_a" in contract
    assert "DECISIONS" not in contract
    assert any("kept the cheap redraft" in p["text"] for p in forum.posts)


def test_units_redo_redrafts_the_reference(tmp_path):
    """A new unit contract must not reuse a reference generated from the old plan."""
    import time
    inbox = tmp_path / "inbox.md"

    class Oracle(HappyOracle):
        def ask(self, kind, prompt):
            self.kinds.append(kind)
            self.prompts.append(prompt)
            if kind == "vplan-request":
                return "Goal: parser"
            if kind == "vplan-subsystems":
                return "PART parser: parse text\nNOT CHECKED:\n- speed"
            if kind == "vplan-units-review":
                return "OK"
            raise AssertionError(kind)

    refs = []

    def cheap(name, prompt):
        if name == "reference":
            refs.append(prompt)
            if len(refs) == 1:  # ask for a units redo while the first reference is being written
                with inbox.open("a", encoding="utf-8") as handle:
                    handle.write("---\nre:units\nkeep it small\n")
                time.sleep(0.05)
                return "def first_reference():\n    return 1\n"
            return "def second_reference():\n    return 2\n"
        return "def test_parser():\n    assert True\n"

    _, contract, reference, _ = run_vplan(FakeArgs(tmp_path), Oracle(), FakeForum(), cheap)
    assert len(refs) == 2
    assert "second_reference" in reference


def test_flags_parse():
    parser = build_parser()
    args = parser.parse_args([
        "--project", "demo",
        "--task", "build parser",
        "--ledger", "run.jsonl",
        "--src", "parser.py",
        "--tests", "test_parser.py",
        "--vplan",
        "--plain-spec",
    ])
    assert args.vplan
    assert args.plain_spec


def test_board_html_includes_v_strip_when_vstate_exists(tmp_path):
    forum = Forum(str(tmp_path))
    state = VState(str(tmp_path / "vstate.json"))
    state.set("request", "done")
    state.set("subsystems", "working")

    html_path = publish_thread(forum, str(tmp_path))

    html = open(html_path, encoding="utf-8").read()
    assert "<svg" in html
    assert "subsystems" in html


def test_vplan_run_uses_runner_and_validates(tmp_path, monkeypatch):
    import orch2

    contract = (
        "def test_one():\n    assert True\n"
        "def test_two():\n    assert True\n"
        "def test_three():\n    assert True\n"
    )
    calls = []

    def fake_run_vplan(a, oracle, forum, ask_cheap, plain_spec=False):
        calls.append(("run_vplan", plain_spec))
        return "spec", contract, "def reference():\n    return True\n", "none"

    def fake_settle(a, oracle, raw):
        calls.append(("settle", "===" in raw))
        return "spec", contract, "def reference():\n    return True\n", "none"

    events = []
    monkeypatch.setattr(orch2, "run_vplan", fake_run_vplan)
    monkeypatch.setattr(orch2, "settle", fake_settle)
    monkeypatch.setattr(orch2, "log", lambda event, **kw: events.append((event, kw)))
    monkeypatch.setattr(orch2, "POOL", [])
    monkeypatch.setattr(orch2, "write_report", lambda *args: str(tmp_path / "REPORT.md"))
    monkeypatch.setattr(orch2, "settled_usage", lambda **kwargs: {"sessions": {}})

    a = SimpleNamespace(
        contract=None,
        spec=None,
        src="parser.py",
        tests="test_parser.py",
        task_oracle="build parser",
        task="build parser",
        run_dir=str(tmp_path),
        repo="",
        review_contract=False,
        vplan=True,
        plain_spec=True,
        ledger=str(tmp_path / "run.jsonl"),
        difficulty="",
        hypotheses=False,
        inject="",
        escalate_after=2,
        decisions="",
        mirror="",
        max_revisions=3,
    )

    class FakeOracle:
        n = 3
        def close(self):
            return None

    result = orch2.run(a, "demo", 0, FakeOracle())

    assert ("run_vplan", True) in calls
    assert ("settle", True) in calls
    assert "contract_verified" in [event for event, _ in events]
    assert "pass_pending" in [event for event, _ in events]
    assert result["state"] == "FAILED"


def test_chat_go_command_construction():
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from orch import chat

    brief = {"task": "task", "src": "src.py", "tests": "test_src.py",
             "decisions": "decide", "context": []}
    ledger = "/tmp/run.jsonl"
    plain = chat.build_orchestrator_command(
        brief, "/tmp/repo", "/tmp/config.json", "demo", ledger, review=True
    )
    noreview = chat.build_orchestrator_command(
        brief, "/tmp/repo", "/tmp/config.json", "demo", ledger, review=False
    )
    vplan = chat.build_orchestrator_command(
        brief, "/tmp/repo", "/tmp/config.json", "demo", ledger, review=True,
        vplan=True
    )
    vplan_plain = chat.build_orchestrator_command(
        brief, "/tmp/repo", "/tmp/config.json", "demo", ledger, review=True,
        vplan=True, plain_spec=True
    )

    assert "--vplan" not in plain
    assert "--vplan" not in noreview
    assert "--vplan" in vplan
    assert "--plain-spec" not in vplan
    assert "--vplan" in vplan_plain
    assert "--plain-spec" in vplan_plain
