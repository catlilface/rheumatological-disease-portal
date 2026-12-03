"""Synthetic transport harness, never imported by the Screening server."""
import asyncio
from pathlib import Path
from contracts.common.v1 import metadata_pb2 as metadata
from ..main import Screening
from ..postgres_store import PostgresScreeningStore
from ..registry import LocalRegistry
from ..storage import DEMO_DISCLAIMER, DEMO_DISCLAIMER_VERSION, InMemoryScreeningStore
from ..workflow import ScreeningWorkflow


class FixtureScreening(Screening):
    GetSurvey = Screening._survey

    async def handle_command(self, command):
        operation = await asyncio.to_thread(self.workflow.execute, command)
        return 'succeeded' if operation.state == metadata.OPERATION_STATE_SUCCEEDED else 'rejected'


def build_mock_screening(connect=None):
    path = Path(__file__).parent / 'fixtures/example_rules.json'
    if connect is not None:
        storage = PostgresScreeningStore(connect)
        storage.publish(path, disclaimer_version=DEMO_DISCLAIMER_VERSION, disclaimer=DEMO_DISCLAIMER)
    else:
        rules = LocalRegistry()
        rules.publish(path)
        storage = InMemoryScreeningStore(rules)
    return FixtureScreening(ScreeningWorkflow(storage), 'example')
