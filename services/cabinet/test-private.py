"""Private mTLS checks; only mounted by the disposable test fixture."""
from datetime import datetime, UTC
from pathlib import Path
from uuid import uuid4, uuid7
import json
import grpc
from contracts.grpc.v1 import cabinet_pb2 as cabinet, cabinet_pb2_grpc as crpc, iam_pb2 as iam, iam_pb2_grpc as irpc


def channel(identity, target):
    root = Path('/test-certs') / identity
    pem = lambda name: (root / name).read_bytes()
    return grpc.secure_channel(target + ':50051', grpc.ssl_channel_credentials(pem('ca.crt'), pem('tls.key'), pem('tls.crt')))


bff = irpc.IamServiceStub(channel('bff', 'iam'))
owner = irpc.IamServiceStub(channel('cabinet', 'iam'))
reports = crpc.CabinetQueriesStub(channel('reporting', 'cabinet'))
guest = bff.CreateGuestSession(iam.CreateGuestSessionRequest(request_id=str(uuid4())), timeout=4)
user = bff.RegisterPatient(iam.RegisterPatientRequest(request_id=str(uuid4()), guest_access_token=guest.access_token,
    email=f'{uuid4()}@example.test', password=str(uuid4()), consent_version='demo-medical-v1'), timeout=4)
cmd = iam.CheckContentCommandAccessRequest(action='createDiaryEntry', command_id=str(uuid7()), operation_id=str(uuid7()))
cmd.context.actor.CopyFrom(user.principal.actor)
cmd.issued_at.FromDatetime(datetime.now(UTC))
cmd.resource.resource_type = 'cabinet'
cmd.resource.resource_id = user.principal.actor.subject_id
assert owner.CheckCabinetCommandAccess(cmd, timeout=4).allowed
q = cabinet.CabinetQuery(session_id=user.principal.actor.session_id, action='doctorSnapshot', from_date='2026-01-01', to_date='2026-01-31', sections=['diary'])
meta = [('authorization', 'Bearer ' + user.access_token)]
assert json.loads(reports.Read(q, metadata=meta, timeout=4).json) == {'diary': []}
bff.WithdrawMedicalConsent(iam.AuthenticateRequest(access_token=user.access_token), timeout=4)
assert not owner.CheckCabinetCommandAccess(cmd, timeout=4).allowed  # accepted while consented; now revoked
try:
    reports.Read(q, metadata=meta, timeout=4)
except grpc.RpcError as e:
    assert e.code() == grpc.StatusCode.PERMISSION_DENIED, e.code()
else:
    raise AssertionError('snapshot released after withdrawal')
print('PASS: cabinet execution reauthorization after withdrawal and scoped reporting mTLS read')
