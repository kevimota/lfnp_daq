"""Resource arbitration for hardware locking.

Prevents conflicts when multiple workflows or tasks try to use the same
hardware resources (HV channels, digitizers, VME modules).
"""

from dataclasses import dataclass
from datetime import datetime, UTC
from typing import Optional
import json


@dataclass
class ResourceLock:
    """A lock on a hardware resource."""
    resource_key: tuple  # e.g. ("ps_channel", 1, 0, 3)
    workflow_run_id: int
    task_run_id: int
    locked_at: datetime
    expires_at: Optional[datetime] = None  # None = indefinite


class ResourceArbiter:
    """Manages hardware resource locks for workflows and tasks."""

    def __init__(self):
        self._locks: dict[tuple, ResourceLock] = {}

    def acquire(
        self,
        resource_keys: set[tuple],
        workflow_run_id: int,
        task_run_id: int,
        expires_at: Optional[datetime] = None,
    ) -> tuple[bool, set[tuple]]:
        """Try to acquire locks on multiple resources.

        Returns (success, conflicts) where conflicts is the set of
        resource_keys that are already locked.
        """
        conflicts = set()
        for key in resource_keys:
            if key in self._locks:
                conflicts.add(key)

        if conflicts:
            return False, conflicts

        # Acquire all locks atomically
        now = datetime.now(UTC)
        for key in resource_keys:
            self._locks[key] = ResourceLock(
                resource_key=key,
                workflow_run_id=workflow_run_id,
                task_run_id=task_run_id,
                locked_at=now,
                expires_at=expires_at,
            )

        return True, set()

    def release(self, resource_keys: set[tuple], workflow_run_id: int, task_run_id: int) -> None:
        """Release locks held by a specific task."""
        for key in resource_keys:
            lock = self._locks.get(key)
            if lock and lock.workflow_run_id == workflow_run_id and lock.task_run_id == task_run_id:
                del self._locks[key]

    def release_all(self, workflow_run_id: int) -> None:
        """Release all locks held by a workflow (all tasks)."""
        keys_to_remove = [
            key for key, lock in self._locks.items()
            if lock.workflow_run_id == workflow_run_id
        ]
        for key in keys_to_remove:
            del self._locks[key]

    def is_locked(self, resource_key: tuple) -> bool:
        """Check if a resource is locked."""
        return resource_key in self._locks

    def get_lock(self, resource_key: tuple) -> Optional[ResourceLock]:
        """Get the lock info for a resource."""
        return self._locks.get(resource_key)

    def list_locks(self) -> list[ResourceLock]:
        """List all active locks."""
        return list(self._locks.values())

    def get_workflow_locks(self, workflow_run_id: int) -> list[ResourceLock]:
        """Get all locks held by a workflow."""
        return [
            lock for lock in self._locks.values()
            if lock.workflow_run_id == workflow_run_id
        ]


# Global arbiter instance
_arbiter = ResourceArbiter()


def get_arbiter() -> ResourceArbiter:
    """Get the global resource arbiter."""
    return _arbiter
