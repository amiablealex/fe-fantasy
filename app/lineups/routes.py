"""The lineup editor, and where the app opens.

Two routes. `/` has no page of its own for a signed-in player: it sends them to
whichever screen answers the question they opened the app with (see
`landing_url`). `/lineup` is the editor for the weekend that is open, and since
the UI refresh it also carries the facts the old front page did — when it
locks, what is left to spend, and whether the lineup is still the one carried
forward.

There is no meeting in either URL because there is no choice of meeting: only
the earliest unlocked weekend is editable (SPEC.md §2), so a
`/lineup/<sequence>` route would exist solely to reject five sequences out of
six.

**The draft lives in the query string.** `?d=4,9,12,17&t=3` is the whole editor
state, which means every constraint check and every transfer cost on screen
comes from `app/scoring/lineups.py` — the same module `service.commit`
enforces — rather than from a copy of the rules written in JavaScript that
drifts the first time a rule changes. The cost is a round trip per tap, which
HTMX makes invisible and which this app can afford at twenty drivers.
"""

from __future__ import annotations

from datetime import datetime

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from app import palette
from app.clock import now
from app.lineups import draft, service
from app.lineups.service import current_season
from app.scoring import lineups as rules

lineups_bp = Blueprint(
    "lineups", __name__, template_folder="../templates/lineups"
)


def countdown(target: datetime | None, moment: datetime) -> str:
    """How long until a deadline, in the largest unit that is still honest.

    Days until the last day, then hours, then minutes. A player three weeks out
    does not want to read 504 hours, and a player twenty minutes out must not
    read "today".
    """
    if target is None:
        return "TBC"
    remaining = target - moment
    seconds = int(remaining.total_seconds())
    if seconds <= 0:
        return "Locked"
    if seconds >= 172800:
        return f"{seconds // 86400} days"
    if seconds >= 7200:
        return f"{seconds // 3600} hours"
    if seconds >= 120:
        return f"{seconds // 60} min"
    return "Seconds"


def _ids(raw: str | None) -> list:
    if not raw:
        return []
    out = []
    for part in raw.split(","):
        try:
            out.append(int(part))
        except ValueError:
            continue
    return out


def _draft_from_request(state) -> tuple[list, int | None]:
    """The draft on screen: the query string, or the stored lineup to start from.

    An explicit empty `d=` is a real draft — it is what "clear everything"
    produces — so absence of the parameter, not its emptiness, means "open with
    what I already have".
    """
    if "d" not in request.args:
        start = state.starting_draft
        if start:
            return sorted(start.drivers), start.team_id
        return [], None
    raw_team = request.args.get("t")
    return _ids(request.args.get("d")), (
        int(raw_team) if raw_team and raw_team.isdigit() else None
    )


def landing_url(season, moment: datetime) -> str:
    """Where `/` sends a signed-in player.

    The app has no front page of its own. Each of the three tabs owns one
    question, and opening the app should land on whichever is the live one:

      a weekend in progress     its scores and results, on /weekend
      otherwise                 the editor, for the nearest unlocked weekend
      no season, or it is over  the leagues, which are the one thing that
                                still means something

    "In progress" is `service.live_meeting`, which has its own window. A
    redirect rather than rendering in place, so the URL, the lit tab and the
    back button all agree about where the reader is.
    """
    if season is None:
        return url_for("leagues.index")
    live = service.live_meeting(season, moment)
    if live is not None:
        return url_for("meetings.weekend", m=live.sequence)
    if service.open_meeting(season, moment) is not None:
        return url_for("lineups.edit")
    return url_for("leagues.index")


@lineups_bp.route("/")
def home():
    """The introduction when signed out; a redirect when signed in.

    The front page used to be a summary of the other three tabs — the live
    weekend's lineup, the next deadline, the bank and the standings — which
    meant every fact on it was also somewhere else, and during a race weekend
    it was about two weekends at once. Each fact now lives on the page that
    owns it, and `/` chooses the page.
    """
    if not current_user.is_authenticated:
        return render_template("lineups/home.html")
    return redirect(landing_url(current_season(), now()))


@lineups_bp.route("/lineup")
@login_required
def edit():
    season = current_season()
    ctx = {"palette": palette, "season": season, "meeting": None}
    if season is None:
        return render_template("lineups/edit.html", **ctx)

    meeting = service.open_meeting(season, now())
    ctx["meeting"] = meeting
    if meeting is None:
        # Either the season has not been synced or every deadline has passed.
        # Both are the same thing to a player: nothing to pick for.
        return render_template("lineups/edit.html", **ctx)

    state = service.lineup_state(current_user, meeting, now=now())
    draft_drivers, draft_team = _draft_from_request(state)

    problems, cost, _ = draft.draft_status(
        state.roster, draft_drivers, draft_team, state.baseline
    )
    diff = draft.transfer_diff(
        state.roster, state.baseline, draft_drivers, draft_team
    )

    # An unaffordable draft is a broken rule like any other, and reads in the
    # same place and the same voice as one.
    if not state.budget.allows(diff.cost):
        problems = problems + [
            f"This costs {diff.cost} transfers and you have "
            f"{state.budget.available}. Put one of your original picks back."
        ]

    filled = len(draft_drivers) + (1 if draft_team is not None else 0)

    # Two different questions, conflated until now.
    #
    # `diff` is measured against the *cost baseline* — the last snapshot from
    # an earlier meeting — because that is what a transfer is charged against
    # (§2). Whether there is anything worth saving is measured against what is
    # stored for *this* meeting.
    #
    # They differ exactly when a player has committed for this weekend and has
    # no earlier snapshot, which is every player's first-ever lineup. There the
    # baseline is None, the diff is empty forever, and the commit affordance
    # could never enable no matter what was changed.
    #
    # Compared slot by slot rather than by building a `Lineup`: an incomplete
    # or hand-edited draft must answer this question rather than raise.
    saved = state.snapshot.to_lineup() if state.snapshot else None
    dirty = saved is None or (
        set(draft_drivers) != set(saved.drivers) or draft_team != saved.team_id
    )

    # Which slots are unsaved. Measured against `starting_draft` — this
    # weekend's snapshot if there is one, otherwise the lineup carried
    # forward — which is deliberately not the cost baseline.
    #
    # §11 records the last time these two questions were conflated. They are
    # different again here: "what did this transfer cost" is measured against an
    # earlier weekend and stays true after committing, while "is there anything
    # to save" is measured against what is stored for *this* weekend and must
    # become false the moment it is. During grace nothing is charged, so the
    # second is the only question worth marking.
    # The same diff, against a different baseline.
    #
    # `diff` above answers "what does this cost", measured against the last
    # snapshot from an *earlier* meeting, and it stays true after committing —
    # a transfer made this weekend is still a transfer made this weekend.
    #
    # This one answers "what is unsaved", measured against `starting_draft`:
    # this weekend's snapshot if there is one, otherwise the lineup carried
    # forward. It resets the moment a commit lands, which is the whole point.
    #
    # §11 records two earlier occasions where these were conflated. One diff
    # object rather than a set of ids because the confirmation dialog needs the
    # out-and-in lists too, and deriving those twice from two baselines is how
    # the tags and the summary end up disagreeing.
    unsaved = draft.transfer_diff(
        state.roster, state.starting_draft, draft_drivers, draft_team
    )

    ctx.update(
        state=state,
        dirty=dirty,
        unsaved=unsaved,
        draft_drivers=draft_drivers,
        draft_team=draft_team,
        edit_drivers=[draft.slot_view(state.roster, d) for d in draft_drivers],
        edit_team=draft.team_slot_view(state.roster, draft_team),
        options=draft.picker_options(state.roster, draft_drivers, draft_team),
        problems=problems,
        diff=diff,
        cost=cost,
        filled=filled,
        complete=filled == rules.TOTAL_SLOTS,
        open_slot=request.args.get("open"),
        confirm=request.args.get("confirm") == "commit",
        mode="edit" if state.starting_draft else "empty",
        countdown=countdown(meeting.deadline_at, now()),
        live=service.live_meeting(season, now()),
        # Nothing committed for this weekend, but a lineup carried into it:
        # the condition SPEC.md §7 asks to be visible on first load.
        carried_from=(
            state.previous.meeting
            if state.snapshot is None and state.previous is not None else None
        ),
    )
    return render_template("lineups/edit.html", **ctx)


@lineups_bp.route("/lineup", methods=["POST"])
@login_required
def commit():
    """Write the draft, revalidating every rule on the way in.

    The draft arrives as form fields rather than being re-read from the query
    string, so what is stored is what the confirmation showed. `service.commit`
    checks the lock, the roster and the budget again regardless — the client is
    convenience, never authority.
    """
    season = current_season()
    meeting = service.open_meeting(season, now()) if season else None
    if meeting is None:
        flash("There is no weekend open for picks.", "error")
        return redirect(url_for("lineups.edit"))

    raw_team = request.form.get("t", "")
    try:
        lineup = rules.Lineup.of(
            _ids(request.form.get("d")),
            int(raw_team) if raw_team.isdigit() else None,
        )
    except rules.LineupError:
        flash("Pick four drivers and a team before saving.", "error")
        return redirect(url_for("lineups.edit"))

    try:
        service.commit(current_user, meeting, lineup, now=now())
    except service.CommitRefused as refusal:
        for problem in refusal.problems:
            flash(problem, "error")
        return redirect(url_for("lineups.edit"))

    flash(f"Lineup saved for {meeting.display_name}.", "success")
    return redirect(url_for("lineups.home"))
