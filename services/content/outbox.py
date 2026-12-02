"""Publish committed Content events, preserving IDs and per-material ordering."""
import json

from contracts.events.v1.content_pb2 import ContentEvent
from .messaging import HEADER, valid_topic


# Older publishers stored INVALID_TOPIC_EXCEPTION and TOPIC_AUTHORIZATION_FAILED
# as numeric strings in publish_error.
_RETRYABLE_QUARANTINE_CODES = ('17', '29')


class PublishFailure(OSError):
    def __init__(self, code, *, permanent=False):
        self.code, self.permanent = code, permanent
        super().__init__(code)


class OutboxPublisher:
    def __init__(self, store, publish, *, topic='dev.content.events.v1', dead_topic='dev.content.dead.v1'):
        if not valid_topic(topic) or not valid_topic(dead_topic) or topic == dead_topic:
            raise ValueError('Invalid Content event/DLQ topics')
        self.store, self.publish, self.topic, self.dead_topic = store, publish, topic, dead_topic

    def publish_one(self) -> bool:
        handled, retry_error = False, None
        with self.store.transaction() as tx:
            tx.cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended('content:publisher',0))")
            tx.cursor.execute('''SELECT event_id,payload,occurred_at FROM outbox_events AS pending
                WHERE pending.published_at IS NULL
                AND (pending.quarantined_at IS NULL OR pending.publish_error IN (%s,%s))
                AND NOT EXISTS (SELECT 1 FROM outbox_events AS earlier
                    WHERE earlier.source=pending.source AND earlier.entity_type=pending.entity_type
                    AND earlier.entity_id=pending.entity_id AND earlier.entity_version<pending.entity_version
                    AND earlier.published_at IS NULL)
                ORDER BY pending.occurred_at,pending.event_id LIMIT 1''', _RETRYABLE_QUARANTINE_CODES)
            event_row = tx.cursor.fetchone()
            tx.cursor.execute('''SELECT event_id,source_topic,source_partition,source_offset,code,operation_id,occurred_at
                FROM content_dead_letters WHERE published_at IS NULL
                AND (quarantined_at IS NULL OR publish_error IN (%s,%s))
                ORDER BY occurred_at,event_id LIMIT 1''', _RETRYABLE_QUARANTINE_CODES)
            dead_row = tx.cursor.fetchone()
            # Compare both queue heads so sustained traffic cannot starve the
            # other queue. The ordering survives restarts and multiple publishers.
            pending = [(table, row) for table, row in
                       (('outbox_events', event_row), ('content_dead_letters', dead_row)) if row is not None]
            pending.sort(key=lambda item: (item[1][-1], item[1][0]))
            for table, row in pending:
                if table == 'outbox_events':
                    event_id, value = row[0], bytes(row[1])
                    meta = ContentEvent.FromString(value).metadata
                    key = meta.entity_type + ':' + meta.entity_id
                    header = dict(id=str(event_id), operation_id=meta.operation_id, stream=meta.entity_type,
                                  entity_id=meta.entity_id, version=meta.entity_version, kind='event')
                    topic, headers = self.topic, [(HEADER, json.dumps(header, separators=(',', ':')).encode())]
                else:
                    event_id = row[0]
                    body = dict(topic=row[1], partition=row[2], offset=row[3], code=row[4])
                    if row[5]:
                        body['operation_id'] = str(row[5])
                    value, key = json.dumps(body, separators=(',', ':')).encode(), f'{row[1]}:{row[2]}:{row[3]}'
                    topic, headers = self.dead_topic, []
                try:
                    self.publish(topic, key, value, headers)
                except PublishFailure as error:
                    if not error.permanent:
                        # Give the other topic a chance without changing this row.
                        retry_error = retry_error or error
                        continue
                    tx.cursor.execute(f'UPDATE {table} SET quarantined_at=now(),publish_error=%s WHERE event_id=%s',
                                      (error.code, event_id))
                else:
                    tx.cursor.execute(f'''UPDATE {table} SET published_at=now(),quarantined_at=NULL,publish_error=NULL
                                      WHERE event_id=%s''', (event_id,))
                handled = True
                break
        # Commit any successful fallback before reporting the original failure.
        if retry_error is not None:
            raise retry_error
        return handled


class KafkaPublisher:
    """Confluent synchronous ack boundary; never interpret enqueue as delivery."""
    def __init__(self, producer, *, timeout=10):
        self.producer, self.timeout = producer, timeout

    def __call__(self, topic, key, value, headers):
        from confluent_kafka import KafkaError, KafkaException
        outcome = []
        try:
            self.producer.produce(topic, key=key.encode(), value=value, headers=headers,
                                  on_delivery=lambda error, message: outcome.append(error))
            self.producer.flush(self.timeout)
        except KafkaException as error:
            outcome.append(error.args[0])
        if not outcome:
            raise PublishFailure('ACK_TIMEOUT')
        if outcome[0] is not None:
            code = outcome[0].code()
            raise PublishFailure(str(code), permanent=code == KafkaError.MSG_SIZE_TOO_LARGE)
