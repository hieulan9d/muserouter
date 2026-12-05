"""Clearing the task history never drops a task that is still running."""

from __future__ import annotations

from muse2api.services.tasks import Task, TaskManager, TaskStatus


def test_clear(tmp_path) -> None:
    manager = TaskManager(tmp_path / "tasks.json")
    for status in (TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.SUCCEEDED):
        task = Task(kind="image", status=status)
        manager._tasks[task.id] = task
    assert manager.clear(failed_only=True) == 1
    assert manager.clear() == 1
    assert [t.status for t in manager.list()] == [TaskStatus.RUNNING]


def test_clear_endpoint(client, admin) -> None:
    assert client.delete("/admin/tasks?failed_only=true", headers=admin).json() == {"deleted": 0}
