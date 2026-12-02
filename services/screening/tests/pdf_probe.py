"""One-shot test process: obtain synthetic actor as BFF, read ONLY exact version as Documents."""
import json
from pathlib import Path
import sys
import grpc
from contracts.common.v1 import metadata_pb2, screening_pb2
from contracts.grpc.v1 import iam_pb2, iam_pb2_grpc, screening_pb2 as api, screening_pb2_grpc as rpc


def channel(target, cert):
    root = Path('/test-tls') / cert
    creds = grpc.ssl_channel_credentials((root/'ca.crt').read_bytes(), (root/'tls.key').read_bytes(),
                                         (root/'tls.crt').read_bytes())
    return grpc.secure_channel(target, creds)


if __name__ == '__main__':
    token, ref = json.load(sys.stdin)
    with channel('iam:50051', 'bff') as conn:
        principal = iam_pb2_grpc.IamServiceStub(conn).Authenticate(iam_pb2.AuthenticateRequest(access_token=token), timeout=3)
    with channel('screening:50051', 'documents') as conn:
        client = rpc.ScreeningQueryServiceStub(conn)
        context = metadata_pb2.RequestContext(actor=principal.actor)
        request = api.GetResultRequest(context=context, result=screening_pb2.ResultReference(**ref))
        cookie = [('cookie', 'portal_session=' + token)]
        result = client.GetResult(request, metadata=cookie, timeout=5)
        assert result.reference == request.result and result.subject_id == principal.actor.subject_id
        try:
            client.GetSession(api.GetSessionRequest(context=context, session_id=result.session_id), metadata=cookie, timeout=5)
        except grpc.RpcError as exc:
            assert exc.code() == grpc.StatusCode.UNAUTHENTICATED
        else:
            raise AssertionError('Documents must not browse sessions')
        print('PASS: Documents mTLS exact-result read; session browsing denied')
