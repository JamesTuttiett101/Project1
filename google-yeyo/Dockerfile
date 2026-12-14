# YeYo live demo service for Cloud Run.
# Build context: the google-yeyo folder (deploy/deploy.sh runs it from there).
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY server/requirements.txt .
RUN pip install -r requirements.txt
COPY agent/yeyo_agent/__init__.py agent/yeyo_agent/agent.py agent/yeyo_agent/tools.py agent/yeyo_agent/guardrails.py ./yeyo_agent/
COPY server/main.py server/media.py ./
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
