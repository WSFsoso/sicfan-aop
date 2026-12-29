FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml ./
COPY hub ./hub
COPY web ./web
COPY alembic.ini ./
COPY alembic ./alembic
RUN pip install --no-cache-dir . && \
    mkdir -p /data && \
    chown -R 10001:10001 /data

USER 10001:10001
EXPOSE 8000
VOLUME ["/data"]
CMD ["sh", "-c", "alembic upgrade head && uvicorn hub.main:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers"]
