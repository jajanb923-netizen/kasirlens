"""Tes retry/backoff — degradasi anggun saat Groq 429."""

from app.retry import backoff_delay, retryable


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
