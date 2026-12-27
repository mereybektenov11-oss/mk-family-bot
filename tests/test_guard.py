"""The kit's safety hook, with the gaps found in review closed."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from app.config import ROOT

GUARD = ROOT / ".claude" / "hooks" / "guard.py"


def run(raw: bytes) -> int:
    return subprocess.run([sys.executable, "-I", str(GUARD)], input=raw, capture_output=True, check=False).returncode


def verdict(command: str, tool: str = "Bash") -> int:
    return run(json.dumps({"tool_name": tool, "tool_input": {"command": command}}, ensure_ascii=False).encode())


@pytest.mark.parametrize(
    "command",
    [
        "git push --force origin main",
        "git reset --hard HEAD~1",
        "git commit --no-verify -m x",
        "git commit -nm x",
        "git -c core.hooksPath=/dev/null commit -m x",
        "git add .env",
        'git commit -m "some text" -n',
        "git commit -m x -n; git status",
        "git commit -m x -n&& git status",
        'git commit -m "two words" && git push --force origin "main"',
        'bash -c "git reset --hard HEAD"',
        'powershell -Command "git push --force origin main"',
        'git commit -m "$(git reset --hard HEAD)"',
        "git config core.hookspath /tmp/x",
        "git config core.hooksPath .githooks/../x",
        "ri -r -fo .",
        "rm -Recurse $env:USERPROFILE",
        'Remove-Item -Recurse "C:/"',
        "Remove-Item -Recurse -Force .",
        "echo AQ." + "a" * 40 + " > .env.example",
    ],
)
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_blocks(command: str, tool: str) -> None:
    assert verdict(command, tool) == 2


@pytest.mark.parametrize(
    "command",
    [
        "git status",
        'git commit -m "fix: исправить -n в тексте"',
        "git commit -qm x",
        "git config core.hooksPath .githooks",
        "git push -u origin main",
        "Remove-Item -Recurse build",
    ],
)
def test_allows(command: str) -> None:
    assert verdict(command) == 0


def test_unreadable_input_is_blocked() -> None:
    assert run(b"\xff\xfe not json") == 2
