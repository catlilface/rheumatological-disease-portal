"""Seed disposable Documents fixtures and verify them through the actual gRPC services."""

from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

import grpc
from pg8000.dbapi import connect

from contracts.common.v1 import metadata_pb2 as metadata
from contracts.grpc.v1 import files_pb2 as files, files_pb2_grpc
from contracts.grpc.v1 import iam_pb2 as iam, iam_pb2_grpc


def synthetic_pdf():
    content = b"BT /F1 16 Tf 40 740 Td (Documents smoke test - synthetic PDF) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n%s\nendobj\n" % (number, obj))
    xref = len(pdf)
    pdf.extend(b"xref\n0 %d\n0000000000 65535 f \n" % len(offsets))
    for offset in offsets[1:]:
        pdf.extend(b"%010d 00000 n \n" % offset)
    pdf.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offsets), xref))
    return bytes(pdf)


def database(name):
    password = Path(f"/run/secrets/{name}-password").read_text().strip()
    return connect(host="postgres", database=f"mis_{name}", user=f"mis_{name}_app", password=password, timeout=5)


def seed_result(owner_id):
    revision = json.dumps([{
        "survey_id": "fixture", "weights_version": "w1", "block_scores": {}, "total_score": 0,
        "scoring_complete": True, "level": "LOW", "reason": "score", "matched_range": None,
        "missing_required": [], "contributing_answers": [], "red_flags": [], "recommendations": [],
        "disclaimer": "Synthetic test data", "created_at": datetime.now(UTC).isoformat(),
    }])
    with closing(database("screening")) as db, closing(db.cursor()) as cur:
        cur.execute(
            """INSERT INTO questionnaire_versions(survey_code, weights_version, disclaimer_version, definition)
               VALUES (%s, 'w1', 'd1', '{}') RETURNING id""", (f"documents-smoke-{uuid4()}",),
        )
        questionnaire = cur.fetchone()[0]
        cur.execute(
            """INSERT INTO screening_sessions(owner_id, questionnaire_version_id, disclaimer_accepted_at)
               VALUES (%s, %s, now()) RETURNING id""", (owner_id, questionnaire),
        )
        session = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO screening_results(session_id, revisions) VALUES (%s, %s::jsonb) RETURNING id",
            (session, revision),
        )
        result = cur.fetchone()[0]
        cur.execute(
            "UPDATE screening_sessions SET status='completed', final_result_id=%s WHERE id=%s",
            (result, session),
        )
        db.commit()
    return result


def seed_file(owner_id, result_id, payload):
    key = f"documents-smoke/{uuid4()}.pdf"
    request = Request(f"http://seaweedfs:8888/{key}", method="PUT", data=payload,
                      headers={"Content-Type": "application/pdf"})
    with urlopen(request, timeout=10):
        pass
    with closing(database("files")) as db, closing(db.cursor()) as cur:
        cur.execute(
            """INSERT INTO stored_files(object_key, owner_id, report_id, source_result_id,
                      source_result_version, filename, media_type, size_bytes, sha256)
               VALUES (%s, %s, uuidv7(), %s, 1, 'synthetic.pdf', 'application/pdf', %s, %s)
               RETURNING id""",
            (key, owner_id, result_id, len(payload), sha256(payload).digest()),
        )
        file_id = cur.fetchone()[0]
        cur.execute(
            """INSERT INTO download_grants(file_id, subject_id, token_hash, expires_at)
               VALUES (%s, %s, %s, now() + interval '5 minutes')""",
            (file_id, owner_id, sha256(uuid4().bytes).digest()),
        )
        db.commit()
    return file_id


def channel(name):
    directory = Path("/run/fixture-tls")
    creds = grpc.ssl_channel_credentials(
        (directory / "ca.crt").read_bytes(), (directory / "tls.key").read_bytes(),
        (directory / "tls.crt").read_bytes(),
    )
    connection = grpc.secure_channel(f"{name}:50051", creds)
    try:
        grpc.channel_ready_future(connection).result(timeout=20)
    except Exception:
        connection.close()
        raise
    return connection


def inputs(session, file_id):
    context = metadata.RequestContext(request_id=str(uuid4()), actor=session.principal.actor)
    headers = (("authorization", "Bearer " + session.access_token),)
    return files.DownloadFileRequest(context=context, file_id=str(file_id)), headers


def assert_denied(client, session, file_id):
    request, headers = inputs(session, file_id)
    try:
        next(client.DownloadFile(request, metadata=headers, timeout=8))
    except grpc.RpcError as error:
        if error.code() == grpc.StatusCode.NOT_FOUND:
            return
        raise
    raise AssertionError("protected file returned a frame")


def main():
    with channel("iam") as connection:
        authority = iam_pb2_grpc.IamServiceStub(connection)
        owner, stranger = [
            authority.CreateGuestSession(iam.CreateGuestSessionRequest(request_id=str(uuid4())), timeout=5)
            for _ in range(2)
        ]
    owner_id = UUID(owner.principal.actor.subject_id)
    payload = synthetic_pdf()
    result_id = seed_result(owner_id)
    file_id = seed_file(owner_id, result_id, payload)
    with channel("documents") as connection:
        client = files_pb2_grpc.FilesQueryServiceStub(connection)
        request, headers = inputs(owner, file_id)
        info = client.GetFile(files.GetFileRequest(context=request.context, file_id=request.file_id),
                              metadata=headers, timeout=8)
        assert info.file_id == str(file_id)
        assert info.source_result.result_id == str(result_id) and info.source_result.version == 1
        assert info.media_type == "application/pdf" and info.size_bytes == len(payload)
        assert info.access_expires_at.ToDatetime(tzinfo=UTC) > datetime.now(UTC)
        frames = client.DownloadFile(request, metadata=headers, timeout=8)
        first = next(frames)
        assert first.HasField("metadata") and first.metadata.size_bytes == len(payload)
        assert b"".join(frame.data for frame in frames) == payload
        print(f"OK: owner downloaded {len(payload)} bytes, file_id={file_id}")
        assert_denied(client, stranger, file_id)
        print("OK: another guest receives NOT_FOUND")
        with closing(database("files")) as db, closing(db.cursor()) as cur:
            cur.execute(
                """UPDATE download_grants SET issued_at=now()-interval '10 minutes',
                   expires_at=now()-interval '5 minutes' WHERE file_id=%s""", (file_id,),
            )
            db.commit()
        assert_denied(client, owner, file_id)
        print("OK: expired permission receives NOT_FOUND")
        with closing(database("files")) as db, closing(db.cursor()) as cur:
            cur.execute(
                """UPDATE download_grants SET expires_at=now()+interval '5 minutes',
                   revoked_at=now() WHERE file_id=%s""", (file_id,),
            )
            db.commit()
        assert_denied(client, owner, file_id)
        print("OK: revoked permission receives NOT_FOUND")


if __name__ == "__main__":
    main()
