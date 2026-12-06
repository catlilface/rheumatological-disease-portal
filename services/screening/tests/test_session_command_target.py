import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from contracts.common.v1 import metadata_pb2 as metadata
from services.screening.registry import LocalRegistry
from services.screening.storage import InMemoryScreeningStore
from services.screening.tests.test_workflow import EXAMPLE, command, start_command
from services.screening.workflow import ScreeningWorkflow


class SessionCommandTargetTests(unittest.TestCase):
    def test_abandon_uses_one_locked_session_for_authorization_and_update(self):
        rules = LocalRegistry()
        rules.publish(EXAMPLE)
        store = InMemoryScreeningStore(rules)
        workflow = ScreeningWorkflow(store)
        session_id = workflow.execute(start_command()).resources[0].resource_id
        transaction = store.transaction

        @contextmanager
        def traced_transaction():
            with transaction() as tx, patch.object(tx, 'get_session', wraps=tx.get_session) as lookup:
                yield tx
                lookup.assert_called_once_with(session_id, for_update=True)

        with patch.object(store, 'transaction', traced_transaction):
            for allowed in (False, True):
                request = command()
                request.abandon.session_id = session_id
                request.abandon.expected_session_version = 1
                authorize = Mock(return_value=allowed)
                outcome = workflow.execute(request, authorize=authorize)
                authorize.assert_called_once_with(request, 'guest')
                if allowed:
                    self.assertEqual(outcome.state, metadata.OPERATION_STATE_SUCCEEDED)
                else:
                    self.assertEqual(outcome.error.code, 'ACCESS_DENIED')

        with transaction() as tx:
            session = tx.get_session(session_id)
            self.assertEqual((session.status, session.version), ('abandoned', 2))
