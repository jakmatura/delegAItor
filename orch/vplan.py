from __future__ import annotations

import json
import os
import tempfile
import threading
import re


STAGES = ("request", "subsystems", "units", "reference")
STATES = ("waiting", "working", "done", "redo")
ULTRA_PREFIX = "Write in caveman ultra: drop articles, filler, hedging; fragments OK; code stays normal.\n\n"


class VState:
    def __init__(self, path: str):
        self.path = os.path.abspath(os.fspath(path))

    def _read(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                value = json.load(handle)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}
        if not isinstance(value, dict):
            return {}
        return value

    def get(self, stage: str) -> str:
        if stage not in STAGES:
            raise ValueError("unknown stage")
        value = self._read().get(stage, "waiting")
        if value not in STATES:
            return "waiting"
        return value

    def set(self, stage: str, state: str) -> None:
        if stage not in STAGES:
            raise ValueError("unknown stage")
        if state not in STATES:
            raise ValueError("unknown state")

        data = self.as_dict()
        data[stage] = state
        directory = os.path.dirname(self.path)
        os.makedirs(directory, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix=".vstate-", suffix=".json", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

    def redo_from(self, stage: str) -> None:
        if stage not in STAGES:
            raise ValueError("unknown stage")
        start = STAGES.index(stage)
        for name in STAGES[start:]:
            self.set(name, "redo")

    def as_dict(self) -> dict[str, str]:
        data = self._read()
        return {
            name: data.get(name, "waiting")
            if data.get(name, "waiting") in STATES
            else "waiting"
            for name in STAGES
        }


class Inbox:
    def __init__(self, path: str):
        self.path = os.path.abspath(os.fspath(path))
        self._offset = 0

    def read_new(self) -> list[dict]:
        try:
            size = os.path.getsize(self.path)
            if size < self._offset:
                self._offset = 0
            with open(self.path, "rb") as handle:
                handle.seek(self._offset)
                new_bytes = handle.read()
            self._offset += len(new_bytes)
        except (FileNotFoundError, OSError):
            return []

        if not new_bytes:
            return []

        text = new_bytes.decode("utf-8", errors="replace")
        pieces = []
        current = []
        for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            if line == "---":
                pieces.append("\n".join(current).strip())
                current = []
            else:
                current.append(line)
        if current:
            pieces.append("\n".join(current).strip())

        replies = []
        for piece in pieces:
            if not piece:
                continue
            lines = piece.split("\n")
            if lines and lines[0].startswith("re:"):
                candidate = lines[0][3:].strip()
                if candidate in STAGES:
                    text = "\n".join(lines[1:]).strip()
                    replies.append({"stage": candidate, "text": text})
                else:
                    replies.append({"stage": None, "text": piece})
            else:
                replies.append({"stage": None, "text": piece})
        return replies


def render_v_svg(states: dict[str, str]) -> str:
    colors = {
        "done": "#2e7d32",
        "working": "#f9a825",
        "redo": "#c62828",
        "waiting": "#3a3f4b",
    }
    rects = []
    for index, stage in enumerate(STAGES):
        state = states.get(stage, "waiting")
        if state not in STATES:
            state = "waiting"
        x, y = 10 + index * 36, 8 + index * 30
        rects.append(
            f'<rect x="{x}" y="{y}" width="130" height="24" rx="6" fill="{colors[state]}" />'
            f'<text x="{x + 65}" y="{y + 16}" text-anchor="middle" '
            f'fill="#ffffff" font-family="sans-serif" font-size="12">{stage}</text>'
        )
    return '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="130">' + "".join(rects) + "</svg>"


def _n_tests(src: str) -> int:
    return len(re.findall(r"^\s*def test_\w+", str(src), re.M))


def _strip_fence(text: str) -> str:
    text = str(text).strip()
    match = re.match(r"^```(?:python)?\s*\n(.*?)\n```$", text, re.S | re.I)
    if match:
        return match.group(1).strip() + "\n"
    return text + ("\n" if text else "")


def _parse_parts(text: str) -> list[tuple[str, str]]:
    parts = []
    for line in str(text).splitlines():
        match = re.match(r"^\s*PART\s+([^:]+?):\s*(.+?)\s*$", line, re.I)
        if match:
            parts.append((match.group(1).strip(), match.group(2).strip()))
    return parts


def _split_not_checked(text: str) -> tuple[str, str]:
    match = re.search(r"(?im)^(?:NOT CHECKED:|===\s*NOT CHECKED\s*===)\s*$", str(text))
    if not match:
        return str(text).strip(), ""
    core = str(text[:match.start()]).strip()
    not_checked = str(text[match.end():]).strip()
    not_checked = re.sub(r"^\n+", "", not_checked)
    return core, not_checked


def _post_summary(forum, stage: str, text: str) -> None:
    first = str(text).strip().splitlines()
    summary = " ".join(line.strip() for line in first if line.strip())[:760]
    forum.post("planner", f"{stage}: {summary}", kind="post")


def _write_plan(run_dir: str, stage: str, text: str) -> None:
    path = os.path.join(run_dir, "PLAN.md")
    os.makedirs(run_dir, exist_ok=True)
    existing = ""
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as handle:
            existing = handle.read()
    marker = f"## {stage}\n"
    if marker in existing:
        before = existing.split(marker, 1)[0]
        previous_sections = re.split(r"\n(?=## (?:request|subsystems|units|reference)\n)", before)
        existing = "\n".join(previous_sections).strip()
    if existing and not existing.endswith("\n"):
        existing += "\n"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(existing + marker + str(text).strip() + "\n")


def run_vplan(a, oracle, forum, ask_cheap, plain_spec=False) -> tuple[str, str, str, str]:
    run_dir = os.path.abspath(os.fspath(a.run_dir))
    os.makedirs(run_dir, exist_ok=True)
    state = VState(os.path.join(run_dir, "vstate.json"))
    inbox = Inbox(os.path.join(run_dir, "inbox.md"))
    for stage in STAGES:
        state.set(stage, "waiting")

    stage_notes = {stage: [] for stage in STAGES}
    request_text = ""
    subsystems_text = ""
    subsystems_core = ""
    not_checked = ""
    contract_src = ""
    reference_src = ""
    reference_result = []
    reference_thread = None
    reference_needs_redraft = False
    reference_generation = 0

    def start_reference() -> None:
        nonlocal reference_thread, reference_generation
        reference_generation += 1
        generation = reference_generation

        def make_reference():
            try:
                text = ask_cheap(
                    "reference",
                    "Generate reference implementation for source file "
                    + str(a.src) + ". Keep code complete and python-only.\n\n"
                    "TASK:\n" + str(a.task_oracle) + "\n\n"
                    "SUBSYSTEMS:\n" + subsystems_core
                )
            except Exception:
                text = ""
            if generation == reference_generation:  # a redraft supersedes this run
                reference_result.append(text)

        reference_thread = threading.Thread(target=make_reference, daemon=True)
        reference_thread.start()

    def drain(current_index: int):
        nonlocal reference_needs_redraft
        changed_index = None
        for entry in inbox.read_new():
            target = entry["stage"]
            note = entry["text"]
            if target is None:
                first_line = note.splitlines()[0].strip() if note.splitlines() else ""
                if first_line.lower().startswith("re:"):
                    unknown = first_line[3:].strip()
                    forum.post("planner", f"Unknown stage in reply: {unknown}", kind="post")
                else:
                    next_index = min(current_index + 1, len(STAGES) - 1)
                    stage_notes[STAGES[next_index]].append(note)
                continue
            if target not in STAGES:
                continue
            state.redo_from(target)
            if target in ("subsystems", "units", "reference") and reference_thread is not None:
                # the plan changed under an already generated reference: regenerate at the reference stage
                reference_needs_redraft = True
            if target == "reference":
                reference_needs_redraft = True
            if note:
                stage_notes[target].append(note)
            changed_index = STAGES.index(target)
        return changed_index

    index = 0
    while index < len(STAGES):
        stage = STAGES[index]
        redirected_index = drain(index)
        if redirected_index is not None:
            index = redirected_index
            continue
        state.set(stage, "working")
        if stage == "request":
            base = (
                "TASK:\n" + str(a.task_oracle) + "\n\n"
                "Read the repo and plan the Request stage. Return at most 10 lines for goal, "
                "constraints, bottlenecks, plus an acceptance-test list.\n"
                "Include goal, constraints, bottlenecks, and acceptance-test names with one-line intent."
            )
            if stage_notes["request"]:
                base += "\n\nREPLY NOTE:\n" + "\n".join(stage_notes["request"])
            request_text = oracle.ask("vplan-request", ULTRA_PREFIX + base)
            _write_plan(run_dir, "request", request_text)
            _post_summary(forum, "request", request_text)
            state.set("request", "done")
            redirected_index = drain(index)
            if redirected_index is not None:
                index = redirected_index
            else:
                index += 1
            continue

        if stage == "subsystems":
            base = (
                "TASK:\n" + str(a.task_oracle) + "\n\n"
                "The Request output is:\n" + request_text + "\n\n"
                "Decompose into subsystems. Ask for lines exactly like:\n"
                "PART <name>: <one line>\n\n"
                "Also return interfaces, build order, risk, integration checks per interface, "
                "and a NOT CHECKED: section with 3 to 6 blind spots."
            )
            if stage_notes["subsystems"]:
                base += "\n\nREPLY NOTE:\n" + "\n".join(stage_notes["subsystems"])
            prompt = base if plain_spec else ULTRA_PREFIX + base
            subsystems_text = oracle.ask("vplan-subsystems", prompt)
            subsystems_core, not_checked = _split_not_checked(subsystems_text)
            _write_plan(run_dir, "subsystems", subsystems_text)
            _post_summary(forum, "subsystems", subsystems_text)

            if reference_thread is None:
                start_reference()

            state.set("subsystems", "done")
            redirected_index = drain(index)
            if redirected_index is not None:
                index = redirected_index
            else:
                index += 1
            continue

        if stage == "units":
            parts = _parse_parts(subsystems_core)
            if not parts:
                parts = [("default", "implement the task unit contracts")]

            contracts = []
            for name, description in parts:
                draft = ask_cheap(
                    "unit-" + re.sub(r"[^a-zA-Z0-9_-]+", "-", name).strip("-").lower(),
                    "Draft a complete python pytest unit-test contract for this part.\n"
                    "Name: " + name + "\nDescription: " + description + "\n"
                    "Task:\n" + str(a.task_oracle) + "\n"
                    "Source: " + str(a.src) + "\n"
                    "Python code only, no markdown fences."
                )
                contracts.append(_strip_fence(draft))

            contract_src = "\n".join(text.strip() for text in contracts if text.strip()) + "\n"
            review_prompt = (
                "Review these unit-test contracts as a diff against the Request and Subsystems plans.\n\n"
                "REQUEST:\n" + request_text + "\n\nSUBSYSTEMS:\n" + subsystems_core + "\n\n"
                "CONTRACT:\n" + contract_src + "\n\n"
                "Return exactly OK if acceptable. Otherwise return NOTES: followed by concise corrections."
            )
            if stage_notes["units"]:
                review_prompt += "\n\nREPLY NOTE:\n" + "\n".join(stage_notes["units"])
            review = oracle.ask("vplan-units-review", ULTRA_PREFIX + review_prompt)

            if not re.match(r"^\s*OK(?:[.!]|$)", str(review).strip(), re.I):
                redraft_prompt = (
                    "Redraft the unit-test contracts using these Opus review notes.\n"
                    "Python code only, no markdown fences.\n\nNOTES:\n" + str(review).strip()
                    + "\n\nCURRENT CONTRACT:\n" + contract_src
                )
                contract_src = ""
                redrafts = []
                for name, description in parts:
                    redraft = ask_cheap(
                        "unit-redraft-" + re.sub(r"[^a-zA-Z0-9_-]+", "-", name).strip("-").lower(),
                        redraft_prompt + "\n\nPART:\n" + name + ": " + description
                    )
                    redrafts.append(_strip_fence(redraft))
                contract_src = "\n".join(text.strip() for text in redrafts if text.strip()) + "\n"

                second_review_prompt = (
                    "Review the cheap-model redraft. Return exactly OK or NOTES:\n\n"
                    "REQUEST:\n" + request_text + "\n\nSUBSYSTEMS:\n" + subsystems_core + "\n\n"
                    "CONTRACT:\n" + contract_src
                )
                if stage_notes["units"]:
                    second_review_prompt += "\n\nREPLY NOTE:\n" + "\n".join(stage_notes["units"])
                second_review = oracle.ask("vplan-units-review", ULTRA_PREFIX + second_review_prompt)
                if not re.match(r"^\s*OK(?:[.!]|$)", str(second_review).strip(), re.I):
                    edit_prompt = (
                        "Opus edit the contract below. Preserve pytest code and fix all review notes.\n"
                        "Return a complete runnable pytest file: imports, helpers and `def test_*` functions "
                        "with real assert statements. Not a description, plan or data structure of tests. "
                        "Python code only.\n\nNOTES:\n" + str(second_review).strip()
                        + "\n\nCONTRACT:\n" + contract_src
                    )
                    edited = _strip_fence(oracle.ask("vplan-units-edit", ULTRA_PREFIX + edit_prompt))
                    if _n_tests(edited) >= 3 or _n_tests(contract_src) < 3:
                        contract_src = edited
                    else:
                        forum.post("planner", "Opus edit returned no pytest functions; kept the cheap redraft. "
                                   "Review notes: " + str(second_review).strip()[:500])

            drain_result = drain(index)
            if drain_result is not None:
                index = drain_result
                continue
            _write_plan(run_dir, "units", contract_src)
            _post_summary(forum, "units", contract_src)
            state.set("units", "done")
            index += 1
            continue

        if stage == "reference":
            drain_result = drain(index)
            if drain_result is not None:
                continue
            if reference_needs_redraft:
                reference_result.clear()
                start_reference()
                reference_needs_redraft = False
            if reference_thread is not None:
                reference_thread.join()
            if reference_result:
                reference_src = _strip_fence(reference_result[-1])
            _write_plan(run_dir, "reference", reference_src)
            _post_summary(forum, "reference", reference_src or "Reference generation returned no code.")
            state.set("reference", "done")
            index += 1
            continue

    if reference_thread is not None:
        reference_thread.join()
    if reference_result:
        reference_src = _strip_fence(reference_result[-1])

    spec = request_text.strip()
    if subsystems_core:
        spec += "\n\n" + subsystems_core
    contract_src = contract_src.strip() + "\n"
    reference_src = reference_src.strip() + "\n"
    return spec.strip(), contract_src, reference_src, not_checked.strip()
