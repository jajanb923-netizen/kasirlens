"""Retry dengan backoff eksponensial — dipakai saat Groq 429/rate-limit.

Job yang gagal karena rate limit masuk antrean retry, BUKAN gagal total.
"""

import time

DEFAULT_BASE_SECONDS = 2.0
DEFAULT_MAX_SECONDS = 60.0


def backoff_delay(attempt: int, base: float = DEFAULT_BASE_SECONDS,
                  cap: float = DEFAULT_MAX_SECONDS) -> float:
    """Delay (detik) untuk percobaan ke-`attempt` (0-based): base * 2**attempt, dibatasi cap."""
    if attempt < 0:
        raise ValueError("attempt tidak boleh negatif")
    return min(cap, base * (2 ** attempt))


def retryable(status_code: int | None, error: Exception | None = None) -> bool:
    """Apakah kegagalan ini layak di-retry? 429 dan 5xx ya; 4xx lain tidak."""
    if status_code == 429:
        return True
    if status_code is not None and 500 <= status_code < 600:
        return True
    return False


def sleep_backoff(attempt: int, base: float = DEFAULT_BASE_SECONDS,
                  cap: float = DEFAULT_MAX_SECONDS) -> float:
    """Tidur sesuai backoff; kembalikan delay yang dipakai (untuk logging)."""
    delay = backoff_delay(attempt, base, cap)
    time.sleep(delay)
    return delay
