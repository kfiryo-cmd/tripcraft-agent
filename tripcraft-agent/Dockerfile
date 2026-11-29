# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false

WORKDIR /app

# Create non-root user for container security
RUN groupadd --system appuser && useradd --system --gid appuser --create-home appuser

COPY pyproject.toml README.md ./
COPY tripcraft_agent ./tripcraft_agent

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

RUN mkdir -p /app/data && chown -R appuser:appuser /app

USER appuser

EXPOSE 8080

# Launch the ADK FastAPI web server with OpenTelemetry cloud tracing enabled
CMD ["sh", "-c", "adk api_server --host 0.0.0.0 --port ${PORT} --session_service_uri=${SESSION_DB_URL:-sqlite+aiosqlite:////app/data/tripcraft_sessions.db} ."]
