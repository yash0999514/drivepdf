FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-compose.txt
COPY backend ./backend
COPY frontend ./frontend
RUN useradd -u 10001 -m drivepdf && mkdir -p /data && chown drivepdf:drivepdf /data
USER drivepdf
ENV DRIVEPDF_DATA=/data PYTHONUNBUFFERED=1
CMD ["sh", "-c", "exec python -m uvicorn backend.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --workers 1 --no-access-log"]
