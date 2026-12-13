# Claude Code 훅 (CLAUDE.md 의 규칙을 '장치'로)

| 훅 | 언제 | 하는 일 |
|---|---|---|
| `guard.py` | 작업 전 (PreToolUse) | `.env` 읽기·수정·셸 출력, DQC 파일 수정을 막음 (exit 2 → 작업 취소, 이유를 AI 에게 전달) |
| `run_tests.py` | 수정 후 (PostToolUse) | 파이썬 파일을 고치면 pytest. 실패하면 결과를 AI 에게 보여 줌 (exit 2) |

## 켜기 (한 번, PowerShell, 프로젝트 폴더에서)
```powershell
New-Item -ItemType Directory -Force .claude | Out-Null
Copy-Item tools\claude_hooks\settings.json .claude\settings.json
```
- 훅은 명령을 실행하는 장치라 사람이 직접 켠다. 끄려면 `.claude\settings.json` 을 지운다
- Claude Code 는 가상환경(.venv)을 켠 터미널에서 시작할 것 (훅이 `python` 으로 실행됨). Windows 에서는 Git Bash 로 실행된다
- 동작 확인: `python -m pytest -q tests/test_hooks.py`
- 한계: 셸 명령 검사는 '.env' 라는 글자를 보는 수준이다 (완전한 차단 장치가 아님)
