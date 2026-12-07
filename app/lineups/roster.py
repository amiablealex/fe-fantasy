"""The pickable grid for one round.

Moved here from `app/styleguide/scoring_bridge.py` in Phase 4. It was fine
there while the proof screens were its only caller, but the lineup service is
production code and the styleguide blueprint is registered only when
`app.debug` is true — a production module importing from a debug-only package
is a dependency pointing the wrong way, and it would break the day the
styleguide is deleted.

`scoring_bridge` now imports these names from here, so nothing it does changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models.calendar import Season
from app.models.grid import Driver, SeatEntry, Team


def seat_entries(season: Season) -> list[SeatEntry]:
    stmt = (
        select(SeatEntry)
        .where(SeatEntry.season_id == season.id)
        .options(joinedload(SeatEntry.driver), joinedload(SeatEntry.team))
    )
    return list(db.session.scalars(stmt).unique())


def last_raced_round(seats: list[SeatEntry]) -> int:
    """The highest round any seat has raced, or 0 before the season starts."""
    return max(
        (r for seat in seats for r in (seat.participation_rounds or [])), default=0
    )


def latest_seats(seats: list[SeatEntry]) -> dict[Any, SeatEntry]:
    """Each driver's most recent seat: the one holding their latest round.

    A driver who has not raced yet has empty arrays everywhere; if the
    provider lists them under more than one team, the newest row wins. That is
    a guess, but a deterministic one, and the picker's rounds figure already
    says how little it rests on.
    """
    latest: dict[Any, SeatEntry] = {}
    for seat in seats:
        key = (max(seat.participation_rounds or [], default=0), seat.id or 0)
        held = latest.get(seat.driver_id)
        if held is None or key > (
            max(held.participation_rounds or [], default=0), held.id or 0
        ):
            latest[seat.driver_id] = seat
    return latest


@dataclass(frozen=True)
class Roster:
    """The pickable grid for one round.

    Which team a driver belongs to is a per-round question (SPEC.md §2): a
    mid-season switch produces two seat entries with disjoint round arrays, so
    the one-driver-per-team constraint is only correct when it is asked about a
    specific round. Season 12 contained no switches, so this path meets reality
    for the first time in Season 13.
    """

    team_of_driver: dict[Any, Any]
    drivers_by_team: dict[Any, list[Any]]
    drivers: dict[Any, Driver]
    teams: dict[Any, Team]
    rounds_participated: dict[Any, int]

    def team_for(self, driver_id: Any) -> Team | None:
        return self.teams.get(self.team_of_driver.get(driver_id))


def roster_for_round(
    season: Season, round_number: int, *, seats: list[SeatEntry] | None = None
) -> Roster:
    """The roster for one round.

    `seats` is an optimisation with a sharp edge, so it is explicit rather than
    cached. Which team a driver is on is a per-round question, but the seat rows
    it is answered from are not — a caller walking 21 rounds was running 21
    identical queries. Passing the list once collapses that to one.

    Deliberately not a memo on `g` or a module-level cache: those go stale
    against a sync running in the same app context, and the staleness would show
    up as a lineup validated against last week's grid. An argument the caller
    has to supply cannot outlive the loop it was fetched for.
    """
    team_of_driver: dict[Any, Any] = {}
    drivers_by_team: dict[Any, list[Any]] = {}
    drivers: dict[Any, Driver] = {}
    teams: dict[Any, Team] = {}
    rounds_participated: dict[Any, int] = {}

    seats = seat_entries(season) if seats is None else seats

    def place(seat: SeatEntry) -> None:
        team_of_driver[seat.driver_id] = seat.team_id
        drivers_by_team.setdefault(seat.team_id, []).append(seat.driver_id)

    for seat in seats:
        drivers[seat.driver_id] = seat.driver
        teams[seat.team_id] = seat.team
        rounds_participated[seat.driver_id] = seat.rounds_participated
        if seat.covers_round(round_number):
            place(seat)

    # `participationRounds` only records rounds already raced, so it cannot
    # answer for a round nobody has raced yet — which is every open weekend,
    # and every round before the season starts. Answered from it alone, the
    # roster for the round a lineup is being picked for was empty. Season 12
    # never showed this because it was backfilled after the finale, with every
    # array complete.
    #
    # So for a round beyond the last one raced, each driver sits in their most
    # recent seat. Raced rounds are untouched: there the arrays are the fact.
    if round_number > last_raced_round(seats):
        for seat in latest_seats(seats).values():
            place(seat)

    return Roster(
        team_of_driver=team_of_driver,
        drivers_by_team=drivers_by_team,
        drivers=drivers,
        teams=teams,
        rounds_participated=rounds_participated,
    )
