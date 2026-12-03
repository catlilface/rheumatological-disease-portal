"""Run via stdin in the Screening container of a DISPOSABLE integration stack only.

This publishes the repository's synthetic `example/v1` under its own name. It
never installs an example as the default clinical questionnaire. Not part of up.
"""
from pathlib import Path
import sys

from service.postgres_store import PostgresScreeningStore, connect_screening
from service.storage import DEMO_DISCLAIMER, DEMO_DISCLAIMER_VERSION

if sys.argv[1:] != ['--disposable-test-db']:
    raise SystemExit('Explicit --disposable-test-db required')
PostgresScreeningStore(connect_screening).publish(
    Path('service/tests/fixtures/example_rules.json'),
    disclaimer_version=DEMO_DISCLAIMER_VERSION,
    disclaimer=DEMO_DISCLAIMER,
)
