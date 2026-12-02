"""Tes retry/backoff — degradasi anggun saat Groq 429."""

from app.groq_client import GroqError
from app.retry import backoff_delay, call_with_retry, retryable


def test_backoff_eksponensial():
    assert backoff_delay(0) == 2.0
    assert backoff_delay(1) == 4.0
    assert backoff_delay(2) == 8.0


def test_backoff_dibatasi_cap():
    assert backoff_delay(10) == 60.0
    assert backoff_delay(5, base=2.0, cap=10.0) == 10.0


def test_backoff_attempt_negatif():
    import pytest

    with pytest.raises(ValueError):
        backoff_delay(-1)


def test_retryable_429_dan_5xx():
    assert retryable(429) is True
    assert retryable(500) is True
    assert retryable(503) is True


def test_tidak_retry_4xx_lain():
    assert retryable(400) is False
    assert retryable(401) is False
    assert retryable(404) is False
    assert retryable(200) is False
    assert retryable(None) is False


def _fake_sleep_factory():
    seen: list[float] = []

    def fake_sleep(delay: float):
        seen.append(delay)

    return fake_sleep, seen


def test_call_with_retry_sukses_tanpa_retry():
    calls = {"n": 0}

    def ok():
        calls["n"] += 1
        return "berhasil"

    result, attempts, delays = call_with_retry(ok, sleep=lambda d: None)
    assert result == "berhasil"
    assert attempts == 1
    assert delays == []
    assert calls["n"] == 1


def test_call_with_retry_429_dua_kali_lalu_sukses():
    fake_sleep, seen = _fake_sleep_factory()
    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] < 3:
            raise GroqError("rate limit", status_code=429)
        return "ok"

    result, attempts, delays = call_with_retry(flaky, sleep=fake_sleep)
    assert result == "ok"
    assert attempts == 3
    assert delays == [2.0, 4.0]  # backoff eksponensial 2s, 4s
    assert seen == [2.0, 4.0]


def test_call_with_retry_429_persisten_melempar_setelah_maks():
    fake_sleep, seen = _fake_sleep_factory()
    state = {"n": 0}

    def always_429():
        state["n"] += 1
        raise GroqError("rate limit", status_code=429)

    import pytest

    with pytest.raises(GroqError):
        call_with_retry(always_429, max_attempts=3, sleep=fake_sleep)
    assert state["n"] == 3
    assert seen == [2.0, 4.0]  # tidur hanya antar percobaan


def test_call_with_retry_401_tidak_di_retry():
    fake_sleep, seen = _fake_sleep_factory()
    state = {"n": 0}

    def unauthorized():
        state["n"] += 1
        raise GroqError("unauthorized", status_code=401)

    import pytest

    with pytest.raises(GroqError):
        call_with_retry(unauthorized, sleep=fake_sleep)
    assert state["n"] == 1
    assert seen == []


def test_call_with_retry_max_attempts_minimal_1():
    import pytest

    with pytest.raises(ValueError):
        call_with_retry(lambda: None, max_attempts=0)
