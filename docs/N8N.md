# n8n 으로 매일 자동 검사하기 (6-1)

매일 아침 DART 에 새로 올라온 사업보고서를 찾아 검사하고, **불일치가 있을 때만** 요약 메일을 보냅니다.
메일의 "결과 화면에서 자세히 보기"를 누르면 Streamlit 화면에서 그 결과가 바로 열립니다.

```
매일 9시 → ① 새 사업보고서 목록 → (사업연도 있는 것만) → 한 건씩
        → ② 검사 요청 → ③ 끝날 때까지 기다리기 → ④ 메일 요약 받기 → 불일치 있나? → ⑤ 메일
```

## 역할 나누기 — 왜 이렇게?
| 누가 | 하는 일 |
|---|---|
| n8n | **언제**(매일 9시), **누구에게**(메일 주소) |
| 창구(FastAPI) | DART 조회(키는 서버 `.env` 에만), 검사, 메일 제목·본문 만들기 |

n8n 에 판단 로직을 넣지 않으므로 화면과 메일의 기준(꼭 확인 → 확인 권장 → 참고)이 항상 같고, 테스트(`tests/test_n8n.py`)로 검증됩니다.

## 새로 생긴 창구
| 주소 | 하는 일 |
|---|---|
| `GET /dart/annual-reports?days=1` | 최근 N일 사이 접수된 상장사 사업보고서 (정정 포함). `fiscal_year`, `corrected` 포함 |
| `GET /jobs/{id}?wait=900` | 끝날 때까지 최대 900초 기다렸다 응답 (반복 조회 불필요) |
| `GET /reports/{id}/digest` | `subject`, `text`, `html`, `ui_url`, `has_findings` |

## 실행 순서 (집 PC, n8n 은 Docker)
1. 창구 켜기 — Docker 안의 n8n 이 PC 의 창구에 닿아야 하므로 `--host 0.0.0.0`:
   ```powershell
   uvicorn app.api.main:app --host 0.0.0.0 --port 8000
   ```
   Windows 방화벽 창이 뜨면 **개인 네트워크만** 허용하세요.
2. 화면 켜기(메일 링크용): `streamlit run ui/app.py`
3. n8n(http://localhost:5678) → 새 워크플로 → 오른쪽 위 `…` → **Import from File** → `docs/n8n/xbrl_watch_workflow.json`
4. **⑤ 메일 보내기** 노드: SMTP 자격 증명 연결, 보내는/받는 주소 바꾸기. (Gmail 을 쓰면 이 노드를 Gmail 노드 "Send a message"로 바꾸고 Subject=`{{ $json.subject }}`, Message=`{{ $json.html }}`)
5. **① 노드만 Test step** 으로 먼저 눌러 목록이 오는지 확인 → 전체 **Test workflow** → 잘 되면 **Active** 켜기.

## 확인할 것 (가져온 뒤)
- 노드 버전(typeVersion)은 n8n 버전에 따라 다를 수 있습니다. 노드에 빨간 표시가 있으면 열어서 같은 값으로 다시 저장하세요.
- 창구 주소는 `http://host.docker.internal:8000` 입니다 (Docker Desktop 기준). 연결 실패 시 1번의 `--host 0.0.0.0` 를 확인하세요.
- 주말·공휴일에는 새 공시가 없어 ①이 빈 목록을 돌려주고 그대로 끝납니다. 3월 말(사업보고서 마감)엔 하루 수백 건이므로 처음엔 `days=1` 로 두세요 — 한 건에 수십 초 ~ 1분.
- 메일의 화면 링크 주소는 환경변수 `XBRL_UI_URL` (기본 `http://localhost:8501`).

## 일부러 하지 않은 것
- n8n 에 DART 키를 넣지 않음 (키는 한 곳에만).
- 같은 공시를 이미 검사했는지 n8n 이 기억하지 않음 — 매일 `days=1` 이면 겹치지 않음. 필요하면 다음 단계에서 `GET /reports?rcept_no=` 로 거르기.
