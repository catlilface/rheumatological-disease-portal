#!/usr/bin/env bash
# Verify private transports and committed delivery on the local MVP stack.
set -euo pipefail
case ${1:?usage: bash infra/check-transport.sh compose|k8s} in
 compose) run() { docker compose exec -T "$@"; };;
 k8s) run() { local s=$1; shift; kubectl -n rdp-mvp exec -i "deploy/$s" -- "$@"; };;
 *) exit 2;;
esac
run bff sh -eu <<'SH'
nc -z -w 2 127.0.0.1 8000
nc -z -w 3 kafka 19092
nc -z -w 2 postgres 5432 # BFF connects with its own restricted application role.
for endpoint in qdrant:6333 seaweedfs:8888; do
    if nc -z -w 2 "${endpoint%:*}" "${endpoint#*:}"; then
        echo "unexpected direct access: $endpoint" >&2
        exit 1
    fi
done
SH
run content python - <<'PY'
from pathlib import Path
import grpc
from grpc_health.v1 import health_pb2 as p, health_pb2_grpc as g
root=Path('/run/iam-tls')
creds=grpc.ssl_channel_credentials((root/'ca.crt').read_bytes(),(root/'tls.key').read_bytes(),(root/'tls.crt').read_bytes())
print('Checking Content -> IAM mTLS health',flush=True)
with grpc.secure_channel('iam:50051',creds) as channel:
    grpc.channel_ready_future(channel).result(timeout=30)
    result=g.HealthStub(channel).Check(p.HealthCheckRequest(),timeout=5)
    assert result.status==p.HealthCheckResponse.SERVING,'IAM mTLS health is not SERVING'
print('OK: Content -> IAM mTLS health')
PY
run iam python - <<'PY'
from pathlib import Path
import grpc
from contracts.grpc.v1 import iam_pb2 as p, iam_pb2_grpc as g
creds=grpc.ssl_channel_credentials(Path('/run/iam-tls/ca.crt').read_bytes())
# Test client-certificate rejection independently of Service hairpin routing and
# NetworkPolicy. Keep verifying IAM's certificate against its DNS identity.
with grpc.secure_channel('127.0.0.1:50051',creds,options=[('grpc.ssl_target_name_override','iam')]) as channel:
    try: g.IamServiceStub(channel).CreateGuestSession(p.CreateGuestSessionRequest(),timeout=3)
    except grpc.RpcError as error:
        assert error.code()==grpc.StatusCode.UNAVAILABLE,f'Expected mTLS rejection UNAVAILABLE, got {error.code().name}'
    else: raise AssertionError('IAM accepted a client without a service certificate')
print('OK: IAM rejects a client without a service certificate over loopback')
PY
run content python - <<'PY'
from pathlib import Path
import grpc
from contracts.grpc.v1 import content_pb2 as p, content_pb2_grpc as g
root=Path('/run/iam-tls')
creds=grpc.ssl_channel_credentials((root/'ca.crt').read_bytes(),(root/'tls.key').read_bytes(),(root/'tls.crt').read_bytes())
with grpc.secure_channel('127.0.0.1:50051',creds,options=[('grpc.ssl_target_name_override','content')]) as channel:
    page=g.ContentQueryServiceStub(channel).ListPublishedArticles(p.ListPublishedArticlesRequest(),timeout=5)
    assert page.HasField('total') and page.total>=len(page.articles)
print('OK: Content mTLS query over loopback')
PY
run screening python - <<'PY'
import grpc
from contracts.grpc.v1 import screening_pb2 as p,screening_pb2_grpc as g
from service.identity import tls_credentials
from private_health import check
check('screening')
with grpc.secure_channel('localhost:50051',tls_credentials(),options=[('grpc.ssl_target_name_override','screening')]) as channel:
    try: g.ScreeningQueryServiceStub(channel).GetSurvey(p.GetSurveyRequest(),timeout=5)
    except grpc.RpcError as error: assert error.code() == grpc.StatusCode.PERMISSION_DENIED
    else: raise AssertionError('Survey query accepted a non-BFF certificate')
PY
run reporting python - <<'PY'
import grpc
from contracts.grpc.v1 import files_pb2,files_pb2_grpc,reporting_pb2,reporting_pb2_grpc
for host,expected in [('files',grpc.StatusCode.PERMISSION_DENIED),('localhost',grpc.StatusCode.NOT_FOUND)]:
    with grpc.insecure_channel(host+':50051') as channel:
        try:
            if host=='files': list(files_pb2_grpc.FilesQueryServiceStub(channel).DownloadFile(files_pb2.DownloadFileRequest(),timeout=5))
            else: reporting_pb2_grpc.ReportingQueryServiceStub(channel).GetReport(reporting_pb2.GetReportRequest(),timeout=5)
        except grpc.RpcError as error: assert error.code()==expected
        else: raise AssertionError('Expected a private fixed denial/not-found')
PY
run content python - <<'PY'
import json,os,time,uuid
from confluent_kafka import Producer,Consumer
brokers=os.environ['KAFKA_BOOTSTRAP_SERVERS']
topic=os.getenv('CONTENT_COMMAND_TOPIC','dev.content.commands.v1')
dead=os.getenv('CONTENT_DEAD_TOPIC','dev.content.dead.v1')
producer=Producer({'bootstrap.servers':brokers,'log_level':0})
coordinate=[]
def ack(error,message):
    assert error is None,'Kafka did not acknowledge the probe'
    coordinate.append((message.topic(),message.partition(),message.offset()))
# Untrusted identity must produce a safe DLQ record, never a forged operation.
producer.produce(topic,key=('infra-probe-'+str(uuid.uuid7())).encode(),value=b'invalid-probe',on_delivery=ack)
assert producer.flush(10)==0 and len(coordinate)==1
reader=Consumer({'bootstrap.servers':brokers,'group.id':'infra-dlq-'+str(uuid.uuid7()),
    'auto.offset.reset':'earliest','enable.auto.commit':False,'log_level':0})
reader.subscribe([dead]);deadline=time.monotonic()+40
try:
    while time.monotonic()<deadline:
        message=reader.poll(1)
        if message is None or message.error(): continue
        result=json.loads(message.value())
        if (result.get('topic'),result.get('partition'),result.get('offset'))==coordinate[0]:
            assert set(result)<= {'topic','partition','offset','code','operation_id'}
            assert result['code'] and 'operation_id' not in result
            break
    else: raise AssertionError('Content did not commit and deliver the safe DLQ probe')
finally: reader.close()
PY
echo 'OK: BFF data-store isolation, broker access, mTLS gRPC and committed Kafka/DLQ delivery'
