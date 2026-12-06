import unittest
from unittest.mock import Mock, call

from database import transaction_cursor


class TransactionTests(unittest.TestCase):
    def test_commit_closes_cursor_and_connection(self):
        db = Mock()
        with transaction_cursor(lambda: db) as cursor:
            self.assertIs(cursor, db.cursor.return_value)
        self.assertEqual(db.mock_calls, [call.cursor(), call.commit(), call.cursor().close(), call.close()])

    def test_failed_commit_rolls_back_before_cleanup(self):
        db = Mock()
        db.commit.side_effect = RuntimeError('commit failed')
        with self.assertRaisesRegex(RuntimeError, 'commit failed'), transaction_cursor(lambda: db):
            pass
        self.assertEqual(db.mock_calls, [call.cursor(), call.commit(), call.rollback(), call.cursor().close(), call.close()])

    def test_cancellation_rolls_back_without_commit(self):
        db = Mock()
        with self.assertRaises(KeyboardInterrupt), transaction_cursor(lambda: db):
            raise KeyboardInterrupt
        self.assertEqual(db.mock_calls, [call.cursor(), call.rollback(), call.cursor().close(), call.close()])
