FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv
FROM python:3.15.2-slim-trixie@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS python

FROM python AS build
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
COPY packages/service-runtime/pyproject.toml packages/service-runtime/uv.lock ./
RUN uv sync --locked --no-default-groups --group dev --no-install-project --no-build
COPY contracts/common/v1/metadata.proto contracts/common/v1/screening.proto contracts/common/v1/
COPY contracts/grpc/v1/files.proto contracts/grpc/v1/iam.proto contracts/grpc/v1/
RUN mkdir generated && .venv/bin/python -m grpc_tools.protoc -I. \
    --python_out=generated --grpc_python_out=generated \
    contracts/common/v1/metadata.proto contracts/common/v1/screening.proto \
    contracts/grpc/v1/files.proto contracts/grpc/v1/iam.proto \
    && uv sync --locked --no-default-groups --no-install-project --no-build

FROM python
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH"
COPY --from=build /app/.venv .venv
COPY --from=build /app/generated/contracts contracts
COPY services/documents/tests/smoke.py /app/smoke.py
USER 10001:10001
CMD ["python", "/app/smoke.py"]
