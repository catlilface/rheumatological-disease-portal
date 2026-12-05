"""Migration fixtures for disposable test databases. Deployments use dbmate."""
from pathlib import Path


def up_migrations(root: Path, owner: str):
    """Yield (path, up SQL); the caller owns execution and transaction boundaries."""
    directory = root / 'services' / owner / 'migrations'
    paths = sorted(directory.glob('*.sql'))
    if not paths:
        raise FileNotFoundError(f'no migrations found for {owner} in {directory}')
    for path in [root / 'infra/db/common/001_messaging.sql', *paths]:
        yield path, path.read_text(encoding='utf-8').partition('-- migrate:down')[0]
