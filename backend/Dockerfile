# Build context: repository root (compose.yaml sets it). Pinned base image.
FROM python:3.13.1-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Optional: extra CA bundle (PEM text) for build-time TLS-intercepting proxies. Empty by default.
ARG EXTRA_CA_CERT=""
RUN if [ -n "$EXTRA_CA_CERT" ]; then printf '%s\n' "$EXTRA_CA_CERT" > /usr/local/share/ca-certificates/extra.crt && update-ca-certificates; fi
ENV PIP_CERT=/etc/ssl/certs/ca-certificates.crt
RUN useradd --create-home --uid 10001 app
WORKDIR /srv/learntrack
COPY backend/requirements.lock backend/requirements.lock
RUN pip install --no-cache-dir -r backend/requirements.lock
COPY backend backend
COPY datasets datasets
COPY research research
COPY prompts prompts
COPY docs/ANALYSIS_PLAN.md docs/ANALYSIS_PLAN.md
WORKDIR /srv/learntrack/backend
USER app
EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
