# Vera Financial live demo service for Cloud Run.
# Build context: the google-vera folder (deploy/deploy.sh runs it from there).
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY server/requirements.txt .
RUN pip install -r requirements.txt
COPY vera_agent/*.py ./vera_agent/
COPY server/*.py ./
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
