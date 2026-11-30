"""Transactional store protocol and a deterministic in-memory implementation."""
from contextlib import AbstractContextManager, contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from threading import Lock
from typing import Protocol

from .domain import OperationReservation, Receipt, Rejected, Revision, StoredOperation


class ContentTransaction(Protocol):
    def lock_command(self, command_id: str, operation_id: str) -> None: ...
    def lock_material(self, material_id: str) -> None: ...
    def mutation(self) -> AbstractContextManager[None]: ...
    def get_receipt(self, command_id: str) -> Receipt | None: ...
    def get_operation(self, operation_id: str) -> StoredOperation | OperationReservation | None: ...
    def save_receipt(self, receipt: Receipt) -> None: ...
    def save_operation(self, operation: StoredOperation) -> None: ...
    def get_current(self, material_id: str) -> Revision | None: ...
    def get_revision(self, material_id: str, version: int) -> Revision | None: ...
    def save_revision(self, revision: Revision) -> None: ...
    def append_event(self, event: bytes) -> None: ...


class ContentStore(Protocol):
    def transaction(self) -> AbstractContextManager[ContentTransaction]: ...


@dataclass
class _State:
    current: dict[str, Revision] = field(default_factory=dict)
    revisions: dict[tuple[str, int], Revision] = field(default_factory=dict)
    slugs: dict[str, str] = field(default_factory=dict)
    codes: dict[str, str] = field(default_factory=dict)
    receipts: dict[str, Receipt] = field(default_factory=dict)
    operations: dict[str, StoredOperation] = field(default_factory=dict)
    outbox: list[bytes] = field(default_factory=list)


class _MemoryTransaction:
    def __init__(self, state: _State):
        self._state = state

    def lock_command(self, command_id: str, operation_id: str) -> None:
        pass  # The enclosing memory transaction owns the store lock.

    def lock_material(self, material_id: str) -> None:
        pass

    @contextmanager
    def mutation(self):
        saved = deepcopy(self._state)
        try:
            yield
        except Exception:
            self._state = saved
            raise

    def get_receipt(self, command_id: str) -> Receipt | None:
        return self._state.receipts.get(command_id)

    def get_operation(self, operation_id: str) -> StoredOperation | None:
        return self._state.operations.get(operation_id)

    def save_receipt(self, receipt: Receipt) -> None:
        self._state.receipts.setdefault(receipt.command_id, receipt)

    def save_operation(self, operation: StoredOperation) -> None:
        if operation.operation_id in self._state.operations:
            raise RuntimeError('Operation outcomes are immutable')
        self._state.operations[operation.operation_id] = operation

    def get_current(self, material_id: str) -> Revision | None:
        return self._state.current.get(material_id)

    def get_revision(self, material_id: str, version: int) -> Revision | None:
        return self._state.revisions.get((material_id, version))

    def save_revision(self, revision: Revision) -> None:
        body = revision.content
        for index, name in ((self._state.slugs, body.slug), (self._state.codes, body.editorial_code)):
            if name in index and index[name] != revision.material_id:
                raise Rejected('MATERIAL_IDENTITY_CONFLICT')
        previous = self.get_current(revision.material_id)
        if revision.version != (previous.version + 1 if previous else 1):
            raise RuntimeError('Revision must advance by one')
        self._state.slugs[body.slug] = self._state.codes[body.editorial_code] = revision.material_id
        self._state.revisions[revision.material_id, revision.version] = revision
        self._state.current[revision.material_id] = revision

    def append_event(self, event: bytes) -> None:
        self._state.outbox.append(event)


class InMemoryContentStore:
    def __init__(self):
        self._state = _State()
        self._lock = Lock()

    @contextmanager
    def transaction(self):
        with self._lock:
            transaction = _MemoryTransaction(deepcopy(self._state))
            yield transaction
            self._state = transaction._state

    def outbox_events(self) -> tuple[bytes, ...]:
        with self._lock:
            return tuple(self._state.outbox)
