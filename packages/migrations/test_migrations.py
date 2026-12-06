from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from packages.migrations import up_migrations


class MigrationFixtureTests(unittest.TestCase):
    def test_missing_owner_files_fail_before_yielding_common_sql(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for owner in ('absent', 'empty'):
                with self.subTest(owner=owner):
                    if owner == 'empty':
                        (root / 'services' / owner / 'migrations').mkdir(parents=True)
                    with self.assertRaisesRegex(FileNotFoundError, f'no migrations found for {owner}'):
                        next(up_migrations(root, owner))

    def test_common_then_sorted_owner_files_without_down_sql(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, sql in (
                ('infra/db/common/001_messaging.sql', 'common'),
                ('services/demo/migrations/003_b.sql', 'up b'),
                ('services/demo/migrations/002_a.sql', 'up ä\n-- migrate:down\ndrop a'),
                ('services/other/migrations/002_other.sql', 'other'),
            ):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(sql, encoding='utf-8')
            self.assertEqual([(p.name, sql) for p, sql in up_migrations(root, 'demo')], [
                ('001_messaging.sql', 'common'), ('002_a.sql', 'up ä\n'), ('003_b.sql', 'up b'),
            ])
