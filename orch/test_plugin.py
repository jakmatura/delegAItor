"""Runs the OpenCode plugin's pure-logic tests with Node's built-in test runner.

The TS/TSX parts are type-checked separately (against @opencode/plugin) and are
exercised in a live OpenCode server; this keeps the core parsing and command
building in the same `pytest orch` command as everything else.
"""
import os
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(os.path.dirname(HERE), ".opencode", "plugins", "delegaitor")
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_plugin_core():
    r = subprocess.run(
        [NODE, "--test", os.path.join(PLUGIN, "test", "core.test.mjs")],
        capture_output=True, text=True, timeout=120,
    )
    assert r.returncode == 0, r.stdout + r.stderr
