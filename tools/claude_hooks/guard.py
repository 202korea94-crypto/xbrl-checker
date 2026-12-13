"""작업 전 검사 (Claude Code PreToolUse 훅 — 켜는 법: tools/claude_hooks/README.md) — CLAUDE.md 4. 보안 규칙을 '부탁'이 아니라 '장치'로.

막는 것 (exit 2 → 그 작업이 실행되지 않고, 이유가 AI 에게 전달됨)
  1) .env 읽기·수정, 셸 명령으로 .env 내용 보기 (.env.example 은 허용) — API 키 보호
  2) app/rules/resources/ 의 DQC 파일 수정 — 라이선스 (읽기는 허용)
입력: Claude Code 가 stdin 으로 주는 JSON {"tool_name": ..., "tool_input": {...}}
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import PurePath

ENV_IN_COMMAND = re.compile(r"(?<![\w.-])\.env(?![\w.-])")      # '.env' 단어 (.env.example·my.env 는 아님)
WRITE_TOOLS = {"Edit", "Write", "MultiEdit"}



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

def is_env(path: str) -> bool:
    name = PurePath(path.replace("\\", "/")).name
    return name == ".env" or (name.startswith(".env.") and name != ".env.example")


def is_dqc(path: str) -> bool:
    p = path.replace("\\", "/").lower()
    name = PurePath(p).name
    return "app/rules/resources/" in p and (name.startswith("dqc") or name == "dqc_license.md")


def check(event: dict) -> str:
    """막을 이유. 빈 문자열이면 통과."""
    tool, inp = event.get("tool_name", ""), event.get("tool_input") or {}
    if tool == "Bash":
        if ENV_IN_COMMAND.search(inp.get("command", "")):
            return "셸 명령에서 .env 를 다룰 수 없습니다 (API 키 보호). 설정이 있는지는 `python -m app.settings` 로 확인하세요."
        return ""
    for path in (inp.get("file_path"), inp.get("path"), inp.get("notebook_path")):
        if not path:
            continue
        if is_env(path):
            return ".env 는 읽거나 고칠 수 없습니다 (API 키 보호). 키는 사용자가 직접 넣습니다."
        if tool in WRITE_TOOLS and is_dqc(path):
            return "DQC 파일은 라이선스 때문에 고칠 수 없습니다 (app/rules/resources/DQC_LICENSE.md)."
    return ""


def main() -> int:
    event = read_event()
    if event is None:                       # 형식이 이상하면 막지 않는다 (훅 고장이 작업 전체를 멈추지 않게)
        return 0
    reason = check(event)
    if reason:
        say(reason)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
