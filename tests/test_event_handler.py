"""Tests of the event handler with synthetic log records.

They cover messages of executors that the test workflows cannot produce.
"""

import io
import logging
import time

import pytest
from rich.console import Console
from rich.live import Live
from rich.progress import Progress
from snakemake_interface_logger_plugins.common import LogEvent

from snakemake_logger_plugin_rich.estimates import RuleEstimate, TotalEstimate
from snakemake_logger_plugin_rich.event_handler import EventHandler


def make_handler(verbose: bool) -> tuple[EventHandler, io.StringIO]:
    out = io.StringIO()
    console = Console(file=out, width=200, force_terminal=False, color_system=None)
    progress = Progress(console=console, disable=True)
    live = Live(console=console, transient=True)
    return EventHandler(console, progress, live, verbose=verbose), out


def record(message: str, **attributes) -> logging.LogRecord:
    rec = logging.LogRecord("snakemake", logging.INFO, __file__, 0, message, (), None)
    for name, value in attributes.items():
        setattr(rec, name, value)
    return rec


SUBMITTED = (
    "Job 7 has been submitted with SLURM jobid 123456 "
    "(log: .snakemake/slurm_logs/rule_align/sample_a/123456.log)."
)


@pytest.mark.parametrize("verbose", [False, True])
def test_slurm_submission_is_kept_for_the_failure_report(verbose):
    """The submission line is shown only with --verbose; a failed job names its SLURM job."""
    handler, out = make_handler(verbose)
    handler.handle(
        record(
            "",
            event=LogEvent.JOB_INFO,
            jobid=7,
            rule_name="align",
            wildcards={"sample": "a"},
            log=[],
        )
    )
    handler.handle(record(SUBMITTED))
    before_error = out.getvalue()
    assert ("Submitted align (id: 7) SLURM job: 123456" in before_error) == verbose
    assert "has been submitted" not in before_error

    handler.handle(record("", event=LogEvent.JOB_ERROR, jobid=7))
    handler.close()
    failure = out.getvalue()[len(before_error) :]
    assert "Failed align (id: 7)" in failure
    assert (
        "SLURM job: 123456 (log: .snakemake/slurm_logs/rule_align/sample_a/123456.log)"
        in failure
    )


def test_finished_jobs_feed_the_remaining_time_estimates():
    handler, _ = make_handler(verbose=False)
    handler.handle(
        record(
            "",
            event=LogEvent.RUN_INFO,
            stats={"align": 2, "total": 2},
        )
    )
    handler.handle(
        record("", event=LogEvent.JOB_INFO, jobid=1, rule_name="align", log=[])
    )
    handler.handle(record("", event=LogEvent.JOB_FINISHED, job_id=1))
    handler.close()

    align = handler.estimates["align"]
    assert isinstance(align, RuleEstimate)
    assert align.total == 2 and align.finished == 1
    assert align.average is not None and align.average >= 0
    total = handler.estimates["Total Progress"]
    assert isinstance(total, TotalEstimate)
    seconds, incomplete = total.remaining(time.monotonic())
    assert seconds is not None and not incomplete


def test_an_interrupted_run_is_marked():
    """Ctrl+C stops the spinners, keeps the bars and closes with an interrupted rule."""
    handler, out = make_handler(verbose=False)
    handler.handle(record("", event=LogEvent.RUN_INFO, stats={"align": 2, "total": 2}))
    handler.handle(
        record("", event=LogEvent.JOB_INFO, jobid=1, rule_name="align", log=[])
    )
    handler.handle(
        record("Terminating processes on user request, this might take some time.")
    )
    assert handler.interrupted
    assert all(task.fields["interrupted"] for task in handler.progress.tasks)
    assert handler.progress_display.live_display.transient is False

    handler.handle(record("Complete log(s): .snakemake/log/run.log"))
    handler.close()
    output = out.getvalue()
    assert "Interrupted" in output
    assert "Terminating processes on user request" in output
    assert "Workflow interrupted" in output
    assert "Workflow Finished" not in output
