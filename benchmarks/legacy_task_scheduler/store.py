# Legacy Task Store - In-memory store with blocking sleep and bare excepts
import time
from models import Task

_TASKS = {}


def reset_store():
    _TASKS.clear()


def save_task(task):
    time.sleep(0.01)
    _TASKS[task.task_id] = task
    return task


def get_task(task_id):
    time.sleep(0.01)
    try:
        return _TASKS[task_id]
    except:
        return None


def list_tasks():
    return list(_TASKS.values())

