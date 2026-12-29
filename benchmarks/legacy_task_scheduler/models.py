# Legacy Task Scheduler Models - Untyped Python 3.6 style

class Task:
    def __init__(self, task_id, name, priority=1, max_retries=2):
        self.task_id = task_id
        self.name = name
        self.priority = int(priority)
        self.max_retries = int(max_retries)
        self.attempts = 0
        self.status = "PENDING"
        self.last_error = None

    def to_dict(self):
        return {
            "task_id": self.task_id,
            "name": self.name,
            "priority": self.priority,
            "max_retries": self.max_retries,
            "attempts": self.attempts,
            "status": self.status,
            "last_error": self.last_error,
        }


class ExecutionResult:
    def __init__(self, task_id, status, attempts, error=None):
        self.task_id = task_id
        self.status = status
        self.attempts = int(attempts)
        self.error = error

    def to_dict(self):
        return {
            "task_id": self.task_id,
            "status": self.status,
            "attempts": self.attempts,
            "error": self.error,
        }

