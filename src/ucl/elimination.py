"""Elimination tracking.

UCL format (2026-27, 36-team league phase, 8 matches each):
- Ranks 1-8 go straight to the round of 16.
- Ranks 9-24 go to two-legged knockout play-offs.
- Ranks 25-36 are eliminated after Matchday 8 (no Europa League
  drop-down).
- Play-off, round-of-16, quarter-final and semi-final losers are
  eliminated at each step.

Before Matchday 8 is complete, nobody is out yet: ranks 25-36 are
shown as "in the elimination zone". Knocked-out teams and their
players are excluded from the stat checker, watch list and
projections.
"""

LEAGUE_PHASE_MATCHES = 8
LEAGUE_PHASE_TEAMS = 36
UCL = "uefa.champions"


def _number(value):
    """A finite count from a standings field, or None. A string
    rank crashed the zone checks, and a corrupt played count
    could complete the league phase on its own."""
    import math

    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def league_phase_complete(store):
    rows = store.standings(UCL)
    # A partial table is not a finished league phase: 25 rows
    # all on 8 played (11 teams missing from the cache)
    # eliminated the team ranked 25th on a feed gap.
    if len({str(row["espn_id"]) for row in rows}) < LEAGUE_PHASE_TEAMS:
        return False
    return all(
        (_number(row.get("played")) or 0) >= LEAGUE_PHASE_MATCHES
        for row in rows)


def _knockout_ties(store, team_id):
    """Completed knockout ties involving the team, grouped by round
    and opponent. Each tie is a list of finished matches."""
    matches = [
        m for m in store.matches_for_team(
            team_id, league=UCL, since=store.season_start(UCL))
        if m.get("round") and m["round"] != "League Phase"
        and m.get("state") == "post"
    ]
    # One row per leg: a duplicated first leg read as a
    # completed two-legged tie and eliminated the loser of a
    # single match on aggregate.
    seen = set()
    unique = []
    for match in matches:
        espn_id = match.get("espn_id")
        identity = (
            ("id", str(espn_id)) if espn_id
            else ("fixture", match.get("date"),
                  str(match.get("home_id")),
                  str(match.get("away_id"))))
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(match)
    matches = unique
    ties = {}
    for match in matches:
        pair = tuple(sorted([str(match["home_id"]), str(match["away_id"])]))
        key = (match["round"], pair)
        ties.setdefault(key, []).append(match)
    return ties


def _tie_loser(tie_matches, team_id):
    """If the tie is decided, return (loser_id, detail). A tie on
    aggregate is left undecided (penalties/extra time are not in
    the data), so the team stays active."""
    team_goals = 0
    opp_goals = 0
    opponent_id = None
    for match in tie_matches:
        if match.get("home_score") is None or match.get("away_score") is None:
            # A finished match with no score recorded is missing
            # data, not a 0-0: counting it as one decided ties
            # (and eliminated teams) on a feed gap.
            return None, None
        if str(match["home_id"]) == str(team_id):
            team_goals += match["home_score"] or 0
            opp_goals += match["away_score"] or 0
            opponent_id = match["away_id"]
        else:
            team_goals += match["away_score"] or 0
            opp_goals += match["home_score"] or 0
            opponent_id = match["home_id"]
    if team_goals < opp_goals:
        return str(team_id), f"lost the tie ({team_goals}-{opp_goals} on aggregate)"
    return None, None


def team_status(store, team_id):
    """Returns (status, detail) where status is 'active' or
    'eliminated'."""
    rows = {str(r["espn_id"]): r for r in store.standings(UCL)}
    row = rows.get(str(team_id))
    if row is None:
        return "active", "no standings data"
    rank = _number(row.get("rank"))
    if not league_phase_complete(store):
        # Mathematically eliminated: even winning every remaining
        # game cannot lift the team into the top 24, because at
        # least 24 teams already hold more points than this team
        # can reach. (Slovan, 0 pts with 2 games left and 28 teams
        # on 7+, is the live example.)
        remaining = max(
            0, LEAGUE_PHASE_MATCHES - (_number(row.get("played")) or 0))
        max_points = (_number(row.get("points")) or 0) + 3 * remaining
        ahead = sum(
            1 for r in rows.values()
            if str(r["espn_id"]) != str(team_id)
            and (_number(r.get("points")) or 0) > max_points
        )
        if ahead >= 24:
            return "eliminated", (
                f"cannot reach the top 24 (max {max_points} pts)"
            )
        if rank is not None and rank >= 25:
            return "active", "in the elimination zone"
        if rank is not None and rank <= 8:
            return "active", "round of 16 zone"
        return "active", "knockout play-off zone"
    if rank is not None and rank >= 25:
        return "eliminated", f"finished #{rank} in the league phase"
    for (round_name, _pair), tie_matches in _knockout_ties(store, team_id).items():
        if len(tie_matches) < 2 and "final" not in round_name.lower():
            continue  # one leg played: tie not decided yet
        loser, detail = _tie_loser(tie_matches, team_id)
        if loser == str(team_id):
            return "eliminated", f"{detail} in the {round_name}"
    return "active", "still in the competition"


def eliminated_teams(store):
    """Set of espn_ids of eliminated teams."""
    rows = store.standings(UCL)
    return {
        str(row["espn_id"])
        for row in rows
        if team_status(store, row["espn_id"])[0] == "eliminated"
    }


def zone_label(store, team_id):
    """Short label for the table: R16, PO, ZONE, OUT or ''."""
    status, detail = team_status(store, team_id)
    if status == "eliminated":
        return "OUT"
    if "elimination zone" in detail:
        return "ZONE"
    if "round of 16" in detail:
        return "R16"
    if "play-off" in detail:
        return "PO"
    return ""
