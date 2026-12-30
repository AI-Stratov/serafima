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
      "pydantic==2.12.5" \
      "pydantic-settings==2.9.1" \
      "fastapi==0.115.12" \
      "uvicorn==0.34.2" \
      "openai>=1.60,<3" \
      "mcp>=1.9,<2" \
      "langgraph>=1.0,<2" \
      "langgraph-checkpoint-sqlite>=3.0,<4"

COPY platform /app/platform
COPY plugins /app/plugins
COPY product/composition /app/product/composition
COPY product/data /app/product/data
COPY product/ops /app/product/ops
COPY product/serve_personal_assistant.py /app/product/serve_personal_assistant.py
COPY product/settings.py /app/product/settings.py
COPY product/VERSION /app/product/VERSION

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
      -e /app/plugins/memory-ledger \
      -e /app/plugins/memory-engine-fts \
      -e /app/plugins/bridge-stackchan \
      -e /app/plugins/integration-gitlab \
      -e /app/plugins/integration-jira \
      -e /app/plugins/integration-confluence \
      -e /app/plugins/integration-sentry \
      -e /app/plugins/integration-mail-calendar \
      -e /app/plugins/integration-telegram && \
    useradd --create-home --shell /bin/bash serafima && \
    mkdir -p /data /knowledge && \
    chown -R serafima:serafima /data /knowledge /app

USER serafima
EXPOSE 8787
CMD ["python", "/app/product/serve_personal_assistant.py"]
