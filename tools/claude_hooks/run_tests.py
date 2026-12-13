"""수정 후 검사 (Claude Code PostToolUse 훅) — 파이썬 파일을 고치면 pytest 를 돌린다.

왜: CLAUDE.md 의 '고친 뒤 pytest' 를 AI 가 깜빡해도 빠지지 않게.
  - 통과 → exit 0 (조용히)
  - 실패 → 마지막 출력을 stderr 로 + exit 2 → Claude Code 가 AI 에게 보여 줌 (수정 후 훅은 이미 실행된 수정을 되돌리지는 못함)
  - 문서·데이터 파일 수정은 건너뜀 (테스트와 무관, 기다리는 시간만 늘어남)
pytest 는 프로젝트의 .venv 파이썬으로 돌린다 (없으면 이 훅을 실행한 파이썬).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
SKIP_DIRS = ("data/", "output/", ".venv/", "docs/")



def read_event() -> dict | None:
    """Claude Code 가 주는 JSON 을 UTF-8 로 읽는다. Windows 기본 인코딩(cp949)으로 읽으면 한국어 경로가 깨진다."""
    try:
        return json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    except (json.JSONDecodeError, ValueError):
        return None


def say(message: str) -> None:
    """stderr 로 UTF-8 출력 (Windows 콘솔 기본 cp949 로 내보내면 받는 쪽에서 깨짐)."""
    sys.stderr.buffer.write((message + "\n").encode("utf-8"))
    sys.stderr.flush()

def project_python() -> str:
    for p in (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "bin" / "python"):
        if p.exists():
            return str(p)
    return sys.executable


def needs_tests(event: dict) -> bool:
    path = str((event.get("tool_input") or {}).get("file_path") or "").replace("\\", "/")
    if not path.endswith(".py"):
        return False
    rel = path.split(ROOT.as_posix() + "/", 1)[-1]
    return not rel.startswith(SKIP_DIRS)


def main() -> int:
    event = read_event()
    if event is None:
        return 0
    if not needs_tests(event):
        return 0
    try:
        r = subprocess.run([project_python(), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=280,
                           env={**os.environ, "PYTHONUTF8": "1"})
    except subprocess.TimeoutExpired:
        say("pytest 가 280초 안에 끝나지 않았습니다 — 직접 `python -m pytest -q` 로 확인하세요.")
        return 2
    if r.returncode == 0:
        return 0
    tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-40:])
    say(f"[훅] 파이썬 파일 수정 후 pytest 실패 — 고친 뒤 다시 확인하세요.\n{tail}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
