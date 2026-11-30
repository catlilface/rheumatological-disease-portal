FROM python:3.12-slim

WORKDIR /app
RUN python -m pip install --no-cache-dir --timeout 20 --retries 2 \
    grpcio-tools==1.85.4 pg8000==1.31.6

COPY contracts/common/v1/metadata.proto contracts/common/v1/screening.proto contracts/common/v1/
COPY contracts/grpc/v1/files.proto contracts/grpc/v1/iam.proto contracts/grpc/v1/
RUN python -m grpc_tools.protoc -I. --python_out=. --grpc_python_out=. \
    contracts/common/v1/metadata.proto contracts/common/v1/screening.proto \
    contracts/grpc/v1/files.proto contracts/grpc/v1/iam.proto

COPY services/documents/tests/smoke.py /app/smoke.py
USER 10001:10001
CMD ["python", "/app/smoke.py"]
