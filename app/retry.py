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


def call_with_retry(fn, *, max_attempts: int = 3,
                    base: float = DEFAULT_BASE_SECONDS,
                    cap: float = DEFAULT_MAX_SECONDS,
                    sleep=None) -> tuple:
    """Panggil fn() dengan retry backoff eksponensial saat gagal retryable.

    fn boleh melempar exception dengan atribut `status_code` (mis. GroqError);
    hanya status retryable (429/5xx, lihat retryable()) yang di-retry.
    `sleep` default tidur sungguhan selama delay yang sudah dihitung
    (time.sleep); tes bisa menyuntikkan sleep palsu.

    Kembalikan (hasil, jumlah_percobaan, [delay_dipakai]).
    Bila semua percobaan gagal, lempar exception terakhir.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts minimal 1")
    do_sleep = sleep if sleep is not None else time.sleep
    delays: list[float] = []
    last_error: Exception | None = None
    for attempt in range(max_attempts):
        try:
            return fn(), attempt + 1, delays
        except Exception as exc:  # noqa: BLE001 — dinilai retryable-nya dulu
            last_error = exc
            status = getattr(exc, "status_code", None)
            is_last = attempt == max_attempts - 1
            if not retryable(status) or is_last:
                raise
            delay = backoff_delay(attempt, base=base, cap=cap)
            delays.append(delay)
            do_sleep(delay)
    raise last_error  # tidak terjangkau secara normal

