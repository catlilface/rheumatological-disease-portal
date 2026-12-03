"""Durable completed conversations in mis_ai, serialized across service replicas."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
from time import sleep
from pg8000.dbapi import connect
from .domain import Conversation, Snapshot, Turn


def connect_ai():
    return connect(host=os.environ['PGHOST'],port=5432,database='mis_ai',user='mis_ai_app',timeout=4,
                   password=Path('/run/secrets/db-password').read_text(encoding='utf-8').strip())


class PostgresStore:
    def __init__(self, connection, history_limit=10):
        self.connection, self.history_limit = connection, history_limit

    def check(self):
        with closing(self.connection()) as db, closing(db.cursor()) as cursor:
            cursor.execute('SELECT c.revision,t.revision FROM ai_conversations c '
                           'LEFT JOIN ai_turns t ON false LIMIT 0')

    @contextmanager
    def transaction(self, conversation_id, check=lambda:None):
        with closing(self.connection()) as db, closing(db.cursor()) as cursor:
            try:
                cursor.execute("SET LOCAL statement_timeout = '5000ms'")
                while True:
                    check()
                    cursor.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))',('ai:'+conversation_id,))
                    if cursor.fetchone()[0]:
                        break
                    sleep(.025)
                yield Transaction(cursor,conversation_id,self.history_limit)
                db.commit()
            except BaseException:
                db.rollback()
                raise


class Transaction:
    def __init__(self, cursor, conversation_id, history_limit):
        self.cursor, self.cid, self.limit = cursor,conversation_id,history_limit

    def read(self):
        self.cursor.execute('SELECT revision,snapshot FROM ai_conversations WHERE id=%s',(self.cid,))
        row = self.cursor.fetchone()
        if not row:
            return None
        self.cursor.execute('''SELECT request_id,revision,context_version,question,answer,safety_refusal,fingerprint
            FROM ai_turns WHERE conversation_id=%s ORDER BY revision DESC LIMIT %s''',(self.cid,self.limit))
        turns = tuple(reversed([self._turn(t) for t in self.cursor.fetchall()]))
        return Conversation(self.cid,row[0],Snapshot(**row[1]),turns)

    @staticmethod
    def _turn(row):
        return Turn(str(row[0]),row[1],row[2],row[3],row[4],row[5],bytes(row[6]))

    def find_turn(self, request_id):
        self.cursor.execute('''SELECT request_id,revision,context_version,question,answer,safety_refusal,fingerprint
            FROM ai_turns WHERE conversation_id=%s AND request_id=%s''',(self.cid,request_id))
        row = self.cursor.fetchone()
        return self._turn(row) if row else None

    def save(self, snapshot, turn):
        self.cursor.execute('''INSERT INTO ai_conversations(id,owner_id,result_id,context_version,snapshot,revision)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET
            context_version=excluded.context_version,snapshot=excluded.snapshot,revision=excluded.revision,updated_at=now()''',
            (self.cid,snapshot.owner_subject_id,snapshot.result_id,snapshot.version,
             json.dumps(snapshot.to_dict(),ensure_ascii=False,allow_nan=False),turn.revision))
        self.cursor.execute('''INSERT INTO ai_turns(conversation_id,request_id,revision,context_version,
            fingerprint,question,answer,safety_refusal) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
            (self.cid,turn.request_id,turn.revision,turn.context_version,turn.fingerprint,
             turn.question,turn.answer,turn.safety_refusal))
