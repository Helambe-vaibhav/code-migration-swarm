# Legacy Task Scheduler Service - Synchronous priority scheduling and retry logic
import time
from models import Task, ExecutionResult
import store


def create_task(task_id, name, priority=1, max_retries=2):
    if not task_id or not name:
        return {"success": False, "error": "Invalid task_id or name"}
    if priority < 1:
        return {"success": False, "error": "Priority must be >= 1"}
    if store.get_task(task_id) is not None:
        return {"success": False, "error": "Task already exists"}

    task = Task(task_id, name, priority, max_retries)
    store.save_task(task)
    return {"success": True, "task": task.to_dict()}


def get_next_task():
    pending = [t for t in store.list_tasks() if t.status == "PENDING"]
    if not pending:
        return None
    pending.sort(key=lambda t: (-t.priority, t.task_id))
    return pending[0].to_dict()


def complete_task(task_id):
    time.sleep(0.01)
    task = store.get_task(task_id)
    if task is None:
        return {"success": False, "error": "Task not found"}
    task.attempts += 1
    task.status = "COMPLETED"
    task.last_error = None
    store.save_task(task)
    result = ExecutionResult(task.task_id, task.status, task.attempts)
    return {"success": True, "result": result.to_dict()}


def fail_task(task_id, error_msg):
    task = store.get_task(task_id)
    if task is None:
        return {"success": False, "error": "Task not found"}
    task.attempts += 1
    task.last_error = error_msg
    if task.attempts >= task.max_retries:
        task.status = "FAILED"
    else:
        task.status = "PENDING"
    store.save_task(task)
    result = ExecutionResult(task.task_id, task.status, task.attempts, error_msg)
    return {"success": True, "result": result.to_dict()}


def get_stats():
    tasks = store.list_tasks()
    counts = {"PENDING": 0, "COMPLETED": 0, "FAILED": 0}
    for t in tasks:
        if t.status in counts:
            counts[t.status] += 1
    return {
        "total": len(tasks),
        "pending": counts["PENDING"],
        "completed": counts["COMPLETED"],
        "failed": counts["FAILED"],
    }

