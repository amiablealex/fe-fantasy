"""The roster for a round nobody has raced yet.

`participationRounds` only grows as rounds are raced, so before the season and
on every open weekend it cannot say who drives for whom. These pin the fallback
to each driver's latest seat, and that raced rounds stay exactly as recorded.
No database: `roster_for_round` takes the seat rows as an argument.
"""
from __future__ import annotations

from app.lineups.roster import last_raced_round, latest_seats, roster_for_round
from app.models.grid import Driver, SeatEntry, Team


def _seat(seat_id, driver, team, rounds):
    return SeatEntry(
        id=seat_id, driver_id=driver.id, team_id=team.id, driver=driver, team=team,
        participation_rounds=list(rounds),
    )


def _grid():
    teams = [Team(id=i, provider_team_id=f"t{i}", name=f"Team {i}") for i in (1, 2)]
    drivers = [
        Driver(id=i, provider_driver_id=f"d{i}", last_name=f"Driver{i}", number=i)
        for i in (1, 2, 3, 4)
    ]
    return teams, drivers


def test_preseason_every_driver_is_placed_in_their_seat():
    teams, (d1, d2, d3, d4) = _grid()
    seats = [
        _seat(1, d1, teams[0], []), _seat(2, d2, teams[0], []),
        _seat(3, d3, teams[1], []), _seat(4, d4, teams[1], []),
    ]
    roster = roster_for_round(None, 1, seats=seats)

    assert roster.team_of_driver == {1: 1, 2: 1, 3: 2, 4: 2}
    assert sorted(roster.drivers_by_team) == [1, 2]


def test_the_open_round_follows_each_drivers_latest_seat():
    """Round 4 has not been raced. Driver 3 moved from team 2 to team 1 at
    round 3, so that is where round 4 should find him."""
    teams, (d1, d2, d3, d4) = _grid()
    seats = [
        _seat(1, d1, teams[0], [1, 2, 3]),
        _seat(2, d2, teams[0], [1, 2]),
        _seat(3, d3, teams[1], [1, 2]),
        _seat(4, d3, teams[0], [3]),
        _seat(5, d4, teams[1], [1, 2, 3]),
    ]
    roster = roster_for_round(None, 4, seats=seats)

    assert roster.team_of_driver[3] == 1
    assert roster.team_of_driver[2] == 1, "a driver who missed a round stays pickable"


def test_a_raced_round_is_read_from_participation_alone():
    teams, (d1, d2, d3, d4) = _grid()
    seats = [
        _seat(1, d1, teams[0], [1, 2, 3]),
        _seat(2, d2, teams[0], [1, 2]),
        _seat(3, d3, teams[1], [1, 2]),
        _seat(4, d3, teams[0], [3]),
        _seat(5, d4, teams[1], [1, 2, 3]),
    ]
    roster = roster_for_round(None, 3, seats=seats)

    assert 2 not in roster.team_of_driver, "did not race round 3"
    assert roster.team_of_driver[3] == 1
    assert sorted(roster.drivers_by_team[1]) == [1, 3]


def test_last_raced_round_is_zero_before_the_season():
    teams, (d1, *_rest) = _grid()
    assert last_raced_round([_seat(1, d1, teams[0], [])]) == 0
    assert last_raced_round([]) == 0


def test_two_unraced_seats_resolve_to_the_newest_row():
    teams, (d1, *_rest) = _grid()
    seats = [_seat(7, d1, teams[0], []), _seat(9, d1, teams[1], [])]
    assert latest_seats(seats)[1].id == 9
