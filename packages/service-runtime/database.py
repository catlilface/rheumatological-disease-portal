"""Each service receives only its own password in Compose and Kubernetes."""
import os
import sys
from contextlib import closing, contextmanager
from pathlib import Path

from pg8000.dbapi import connect


def connect_service(service):
    db = f'mis_{service}'
    return connect(host=os.environ['PGHOST'], port=5432, database=db, user=f'{db}_app', timeout=4,
                   password=Path('/run/secrets/db-password').read_text(encoding='utf-8').strip())


@contextmanager
def transaction_cursor(connect_database):
    with closing(connect_database()) as conn, closing(conn.cursor()) as cursor:
        try:
            yield cursor
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def check_database(service):
    with closing(connect_service(service)) as conn:
        # Also verifies that owner migrations ran; pg_isready alone cannot do that.
        conn.cursor().execute('SELECT message_id FROM public.inbox_messages LIMIT 0')


if __name__ == '__main__':
    check_database(sys.argv[1])
