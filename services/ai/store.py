"""Durable completed conversations in mis_ai, serialized across service replicas."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
from time import sleep
from database import connect_service, transaction_cursor
from .domain import Conversation, Snapshot, Turn
from .settings import Settings


_FIELDS = 'enabled,hostname,model,timeout_seconds,max_output_tokens,max_history_pairs,max_context_chars'
_PUBLIC = f'SELECT {_FIELDS},api_key IS NOT NULL FROM public.ai_settings WHERE singleton'


def encryption_secret(path='/run/secrets/ai-settings-key'):
    secret = Path(path).read_text(encoding='ascii').strip()
    if not re.fullmatch('[0-9a-fA-F]{64}',secret):
        raise RuntimeError('Invalid AI settings encryption secret')
    return secret


def public_row(row):
    return Settings(*row[:3],'',*row[3:-1]).public(has_api_key=row[-1])


def connect_ai():
    return connect_service('ai')


class PostgresStore:
    def __init__(self, connection, history_limit=10, *, key_reader=encryption_secret):
        self.connection, self.history_limit = connection, history_limit
        self.key_reader = key_reader

    def check(self):
        with closing(self.connection()) as db, closing(db.cursor()) as cursor:
            cursor.execute('SELECT c.revision,t.revision FROM ai_conversations c '
                           'LEFT JOIN ai_turns t ON false LIMIT 0')
            cursor.execute('SELECT singleton FROM public.ai_settings WHERE singleton')
            if not cursor.fetchone():
                raise RuntimeError('AI settings missing')

    def settings(self):
        with transaction_cursor(self.connection) as cursor:
            cursor.execute(f'SELECT {_FIELDS},api_key FROM public.ai_settings WHERE singleton')
            row = cursor.fetchone()
            key = ''
            if row[-1] is not None:
                cursor.execute('SELECT public.pgp_sym_decrypt(%s::bytea,%s::text)',(row[-1],self.key_reader()))
                key = cursor.fetchone()[0]
            return Settings(*row[:3],key,*row[3:-1]).validated()

    def public_settings(self):
        with transaction_cursor(self.connection) as cursor:
            cursor.execute(_PUBLIC)
            return public_row(cursor.fetchone())

    def update_settings(self, request):
        with transaction_cursor(self.connection) as cursor:
            cursor.execute(_PUBLIC + ' FOR UPDATE')
            previous = public_row(cursor.fetchone())
            value = Settings.from_update(request,previous)
            # Omission preserves ciphertext, including across concurrent updates. An
            # explicit empty key clears it (pgcrypto returns NULL for NULL inputs).
            cursor.execute(f'''UPDATE public.ai_settings SET enabled=%s,hostname=%s,model=%s,
                api_key=CASE WHEN %s THEN public.pgp_sym_encrypt(%s::text,%s::text) ELSE api_key END,
                timeout_seconds=%s,max_output_tokens=%s,max_history_pairs=%s,max_context_chars=%s WHERE singleton
                RETURNING {_FIELDS},api_key IS NOT NULL''',
                (value.enabled,value.hostname,value.model,request.HasField('api_key'),value.api_key or None,
                 self.key_reader() if value.api_key else None,value.timeout,value.max_output_tokens,
                 value.max_history_pairs,value.max_context_chars))
            return public_row(cursor.fetchone())

    @contextmanager
    def transaction(self, conversation_id, check=lambda:None):
        with transaction_cursor(self.connection) as cursor:
            cursor.execute("SET LOCAL statement_timeout = '5000ms'")
            while True:
                check()
                cursor.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))',('ai:'+conversation_id,))
                if cursor.fetchone()[0]:
                    break
                sleep(.025)
            yield Transaction(cursor,conversation_id,self.history_limit)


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

    def history(self, version):
        self.cursor.execute('''SELECT request_id,revision,context_version,question,answer,safety_refusal,fingerprint
            FROM ai_turns WHERE conversation_id=%s AND context_version=%s ORDER BY revision''',(self.cid,version))
        return tuple(self._turn(row) for row in self.cursor.fetchall())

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
