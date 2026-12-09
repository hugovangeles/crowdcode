"""Background execution worker.

Drains the durable execution queue stored in the database: on startup it recovers tasks whose
runner died (process restart), then it repeatedly picks the next runnable task in scheduling
order and runs it. Claiming is atomic, so API-triggered runs and the worker never collide.
"""

from __future__ import annotations

import threading

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.logging import logger
from app.services.execution_engine import (
    WORKER_ID,
    TaskBusyError,
    next_runnable_tasks,
    recover_stale_tasks,
    run_execution_task,
)


class ExecutionWorker:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.worker_id = f"worker:{WORKER_ID}"
        self.last_error = ""
        self.processed = 0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="crowdcode-execution-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    def recover(self, startup: bool = False) -> int:
        db = SessionLocal()
        try:
            recovered = recover_stale_tasks(db, startup=startup)
            if recovered:
                logger.warning("Recovered stale execution tasks", extra={"extra": {"count": len(recovered)}})
            return len(recovered)
        finally:
            db.close()

    def run_once(self) -> bool:
        """Run at most one task. Returns True if a task was started."""
        db = SessionLocal()
        try:
            for task in next_runnable_tasks(db):
                previous = task.status
                try:
                    run_execution_task(db, task=task, actor_id=task.contributor_id, worker_id=self.worker_id)
                except TaskBusyError:
                    db.rollback()
                    continue
                except ValueError as exc:  # e.g. decision superseded: the engine already recorded why
                    db.commit()
                    logger.info("Worker skipped task", extra={"extra": {"task_id": str(task.id), "reason": str(exc)}})
                    continue
                if task.status == "Blocked" and previous == "Blocked":
                    db.rollback()  # still waiting; don't rewrite the row every poll
                    continue
                if task.status in {"Failed", "Requires Human Input"}:
                    try:
                        from app.services.agent_session import after_failed_ship

                        after_failed_ship(db, task)  # auto-merge: give the session back with the reason
                    except Exception:  # noqa: BLE001
                        logger.exception("Could not hand the session back after a failed run")
                db.commit()
                if task.status != "Blocked":
                    self.processed += 1
                    return True
            return False
        finally:
            db.close()

    def _loop(self) -> None:
        settings = get_settings()
        try:
            self.recover(startup=True)
        except Exception as exc:  # noqa: BLE001 - keep the API up even if recovery fails
            self.last_error = str(exc)
            logger.exception("Execution worker recovery failed")
        ticks = 0
        while not self._stop.is_set():
            try:
                did_work = self.run_once()
                ticks += 1
                if ticks % 100 == 0:
                    self.recover()
                self.last_error = ""
            except Exception as exc:  # noqa: BLE001 - never let the worker thread die silently
                did_work = False
                self.last_error = str(exc)
                logger.exception("Execution worker iteration failed")
            if not did_work:
                self._stop.wait(settings.worker_poll_seconds)


execution_worker = ExecutionWorker()
