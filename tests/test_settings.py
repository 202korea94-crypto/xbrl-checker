"""설정 읽기 테스트 — 진짜 .env 는 건드리지 않고, 환경변수로 값을 바꿔 끼워서 확인한다."""

from app.settings import Settings


def test_reads_key_from_environment(monkeypatch):
    monkeypatch.setenv("DART_API_KEY", "test-key-123")
    s = Settings(_env_file=None)            # 진짜 .env 는 읽지 않음
    assert s.has_dart_key()
    assert s.dart_api_key.get_secret_value() == "test-key-123"


def test_key_is_hidden_when_printed(monkeypatch):
    """키가 print·로그로 새지 않는지: SecretStr 은 '**********' 로만 보여야 한다."""
    monkeypatch.setenv("DART_API_KEY", "test-key-123")
    s = Settings(_env_file=None)
    assert "test-key-123" not in str(s)
    assert "test-key-123" not in repr(s.dart_api_key)


def test_missing_or_blank_key(monkeypatch):
    monkeypatch.delenv("DART_API_KEY", raising=False)
    assert not Settings(_env_file=None).has_dart_key()
    monkeypatch.setenv("DART_API_KEY", "   ")
    assert not Settings(_env_file=None).has_dart_key()
