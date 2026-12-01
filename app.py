"""Entry point Hugging Face Spaces (Docker SDK).

Space menjalankan: uvicorn app.main:app. File ini hanya re-export agar
`python app.py` juga bisa jalan lokal.
"""

from app.main import app  # noqa: F401

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=7860)
