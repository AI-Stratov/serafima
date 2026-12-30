FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SERAFIMA_DATA_DIR=/data \
    SERAFIMA_KNOWLEDGE_DIR=/knowledge \
    SERAFIMA_GATEWAY_BIND_HOST=0.0.0.0 \
    SERAFIMA_GATEWAY_PORT=8787 \
    SERAFIMA_HOST_TRACE_PAYLOADS=0

WORKDIR /app

RUN pip install --no-cache-dir --upgrade pip poetry-core==2.2.1 && \
    pip install --no-cache-dir \
      "httpx==0.28.1" \
      "wsproto==1.2.0" \
      "websockets==15.0.1" \
      "cryptography>=44,<47" \
      "pydantic==2.12.5" \
      "pydantic-settings==2.9.1" \
      "dependency-injector==4.46.0" \
      "prometheus-fastapi-instrumentator==7.1.0" \
      "prometheus-client>=0.21,<0.22" \
      "sentry-sdk==2.27.0" \
      "fastapi==0.115.12" \
      "uvicorn==0.34.2" \
      "tomli-w>=1.0,<2" \
      "langgraph>=1.0,<2" \
      "langgraph-checkpoint-sqlite>=3.0,<4" \
      "pytest==8.3.5" \
      "pytest-asyncio==0.26.0"

COPY platform /app/platform
COPY plugins /app/plugins
COPY product /app/product

RUN pip install --no-cache-dir --no-deps --no-build-isolation \
      -e /app/platform/sdk/packages/plugin-api \
      -e /app/platform/sdk/packages/plugin-sdk \
      -e /app/plugins/model-openai-compat \
      -e /app/plugins/agent-basic \
      -e /app/plugins/agent-langgraph \
      -e /app/plugins/tools-router \
      -e /app/plugins/ui-catalog \
      -e /app/plugins/client-gateway \
      -e /app/plugins/assistant \
      -e /app/plugins/company-context \
      -e /app/plugins/suggestions \
      -e /app/plugins/procedures \
      -e /app/plugins/memory-ledger \
      -e /app/plugins/memory-engine-fts \
      -e /app/plugins/bridge-stackchan \
      -e /app/plugins/integration-gitlab \
      -e /app/plugins/integration-jira \
      -e /app/plugins/integration-confluence \
      -e /app/plugins/integration-sentry \
      -e /app/plugins/integration-mail-calendar \
      -e /app/plugins/integration-telegram \
      -e /app/plugins/examples/formatter && \
    useradd --create-home --shell /bin/bash serafima && \
    mkdir -p /data /knowledge && \
    chown -R serafima:serafima /data /knowledge /app

USER serafima
EXPOSE 8787
CMD ["python", "/app/product/serve_personal_assistant.py"]
