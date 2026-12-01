# Hugging Face Spaces — Docker SDK, CPU free
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

# HF Spaces memakai port 7860
ENV KASIRLENS_DB=/tmp/kasirlens.db
EXPOSE 7860
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860"]
