"""BFF-identity client for real IAM → AI → provider container smoke test."""
import os
from pathlib import Path
from uuid import uuid7
import grpc
from contracts.grpc.v1 import ai_pb2 as api, ai_pb2_grpc as rpc, iam_pb2 as iam, iam_pb2_grpc as irpc
from .fixtures import request


def main():
    root = Path('/run/iam-tls')
    credentials = grpc.ssl_channel_credentials((root/'ca.crt').read_bytes(),
                               (root/'tls.key').read_bytes(),(root/'tls.crt').read_bytes())
    with grpc.secure_channel('iam:50051',credentials) as channel:
        accounts = irpc.IamServiceStub(channel)
        admin = accounts.SignInStaff(iam.SignInStaffRequest(request_id=str(uuid7()),
            email=os.environ['IAM_ADMIN_EMAIL'],password=os.environ['IAM_ADMIN_PASSWORD']),timeout=5)
        guest = accounts.CreateGuestSession(iam.CreateGuestSessionRequest(request_id=str(uuid7())),timeout=5)
        patient = accounts.RegisterPatient(iam.RegisterPatientRequest(request_id=str(uuid7()),
            email=f'{uuid7()}@example.test',password='container-test-password',consent_version='demo-medical-v1'),timeout=5)
    req = request()
    req.context.actor.CopyFrom(guest.principal.actor)
    req.snapshot.owner_subject_id = guest.principal.actor.subject_id
    metadata = [('authorization','Bearer '+patient.access_token)]
    with grpc.secure_channel('ai:50051',credentials) as channel:
        client = rpc.AiServiceStub(channel)
        ctx = request().context
        ctx.actor.CopyFrom(admin.principal.actor)
        admin_auth = [('authorization','Bearer '+admin.access_token)]
        before = client.GetAISettings(api.GetAISettingsRequest(context=ctx),metadata=admin_auth,timeout=5)
        assert not before.enabled and not before.has_api_key
        before.enabled, before.hostname, before.model = True, 'http://provider:9000/v1', 'synthetic-test-model'
        ctx.request_id = str(uuid7())
        saved = client.UpdateAISettings(api.UpdateAISettingsRequest(context=ctx,settings=before,
            api_key='test-only'),metadata=admin_auth,timeout=5)
        assert saved.enabled and saved.has_api_key and not hasattr(saved,'api_key')
        try:
            list(client.StreamChat(req,metadata=[('authorization','Bearer '+guest.access_token)],timeout=5))
        except grpc.RpcError as error:
            assert error.code()==grpc.StatusCode.PERMISSION_DENIED
        else:
            raise AssertionError('Guest reached AI chat')
        req.context.actor.CopyFrom(patient.principal.actor)
        req.snapshot.owner_subject_id = patient.principal.actor.subject_id
        events = list(client.StreamChat(req,metadata=metadata,timeout=10))
        assert [x.state for x in events if x.HasField('state')]==['preparing','generating','validating']
        assert [x.delta for x in events if x.HasField('delta')]==['Нейтральное ','пояснение.']
        assert events[-1].completed.revision==1
        assert client.Chat(req,metadata=metadata,timeout=5)==events[-1].completed
        next_req = api.ChatRequest()
        next_req.CopyFrom(req)
        next_req.context.request_id = str(uuid7())
        next_req.expected_revision = 1
        next_req.message = 'Поясните подробнее'
        next_req.ClearField('snapshot')
        assert client.Chat(next_req,metadata=metadata,timeout=10).revision==2
        history = client.GetConversation(api.GetConversationRequest(context=req.context,
            conversation_id=req.conversation_id),metadata=metadata,timeout=5)
        assert len(history.turns)==2
    print('Container RPC: real IAM + AI + SSE provider, memory, retry and streaming OK')


if __name__ == '__main__':
    main()
