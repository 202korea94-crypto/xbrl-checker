"""Claude Code 훅 (tools/claude_hooks) — 실제로 stdin JSON 을 넣어 실행해 본다."""

import json
import os
import subprocess
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1] / "tools" / "claude_hooks"


def run(script: str, event: dict, env: dict | None = None) -> subprocess.CompletedProcess:
    # 훅은 UTF-8 로 읽고 쓴다 (Windows 기본 cp949 와 무관하게). 한국어 경로도 넣어 본다
    return subprocess.run([sys.executable, str(HOOKS / script)], input=json.dumps(event, ensure_ascii=False).encode("utf-8"),
                          capture_output=True, env=env)


def err(r) -> str:
    return r.stderr.decode("utf-8")


def test_guard_blocks_env_and_dqc_but_not_normal_work():
    blocked = [
        {"tool_name": "Read", "tool_input": {"file_path": "C:\\dev\\x\\.env"}},
        {"tool_name": "Edit", "tool_input": {"file_path": "/p/.env"}},
        {"tool_name": "Read", "tool_input": {"file_path": "C:\\사용자\\문서\\xbrl\\.env"}},
        {"tool_name": "Bash", "tool_input": {"command": "cat .env"}},
        {"tool_name": "Bash", "tool_input": {"command": "type .env | findstr KEY"}},
        {"tool_name": "Write", "tool_input": {"file_path": "/p/app/rules/resources/dqc_0080_ifrs_2021_concepts.csv"}},
        {"tool_name": "Edit", "tool_input": {"file_path": "C:\\p\\app\\rules\\resources\\DQC_LICENSE.md"}},
    ]
    for ev in blocked:
        r = run("guard.py", ev)
        assert r.returncode == 2 and err(r).strip(), ev
    allowed = [
        {"tool_name": "Read", "tool_input": {"file_path": "/p/.env.example"}},
        {"tool_name": "Read", "tool_input": {"file_path": "/p/app/rules/resources/dqc_0080_ifrs_2021_concepts.csv"}},
        {"tool_name": "Edit", "tool_input": {"file_path": "/p/app/settings.py"}},
        {"tool_name": "Bash", "tool_input": {"command": "python -m pytest -q"}},
        {"tool_name": "Bash", "tool_input": {"command": "cp .env.example .env.example.bak"}},
    ]
    for ev in allowed:
        assert run("guard.py", ev).returncode == 0, ev


def test_guard_ignores_broken_input():
    r = subprocess.run([sys.executable, str(HOOKS / "guard.py")], input=b"not json", capture_output=True)
    assert r.returncode == 0


def test_run_tests_skips_non_python_and_reports_failure(tmp_path):
    ev = lambda p: {"tool_name": "Edit", "tool_input": {"file_path": str(tmp_path / p)}}
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)}      # 환경을 비우면 Windows 에서 파이썬이 못 뜸 (SYSTEMROOT 등)
    assert run("run_tests.py", ev("README.md"), env).returncode == 0          # 문서 → 건너뜀
    assert run("run_tests.py", ev("output/x.py"), env).returncode == 0        # 결과 폴더 → 건너뜀
    (tmp_path / "test_fail.py").write_text("def test_x():\n    assert 1 == 2\n", encoding="utf-8")
    r = run("run_tests.py", ev("app.py"), env)
    assert r.returncode == 2 and "pytest 실패" in err(r) and "1 failed" in err(r)
    (tmp_path / "test_fail.py").unlink()                                     # 같은 이름을 덮어쓰면 바이트코드 캐시가 남아 옛 내용이 돈다
    (tmp_path / "test_ok.py").write_text("def test_x():\n    assert 1 == 1\n", encoding="utf-8")
    assert run("run_tests.py", ev("app.py"), env).returncode == 0
