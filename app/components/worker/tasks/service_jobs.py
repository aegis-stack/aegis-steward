"""Scheduled service jobs, run as worker tasks on the system queue.

The scheduler enqueues each job by its function's name; this is where the
worker learns those names. Both read ``app.core.schedule.service_jobs``,
so the two cannot drift apart.
"""

import functools
from typing import Any

from arq.worker import Function, func

from app.core.schedule import ServiceJob, service_jobs


def as_task(job: ServiceJob) -> Function:
    """The job's task (``ServiceJob.handed_to``) as an arq task under its
    timeout: the job itself, or, for a sweep, one of its items."""
    code, call = job.work

    @functools.wraps(code)
    async def run(ctx: dict[str, Any], *args: Any) -> Any:
        return await call(*args)

    return func(run, name=job.handed_to, timeout=job.timeout)


def service_job_tasks() -> list[Function]:
    """Every scheduled job's task, for ``WorkerSettings.functions``."""
    return [as_task(job) for job in service_jobs()]
