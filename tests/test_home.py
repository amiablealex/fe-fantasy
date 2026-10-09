"""Where the app opens, and the facts the old front page carried.

Since the UI refresh `/` has no page of its own for a signed-in player. It sends
them to the weekend in progress, the editor, or their leagues, and the rule that
decides is `live_meeting` with its window. There is no email in this game, so
the facts that would otherwise be reminders — the deadline, the bank, the
unchanged lineup — still have to be on the first screen a player sees, which is
now the editor.

Assertions are on status codes, redirect targets and hrefs rather than wording
wherever the claim allows it (SPEC.md §11).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest

from app.lineups import service
from app.lineups.routes import countdown


def _past(days: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def _future(days: float) -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=days)


@pytest.fixture()
def calendar(make_meeting):
    """Meeting 1 ran a month ago and meeting 2 is open: nothing is live."""
    return [
        make_meeting(1, deadline_at=_past(30)),
        make_meeting(2, deadline_at=_future(7.5)),
        make_meeting(3, deadline_at=_future(37)),
    ]


@pytest.fixture()
def race_weekend(make_meeting):
    """Meeting 1 locked yesterday and has not been scored: it is live."""
    return [
        make_meeting(1, deadline_at=_past(1), rounds=2),
        make_meeting(2, deadline_at=_future(13.5)),
    ]


@pytest.fixture()
def player(db, signed_in):
    user = signed_in(email="player@example.com", username="player")
    user.created_at = _past(90)
    db.session.commit()
    return user


def _seed(db, user, meeting, lineup, cost=0):
    from app.models.lineup import LineupSnapshot

    record = LineupSnapshot.build(
        user_id=user.id, season_id=meeting.season_id, meeting_id=meeting.id,
        lineup=lineup, transfer_cost=cost,
    )
    db.session.add(record)
    db.session.commit()
    return record


def _score(db, meeting, at, provisional=False, rounds=None):
    for r in meeting.rounds[:rounds]:
        r.scored_at = at
        r.scoring_provisional = provisional
    db.session.commit()


# -----------------------------------------------------------------------------
# The countdown
# -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hours,expected",
    [
        (-1, "Locked"),
        (0.5, "30 min"),
        (5, "5 hours"),
        (49, "2 days"),
        (504, "21 days"),
    ],
)
def test_countdown_picks_an_honest_unit(hours, expected):
    """A player three weeks out should not read 504 hours, and a player twenty
    minutes out must not read "today"."""
    moment = datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert countdown(moment + timedelta(hours=hours), moment) == expected


def test_countdown_without_a_deadline():
    moment = datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert countdown(None, moment) == "TBC"


# -----------------------------------------------------------------------------
# The live window
# -----------------------------------------------------------------------------

DEADLINE = datetime(2027, 2, 13, 11, 0, tzinfo=timezone.utc)


@pytest.fixture()
def jeddah(make_meeting):
    """A double-header with a fixed deadline, so the window is exact."""
    meeting = make_meeting(1, deadline_at=DEADLINE, rounds=2)
    make_meeting(2, deadline_at=DEADLINE + timedelta(days=14))
    return meeting


def test_nothing_is_live_before_the_first_deadline(season, jeddah):
    assert service.live_meeting(season, DEADLINE - timedelta(minutes=1)) is None


def test_a_weekend_is_live_from_its_deadline(season, jeddah):
    assert service.live_meeting(season, DEADLINE) == jeddah


def test_half_a_double_header_is_still_live(db, season, jeddah):
    _score(db, jeddah, DEADLINE + timedelta(hours=8), rounds=1)
    assert service.live_meeting(season, DEADLINE + timedelta(days=2)) == jeddah


def test_a_provisional_round_is_still_live(db, season, jeddah):
    _score(db, jeddah, DEADLINE + timedelta(hours=30), provisional=True)
    assert service.live_meeting(season, DEADLINE + timedelta(hours=31)) == jeddah


def test_it_stays_live_for_a_day_after_final_scoring(db, season, jeddah):
    """The Sunday-night visit lands on the final score."""
    finished = DEADLINE + timedelta(hours=30)
    _score(db, jeddah, finished)
    assert service.live_meeting(season, finished + timedelta(hours=23)) == jeddah
    assert service.live_meeting(season, finished + timedelta(hours=24)) is None


def test_an_unscored_weekend_stops_being_live_after_four_days(season, jeddah):
    """A provider that never delivers cannot hold everyone on one weekend."""
    assert service.live_meeting(
        season, DEADLINE + timedelta(days=4, minutes=-1)
    ) == jeddah
    assert service.live_meeting(season, DEADLINE + timedelta(days=4)) is None


def test_a_late_rescore_does_not_reopen_an_old_weekend(db, season, jeddah):
    """`scored_at` is the last write, so a correction a week later looks fresh.
    The cap is what keeps it closed."""
    later = DEADLINE + timedelta(days=7)
    _score(db, jeddah, later)
    assert service.live_meeting(season, later + timedelta(hours=1)) is None


# -----------------------------------------------------------------------------
# Where `/` lands
# -----------------------------------------------------------------------------


def test_signed_out_gets_a_landing_not_a_redirect(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Sign in" in response.data


def test_no_season_lands_on_leagues(client, player):
    response = client.get("/")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/leagues/")


def test_between_race_weekends_it_lands_on_the_editor(
    client, player, season, grid, calendar
):
    response = client.get("/")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/lineup")


def test_during_a_race_weekend_it_lands_on_that_weekend(
    client, player, season, grid, race_weekend
):
    response = client.get("/")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/weekend?m=1")


def test_after_the_last_deadline_it_lands_on_leagues(
    client, player, season, grid, make_meeting
):
    make_meeting(1, deadline_at=_past(40))
    make_meeting(2, deadline_at=_past(20))
    response = client.get("/")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/leagues/")


def test_the_weekends_tab_agrees_with_the_landing(
    db, client, player, season, grid, race_weekend
):
    """Nothing of meeting 1 is scored yet, so "latest scored" alone would not
    choose it. The tab must open where `/` does."""
    response = client.get("/weekend")
    assert response.status_code == 200
    assert b'href="/weekend?m=1&amp;menu=1' in response.data


# -----------------------------------------------------------------------------
# The two cross-links
# -----------------------------------------------------------------------------


def test_the_live_weekend_points_at_the_next_deadline(
    client, player, season, grid, race_weekend
):
    response = client.get("/weekend?m=1")
    assert b'class="notice"' in response.data
    assert b"City 2" in response.data


def test_a_finished_weekend_does_not(client, player, season, grid, calendar):
    response = client.get("/weekend?m=1")
    assert b'class="notice"' not in response.data


def test_the_editor_links_back_to_the_live_weekend(
    client, player, season, grid, race_weekend
):
    response = client.get("/lineup")
    assert b'href="/weekend?m=1"' in response.data


def test_the_editor_has_no_such_link_between_weekends(
    client, player, season, grid, calendar
):
    response = client.get("/lineup")
    assert b'href="/weekend?m=1"' not in response.data


# -----------------------------------------------------------------------------
# The facts, now on the editor
# -----------------------------------------------------------------------------


def test_the_editor_names_the_deadline(client, player, season, grid, calendar):
    """The number is the figure and the unit a label beside it."""
    response = client.get("/lineup")
    assert b"City 2" in response.data
    assert re.search(rb'verdict__figure[^>]*>7</span>\s*<span class="verdict__unit">days',
                     response.data)


def test_the_bank_is_on_the_editor(db, client, player, season, grid, calendar):
    """Meeting 1 is the grace weekend, so meeting 2 opens holding one."""
    _seed(db, player, calendar[0], grid.lineup())
    assert service.transfer_budget(player, calendar[1]).available == 1
    response = client.get("/lineup")
    assert b'class="budget' in response.data


def test_grace_says_free_rather_than_a_number(
    db, client, signed_in, season, grid, make_meeting
):
    """A player whose first deadline has not passed has no budget to show."""
    make_meeting(1, deadline_at=_future(7))
    user = signed_in(email="new@example.com", username="new")
    user.created_at = _past(1)
    db.session.commit()

    response = client.get("/lineup")
    assert b'class="budget' not in response.data
    assert b'class="notice"' in response.data


def test_a_carried_lineup_says_so_on_the_editor(
    db, client, player, season, grid, calendar
):
    _seed(db, player, calendar[0], grid.lineup())
    response = client.get("/lineup")
    assert b'class="note"' in response.data
    assert b"City 1" in response.data


def test_a_carried_lineup_is_not_unsaved_changes(
    db, client, player, season, grid, calendar
):
    """Nothing is stored for meeting 2, but nothing has been touched either.
    The carried lineup scores as it stands, so a caution bar would be false."""
    _seed(db, player, calendar[0], grid.lineup())
    response = client.get("/lineup")
    assert b"problem--caution" not in response.data


def test_the_note_goes_once_the_open_weekend_is_committed(
    db, client, player, season, grid, calendar
):
    _seed(db, player, calendar[0], grid.lineup())
    _seed(db, player, calendar[1], grid.lineup(driver_teams=(0, 1, 2, 5)), cost=1)
    response = client.get("/lineup")
    assert b'class="note"' not in response.data


def test_an_unpublished_deadline_is_not_a_countdown(
    client, player, season, grid, make_meeting
):
    """"Locks in TBC" is not a sentence."""
    make_meeting(1, deadline_at=None)
    for url in ("/lineup", "/weekend?m=1"):
        response = client.get(url)
        assert response.status_code == 200
        assert b"Locks in" not in response.data
        assert b"TBC" in response.data


def test_a_carried_lineup_offers_a_save_not_transfers(
    db, client, player, season, grid, calendar
):
    """Nothing has changed, so there is nothing to reset and nothing to spend."""
    _seed(db, player, calendar[0], grid.lineup())
    response = client.get("/lineup")
    assert b"actions__reset" not in response.data
    assert b"confirm=commit" in response.data
