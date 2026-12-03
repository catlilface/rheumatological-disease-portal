FROM ghcr.io/astral-sh/uv:python3.15-trixie-slim

WORKDIR /app

COPY packages/service-runtime/pyproject.toml packages/service-runtime/uv.lock ./

ARG SERVICE
# LangSmith currently builds zstandard from source on Python 3.15.
RUN if [ "$SERVICE" = ai ]; then \
      apt-get update && apt-get install -y --no-install-recommends build-essential && \
      uv sync --locked --no-install-project --group ai && \
      apt-get purge -y --auto-remove build-essential && rm -rf /var/lib/apt/lists/*; \
    else uv sync --locked --no-install-project; fi

ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1

COPY contracts contracts

RUN python -m grpc_tools.protoc -I. --python_out=. --grpc_python_out=. contracts/*/v1/*.proto

COPY packages/service-runtime/runtime.py packages/service-runtime/database.py ./
COPY packages/service-runtime/private_health.py ./

COPY services/${SERVICE}/ ./service/

RUN if [ "$SERVICE" = content ]; then install -d -o 10001 -g 10001 -m 0750 /var/lib/portal-site; fi
USER 10001

CMD ["python", "-m", "service.main"]
