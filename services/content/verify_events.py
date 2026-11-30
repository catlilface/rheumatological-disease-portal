"""Read-only smoke consumer: compare Kafka with committed owner snapshots."""
import json
import os
import sys
from time import monotonic
from uuid import uuid7

from confluent_kafka import Consumer
from google.protobuf.json_format import MessageToDict
from contracts.common.v1 import content_pb2 as content
from contracts.events.v1.content_pb2 import ContentEvent
from .corpus import fingerprint
from .domain import KINDS, STATES
from .postgres_store import PostgresContentStore, connect_content


def verify(expected, *, timeout=60):
    watched = {(mid, int(version)): value for mid, versions in expected.items() for version, value in versions.items()}
    stored = {}
    for raw in PostgresContentStore(connect_content).outbox_events():
        event = ContentEvent.FromString(raw)
        key = event.metadata.entity_id, event.metadata.entity_version
        if key in watched:
            if key in stored: raise AssertionError('Multiple owner events for one version')
            stored[key] = raw
    if set(stored) != set(watched): raise AssertionError('Owner event history is incomplete')
    topic = os.getenv('CONTENT_EVENT_TOPIC', 'dev.content.events.v1')
    reader = Consumer({'bootstrap.servers': os.environ['KAFKA_BOOTSTRAP_SERVERS'],
        'group.id': 'mis34-smoke-' + str(uuid7()), 'auto.offset.reset': 'earliest',
        'enable.auto.commit': False, 'enable.auto.offset.store': False, 'log_level': 0})
    reader.subscribe([topic])
    found, seen, versions, projection = {}, set(), {}, {}
    deadline = monotonic() + timeout
    try:
        while set(found) != set(watched) and monotonic() < deadline:
            message = reader.poll(1)
            if message is None: continue
            if message.error(): raise AssertionError('Kafka read failed')
            raw = message.value()
            event = ContentEvent.FromString(raw)
            metadata = event.metadata
            key = metadata.entity_id, metadata.entity_version
            if key not in watched: continue
            if raw != stored[key]: raise AssertionError('Kafka payload differs from committed outbox')
            value = watched[key]
            wire = json.loads(dict(message.headers())['mis-delivery'])
            expected_header = dict(id=metadata.event_id, operation_id=metadata.operation_id,
                stream=metadata.entity_type, entity_id=metadata.entity_id, version=metadata.entity_version, kind='event')
            if wire != expected_header: raise AssertionError('Kafka envelope and event differ')
            if metadata.source != 'content' or metadata.operation_id != value['operation_id']:
                raise AssertionError('Event operation identity differs')
            if metadata.entity_type != value['entity_type']:
                raise AssertionError('Article/route event type differs')
            if message.key().decode() != metadata.entity_type + ':' + metadata.entity_id:
                raise AssertionError('Kafka entity key differs')
            if metadata.event_id in seen: continue  # At-least-once duplicate.
            if metadata.entity_version <= versions.get(metadata.entity_id, 0):
                raise AssertionError('Unique entity events are out of version order')
            seen.add(metadata.event_id)
            versions[metadata.entity_id] = metadata.entity_version
            route = metadata.entity_type == 'doctor_route'
            payload = event.WhichOneof('payload')
            if value['status'] == 'deleted':
                if payload != ('doctor_route_deleted' if route else 'article_deleted'):
                    raise AssertionError('Missing versioned tombstone')
                deleted_id = event.doctor_route_deleted.route_id if route else event.article_deleted.article_id
                if deleted_id != metadata.entity_id: raise AssertionError('Tombstone ID differs')
                projection.pop(metadata.entity_id, None)
            else:
                if payload != ('doctor_route_changed' if route else 'article_changed'):
                    raise AssertionError('Missing full revision event')
                article = event.doctor_route_changed.revision if route else event.article_changed.article
                body = MessageToDict(article.content, preserving_proto_field_name=True,
                                     use_integers_for_enums=True, always_print_fields_with_no_presence=True)
                body['kind'] = KINDS[article.content.kind]
                if (article.reference.article_id != metadata.entity_id or article.reference.version != metadata.entity_version
                        or article.status != STATES[value['status']] or fingerprint(body) != value['digest']
                        or article.author_id != value['author_id']):
                    raise AssertionError('Event revision differs from HTTP/owner state')
                if article.status in (content.REVIEW_STATUS_APPROVED, content.REVIEW_STATUS_PUBLISHED):
                    if (article.reviewer.subject_id != value['reviewer_id'] or not article.HasField('reviewed_at')
                            or article.reviewer.display_name != 'Редакция портала'):
                        raise AssertionError('Reviewer attribution differs')
                if article.status == content.REVIEW_STATUS_PUBLISHED:
                    if not article.HasField('published_at') or not article.content.sources:
                        raise AssertionError('Published projection lacks review/sources')
                    projection[metadata.entity_id] = metadata.entity_version
                else:
                    projection.pop(metadata.entity_id, None)
            found[key] = metadata.event_id
    finally:
        reader.close()
    if set(found) != set(watched): raise AssertionError('Timed out waiting for committed events')
    published = {mid: max(map(int, revisions)) for mid, revisions in expected.items()
                 if revisions[str(max(map(int, revisions)))]['status'] == 'published'}
    if projection != published: raise AssertionError('AI projection retained unpublished/deleted content')
    return {'events': len(found), 'unique_event_ids': len(seen), 'published_projection': len(projection),
            'entity_versions': versions}


if __name__ == '__main__':
    try:
        print(json.dumps(verify(json.load(sys.stdin))))
    except Exception:
        sys.exit('Content event verification failed')
