"""Public errors carry fixed safe codes, never dependency exception strings."""
import grpc


class ServiceError(Exception):
    def __init__(self, status: grpc.StatusCode, code: str):
        super().__init__(code)
        self.status, self.code = status, code
