from __future__ import annotations

import logging
from typing import Any

from .config import get_settings
from .probes import execute_probe
from .protection import retry_delay_minutes
from .repositories import (
    complete_job,
    get_account,
    get_probe,
    list_probes,
    record_probe_result,
    retry_or_fail_job,
    save_run_summary,
)

logger = logging.getLogger(__name__)


def process_job(job: dict[str, Any]) -> None:
    account = get_account(int(job["account_id"]))
    if not account or not account["is_active"]:
        retry_or_fail_job(int(job["id"]), error="Account not found or disabled", retry_delay_minutes=1)
        return

    job_type = str(job.get("job_type") or "keepalive")
    if job_type == "probe":
        probe_id = int(job.get("requested_probe_id") or 0)
        probe = get_probe(probe_id, int(account["id"]))
        if not probe or not probe["enabled"]:
            retry_or_fail_job(int(job["id"]), error="Probe not found or disabled", retry_delay_minutes=1)
            return
        outcome = execute_probe(account, probe)
        record_probe_result(account, probe, int(job["id"]), outcome)
        if outcome.ok:
            complete_job(int(job["id"]))
            return
        delay = retry_delay_minutes(int(job["attempt_count"]), base_minutes=get_settings().retry_base_minutes)
        state = retry_or_fail_job(int(job["id"]), error=outcome.error or outcome.failure_category, retry_delay_minutes=delay)
        logger.info("Probe job id=%s probe=%s status=%s", job["id"], probe_id, state)
        return

    probes = list_probes(int(account["id"]), enabled_only=True)
    if not probes:
        retry_or_fail_job(int(job["id"]), error="No enabled probes configured", retry_delay_minutes=30)
        return

    outcomes: list[tuple[dict[str, Any], Any]] = []
    for probe in probes:
        outcome = execute_probe(account, probe)
        record_probe_result(account, probe, int(job["id"]), outcome)
        outcomes.append((probe, outcome))

    save_run_summary(
        account_id=int(account["id"]),
        job_id=int(job["id"]),
        trigger_source=str(job["trigger_source"]),
        outcomes=outcomes,
    )

    required = [(probe, outcome) for probe, outcome in outcomes if bool(probe.get("required", True))]
    effective = required or outcomes
    success = bool(effective) and all(outcome.ok for _, outcome in effective)
    if success:
        complete_job(int(job["id"]))
        return

    first_failure = next((outcome for _, outcome in effective if not outcome.ok), None)
    message = first_failure.error if first_failure else "Required probe failed"
    delay = retry_delay_minutes(int(job["attempt_count"]), base_minutes=get_settings().retry_base_minutes)
    state = retry_or_fail_job(int(job["id"]), error=message or "Probe failure", retry_delay_minutes=delay)
    logger.info("Keepalive job id=%s moved to status=%s", job["id"], state)
