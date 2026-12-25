"""How the move stands, in one answer."""

from dataclasses import asdict, replace

from sqlalchemy.orm import Session, sessionmaker

from segue.api.shapes import FinalReport, LatestSongs, MoveInfo
from segue.models import Connection, Migration
from segue.worker.context import ACTIVE_STATES, Latest, WaitingFor


def move_info(
    sessions: sessionmaker[Session], waiting_for: WaitingFor | None, latest: Latest
) -> MoveInfo:
    """`waiting_for` and `latest` are what the worker says. After a pause it takes a moment to
    notice."""
    with sessions() as session:
        move = session.get_one(Migration, 1)
        account = session.get(Connection, "youtube")
    # Before the end, a report only counts what the final check has found so far.
    is_reported = move.state == "finished" and move.report is not None
    is_active = move.state in ACTIVE_STATES
    if move.cleaned_up_at is not None:
        latest = Latest()  # nothing of the move is left
    return MoveInfo(
        state=move.state,
        pause_reason=move.pause_reason,
        waiting_for=waiting_for if is_active else None,
        latest=LatestSongs.model_validate(
            asdict(latest if is_active else replace(latest, moving=None))
        ),
        account_name=account.account_name if account is not None else None,
        test_passed=move.test_passed,
        report=FinalReport.model_validate(move.report) if is_reported else None,
        finished_at=move.finished_at if is_reported else None,
        cleaned_up=move.cleaned_up_at is not None,
        restart_needed=move.restart_needed,
    )
