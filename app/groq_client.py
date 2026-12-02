"""Klien Groq (free tier) — chat completions via REST API.

Sumber kunci (berurutan):
  1. env var GROQ_API_KEY — cara standar di deployment (HF Spaces).
  2. surrogate dinamis connector custom.groq — cara kerja di VM ini
     (kunci asli tidak pernah terlihat/ditulis; authd menukarnya saat egress).
  3. Bila keduanya tidak ada -> GroqClient tidak tersedia (resolve_client
     mengembalikan None) dan pipeline memakai parser fallback berbasis aturan.

Tidak ada dependensi baru: urllib stdlib saja (pola yang sama dengan helper
connector ~/workspace/custom-connectors/custom.groq/bin/groq.py).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

API_BASE = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "openai/gpt-oss-20b"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


class GroqError(Exception):
    """Kegagalan panggilan Groq; bawa status HTTP agar retry bisa menilai."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise GroqError("redirect ditolak, periksa endpoint")


def _load_surrogate():
    """Ambil surrogate hsurr: dari authd (connector custom.groq).

    Mengembalikan None bila mekanisme surrogate tidak tersedia di lingkungan
    ini (mis. deployment HF Spaces) — bukan error.
    """
    try:
        import sys

        sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
        from dynamic_credentials import add_surrogate_to_request  # noqa: F401
        from dynamic_credentials import dynamic_credential_entry

        entry = dynamic_credential_entry("custom.groq")
        return str(entry["surrogate"]).strip()
    except Exception:
        return None


class GroqClient:
    """Satu panggilan chat completion; pemakaian token dilaporkan balik."""

    def __init__(self, api_key: str | None = None, model: str = DEFAULT_MODEL):
        self.api_key = api_key
        self.model = model
        self._surrogate: str | None = None

    @classmethod
    def from_env_or_surrogate(cls, model: str = DEFAULT_MODEL) -> "GroqClient | None":
        """Bangun klien dari GROQ_API_KEY, atau surrogate bila env kosong.

        Mengembalikan None bila tidak ada kredensial sama sekali.
        """
        key = os.environ.get("GROQ_API_KEY", "").strip()
        if key:
            return cls(api_key=key, model=model)
        surrogate = _load_surrogate()
        if surrogate:
            client = cls(api_key=None, model=model)
            client._surrogate = surrogate
            return client
        return None

    def chat(self, messages, *, model: str | None = None,
             max_tokens: int = 1024, temperature: float = 0.0,
             json_mode: bool = False) -> dict:
        """Kirim chat completion. Kembalikan {"text": str, "usage": {...}}.

        gpt-oss adalah reasoning model: max_tokens kecil bisa menghasilkan
        balasan kosong (budget habis untuk reasoning) — jangan pakai <512.
        """
        body: dict = {
            "model": model or self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            f"{API_BASE}/chat/completions",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        request.add_header("User-Agent", USER_AGENT)
        request.add_header("Accept", "application/json")
        if self.api_key:
            request.add_header("Authorization", f"Bearer {self.api_key}")
        elif self._surrogate:
            request.add_header("Authorization", f"Bearer {self._surrogate}")
        else:
            raise GroqError("tidak ada kredensial Groq (env GROQ_API_KEY kosong)")

        opener = urllib.request.build_opener(_NoRedirect())
        try:
            with opener.open(request, data=data, timeout=60) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                detail = ""
            raise GroqError(
                f"Groq HTTP {exc.code}: {detail}", status_code=exc.code
            ) from exc
        except urllib.error.URLError as exc:
            raise GroqError(f"Groq tidak terjangkau: {exc}") from exc

        choices = payload.get("choices", [])
        text = choices[0]["message"]["content"] if choices else ""
        return {"text": text or "", "usage": payload.get("usage", {})}


def resolve_client(model: str = DEFAULT_MODEL) -> GroqClient | None:
    """Klien Groq bila kredensial tersedia, else None (pakai fallback).

    Env KASIRLENS_DISABLE_LLM=1 mematikan LLM secara eksplisit (dipakai tes
    agar tidak ada panggilan jaringan — fallback aturan selalu deterministik).
    """
    if os.environ.get("KASIRLENS_DISABLE_LLM") == "1":
        return None
    return GroqClient.from_env_or_surrogate(model)
