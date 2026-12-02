"""mTLS gRPC health probe, using only this service's own leaf key."""
from pathlib import Path
import sys

import grpc
from grpc_health.v1 import health_pb2, health_pb2_grpc


def check(name, *, target='localhost:50051', tls_dir='/run/iam-tls'):
    root = Path(tls_dir)
    credentials = grpc.ssl_channel_credentials((root / 'ca.crt').read_bytes(), (root / 'tls.key').read_bytes(),
                                               (root / 'tls.crt').read_bytes())
    with grpc.secure_channel(target, credentials, options=[('grpc.ssl_target_name_override', name)]) as channel:
        result = health_pb2_grpc.HealthStub(channel).Check(health_pb2.HealthCheckRequest(), timeout=3)
        if result.status != health_pb2.HealthCheckResponse.SERVING:
            raise RuntimeError('gRPC is not serving')


if __name__ == '__main__':
    try:
        check(sys.argv[1])
    except (OSError, grpc.RpcError, RuntimeError):
        sys.exit('Private gRPC health unavailable')
