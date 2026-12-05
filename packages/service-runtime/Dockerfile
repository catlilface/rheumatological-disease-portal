FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv
FROM python:3.15.2-slim-trixie@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS python

FROM python AS build
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
COPY packages/service-runtime/pyproject.toml packages/service-runtime/uv.lock ./
RUN uv sync --locked --only-group dev --no-build
COPY contracts contracts
RUN mkdir generated && .venv/bin/python -m grpc_tools.protoc -I. \
    --python_out=generated --grpc_python_out=generated contracts/*/v1/*.proto

ARG SERVICE
RUN case "$SERVICE" in \
      ai) set -- --group ai ;; \
      content|screening) set -- --group kafka ;; \
      *) set -- ;; \
    esac && uv sync --locked --no-install-project --no-default-groups --no-build "$@"

FROM python
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
COPY --from=build /app/.venv .venv
COPY --from=build /app/generated/contracts contracts
COPY packages/service-runtime/runtime.py packages/service-runtime/database.py packages/service-runtime/private_health.py ./
ARG SERVICE
# CI also executes service.tests modules in these images.
COPY services/${SERVICE}/ ./service/
RUN if [ "$SERVICE" = content ]; then install -d -o 10001 -g 10001 -m 0750 /var/lib/portal-site; fi
USER 10001
CMD ["python", "-m", "service.main"]
