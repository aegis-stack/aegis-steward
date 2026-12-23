"""The system service's scheduled jobs (``app.core.schedule``). A backup
needs a database to copy and a scheduler to run it; the network owner file
needs only the scheduler."""

from app.components.backend.security.network_owner import refresh_job
from app.core.schedule import LONG_RUNNING, ServiceJob
from app.services.system.backup import backup_database_job
from app.services.system.offsite import offsite_backup_job
from app.services.system.supabase_twin import JOB as SUPABASE_TWIN
from app.services.system.supabase_twin import supabase_twin_job

JOBS: tuple[ServiceJob, ...] = (
    # Who owns a client's network: MaxMind updates the file twice a week.
    ServiceJob(
        refresh_job,
        "network_owner_refresh",
        "Network Owner File",
        {"trigger": "cron", "day_of_week": "wed", "hour": 3, "minute": 0},
        at_start=True,
    ),
    ServiceJob(
        backup_database_job,
        "database_backup",
        "Daily Database Backup",
        {"trigger": "cron", "hour": 2, "minute": 0},
        timeout=LONG_RUNNING,
    ),
    # After the backup it sends; does nothing until a repository is set.
    ServiceJob(
        offsite_backup_job,
        "offsite_backup",
        "Off-site Backup",
        {"trigger": "cron", "hour": 2, "minute": 30},
        timeout=LONG_RUNNING,
        server_only=True,
    ),
    # An outside Supabase project read into the twin; nothing until it is set.
    ServiceJob(
        supabase_twin_job,
        SUPABASE_TWIN,
        "Supabase Twin",
        {"trigger": "cron", "hour": 4, "minute": 0},
    ),
)
