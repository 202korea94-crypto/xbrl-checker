# xbrl-checker — XBRL 공시 적정성 검토 도우미

DART에 공시된 XBRL 재무제표를 읽어, 숫자가 서로 맞는지(합계·재무제표 간 대사·전기 연속성·부호)를
**재수행 가능한 규칙**으로 검사하고, 근거 숫자와 함께 발견사항을 돌려주는 검증 서비스입니다.

- **누가 쓰나**: 고객사 XBRL 공시의 적정성을 검토하는 담당자 (회계법인 XBRL 자문 조직, 회사 공시 담당자)
- **어떻게**: XBRL 원본 → [Arelle](https://github.com/Arelle/Arelle)로 읽기 → 규칙 엔진(Python) → FastAPI로 제공
- **AI 역할**: 1단계 검증에는 쓰지 않음. 2단계 주석 태깅 추천에만 쓰고, 그 결과도 Python이 다시 검증

> 진행 상황: [docs/ROADMAP.md](docs/ROADMAP.md) · 구조와 설계 결정: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

## 시작하기 (Windows)
```
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
copy .env.example .env          # .env 를 열어 DART_API_KEY= 뒤에 인증키 입력
python -m app.settings          # "DART 키: 설정됨" 확인
python -m pytest -q
```

## 보안
- 인증키는 `.env`에만 둡니다 (`.gitignore`로 저장소에서 제외). 코드는 `app/settings.py`에서만 읽고, 키 값은 출력하지 않습니다.
- 공시 원본(`data/`)과 결과(`output/`)도 저장소에 올리지 않습니다.
