"""
app/settings.py — 프로그램 설정을 한 곳에서 읽는다

왜 이 파일이 필요한가?
  - DART API 키 같은 비밀값은 코드에 쓰면 GitHub에 올라가 버린다.
    → 비밀값은 .env 파일(저장소에 안 올라감)에만 두고, 코드는 여기서만 읽는다.
  - 설정을 여기저기서 os.environ[...]으로 꺼내 쓰면, 이름 오타나 빠진 값을 실행 중간에야 알게 된다.
    → pydantic-settings 가 "설정의 모양"을 정해 두고 시작할 때 한 번에 검사한다.

실행해서 확인:
  python -m app.settings     # 키가 설정됐는지만 보여 줌 (키 값은 절대 출력하지 않음)
"""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent      # 프로젝트 맨 위 폴더 (xbrl-checker/)


class Settings(BaseSettings):
    """설정의 모양. 값은 .env 파일 또는 환경변수에서 온다 (이름은 대소문자 구분 없음)."""

    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # SecretStr: print 하거나 로그에 찍혀도 '**********' 로만 보인다 → 실수로 키가 화면·로그에 새는 것 방지
    dart_api_key: SecretStr | None = None

    # 7-3 태깅 추천기의 AI 선택 단계 (OpenAI). 모델은 날짜 붙은 이름으로 고정 → 같은 실험을 다시 돌려도 같은 모델
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-5.4-mini-2026-03-17"

    # 받아 온 원본(DART zip)을 두는 곳. data/ 는 .gitignore 로 저장소에 안 올라감
    raw_dir: Path = ROOT / "data" / "raw"

    def has_dart_key(self) -> bool:
        return self.dart_api_key is not None and self.dart_api_key.get_secret_value().strip() != ""

    def has_openai_key(self) -> bool:
        return self.openai_api_key is not None and self.openai_api_key.get_secret_value().strip() != ""


def get_settings() -> Settings:
    """설정 읽기. 함수로 감싸 두면 테스트에서 다른 값으로 바꿔 끼우기 쉽다."""
    return Settings()


if __name__ == "__main__":
    s = get_settings()
    print(f"프로젝트 폴더: {ROOT}")
    print(f"원본 저장 폴더: {s.raw_dir}")
    print(f"DART 키: {'설정됨' if s.has_dart_key() else '없음 — .env 파일에 DART_API_KEY=... 를 넣으세요'}")
    print(f"OpenAI 키: {'설정됨' if s.has_openai_key() else '없음 — .env 파일에 OPENAI_API_KEY=... 를 넣으세요'} · 모델 {s.openai_model}")
