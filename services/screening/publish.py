"""Explicit operator publication of a supplied complete definition (never a startup seed)."""
import argparse
from pathlib import Path

from .postgres_store import PostgresScreeningStore, connect_screening


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('definition', type=Path)
    parser.add_argument('--disclaimer-version', required=True)
    parser.add_argument('--disclaimer-file', type=Path, required=True)
    args = parser.parse_args()
    PostgresScreeningStore(connect_screening).publish(args.definition, disclaimer_version=args.disclaimer_version,
        disclaimer=args.disclaimer_file.read_text('utf-8').strip())


if __name__ == '__main__':
    main()
