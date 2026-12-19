"""Failed commands show a short reason and hide secrets."""

from ebilbot.domain.failures import command_failure_text, public_failure_reason


def test_public_reason_keeps_the_concrete_text() -> None:
    reason = public_failure_reason(RuntimeError("clock broke"))
    assert reason == "RuntimeError: clock broke"
    assert command_failure_text(RuntimeError("clock broke")).endswith("clock broke")


def test_public_reason_strips_urls_and_secrets() -> None:
    reason = public_failure_reason(
        RuntimeError("GET https://api.example/v1?appid=secret-key failed token=abcd cookie=xyz")
    )
    assert "https://" not in reason
    assert "secret-key" not in reason
    assert "abcd" not in reason
    assert "xyz" not in reason
    assert "[ссылка]" in reason
    assert "token=[скрыто]" in reason
    assert "cookie=[скрыто]" in reason


def test_public_reason_falls_back_to_the_type() -> None:
    assert public_failure_reason(TimeoutError()) == "TimeoutError"
