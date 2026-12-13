# AgentSentinel Python services (API, worker, sandbox providers). One image, different commands.
FROM python:3.13-slim AS build
# Optional build secret `extra_ca`: a PEM bundle for networks with a TLS-inspecting proxy
# (docker build --secret id=extra_ca,src=/path/ca.pem ...). Omit it on normal networks.
RUN --mount=type=secret,id=extra_ca,required=false sh -c 'if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca SSL_CERT_FILE=/run/secrets/extra_ca; fi; pip install --no-cache-dir "uv>=0.9"'
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
COPY pyproject.toml uv.lock README.md* ./
RUN --mount=type=secret,id=extra_ca,required=false sh -c 'if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca SSL_CERT_FILE=/run/secrets/extra_ca; fi; uv sync --frozen --no-dev --no-install-project --extra ai'
COPY packages ./packages
COPY services/transaction-engine ./services/transaction-engine
COPY services/simulator ./services/simulator
COPY services/workflow ./services/workflow
COPY apps/api ./apps/api
COPY alembic.ini ./
RUN --mount=type=secret,id=extra_ca,required=false sh -c 'if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca SSL_CERT_FILE=/run/secrets/extra_ca; fi; uv sync --frozen --no-dev --extra ai'

FROM python:3.13-slim
RUN useradd --system --uid 10001 --no-create-home agentsentinel
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
# Editable install: the venv points at /app, so policy templates/rego and migrations resolve from the source tree.
COPY --from=build --chown=10001:10001 /app /app
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 AS_ENV=development
USER 10001
EXPOSE 8000
CMD ["uvicorn", "agentsentinel_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
