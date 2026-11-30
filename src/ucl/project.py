"""Expected-points model for the coming gameweek.

Every number is explainable — no black box. For a player with a
next UCL fixture:

    expected points =
        appearance probability x 2
            (appearance point + 60-minute point, from how often the
             player starts)
      + expected goals x goal value for the position
      + expected assists x 3
      + clean-sheet probability x clean-sheet value for the position
      + goalkeepers: expected saves / 3

Expected goals/assists come from the player's per-90 rates in the UCL
this season, scaled by expected minutes and adjusted for the opponent
(how many goals they concede per game) and home/away. Clean-sheet
probability comes from the player's team defensive record against the
opponent's attack. All inputs and weights are documented here so the
numbers can be argued with.
"""

from .points import CLEAN_SHEET_POINTS, GOAL_POINTS

# UEFA Fantasy lists three players at a different position from the
# ESPN pool: Lamine Yamal, Raphinha and Désiré Doué are forwards in
# ESPN's data but midfielders in the UEFA Fantasy game (checked
# against the UEFA team page). The override is applied in
# rank_players so the pool, the CLI XI and the export all agree
# with the game — it fixes transfer suggestions and like-for-like
# checks for these three, and prices their goals at the midfielder
# rate (5 points).
UEFA_POSITION_OVERRIDES = {
    "Lamine Yamal": "M",
    "Raphinha": "M",
    "Désiré Doué": "M",
}


def _clamp(value, low, high):
    return max(low, min(high, value))


def appearance_probability(stats):
    """Probability the player features in the next game, from how
    often they start when they play."""
    apps = float(stats.get("appearances") or 0)
    starts = float(stats.get("starts") or 0)
    if apps == 0:
        return 0.15
    return _clamp(0.55 + 0.45 * (starts / apps), 0.15, 1.0)


def league_averages(store, league="uefa.champions"):
    """Average goals scored and conceded per game across the league,
    from the cached standings."""
    rows = store.standings(league)
    if not rows:
        return {"scored_per_game": 1.5, "conceded_per_game": 1.5}
    played = sum(r["played"] or 0 for r in rows)
    scored = sum(r["goals_for"] or 0 for r in rows)
    if played == 0:
        return {"scored_per_game": 1.5, "conceded_per_game": 1.5}
    avg = scored / played
    return {"scored_per_game": avg, "conceded_per_game": avg}


def team_defence(store, team_id, league="uefa.champions"):
    """A team's UCL defensive record: goals conceded per game and
    clean-sheet rate, from finished cached matches."""
    matches = store.matches_for_team(team_id, league=league, finished_only=True)
    if not matches:
        return {"conceded_per_game": 1.5, "clean_sheet_rate": 0.3}
    conceded = 0
    clean_sheets = 0
    for match in matches:
        if str(match["home_id"]) == str(team_id):
            conceded += match["away_score"] or 0
            if (match["away_score"] or 0) == 0:
                clean_sheets += 1
        else:
            conceded += match["home_score"] or 0
            if (match["home_score"] or 0) == 0:
                clean_sheets += 1
    return {
        "conceded_per_game": conceded / len(matches),
        "clean_sheet_rate": clean_sheets / len(matches),
    }


def team_attack(store, team_id, league="uefa.champions"):
    """A team's UCL attacking record: goals scored per game."""
    matches = store.matches_for_team(team_id, league=league, finished_only=True)
    if not matches:
        return {"scored_per_game": 1.5}
    scored = 0
    for match in matches:
        if str(match["home_id"]) == str(team_id):
            scored += match["home_score"] or 0
        else:
            scored += match["away_score"] or 0
    return {"scored_per_game": scored / len(matches)}


def next_fixture(store, team_id, league="uefa.champions"):
    """The team's next UCL fixture, or None if there is none."""
    upcoming = [
        m for m in store.matches_for_team(team_id, league=league)
        if m.get("state") != "post"
    ]
    if not upcoming:
        return None
    upcoming.sort(key=lambda m: m.get("date") or "")
    return upcoming[0]


def clean_sheet_probability(store, team_id, opponent_id, is_home=True):
    """Probability the team keeps a clean sheet against this
    opponent: own defensive record against the opponent's attack,
    blended towards the league-average rate. `is_home` is accepted
    for the interface but does not change the number — the current
    formula has no home/away term for clean sheets."""
    averages = league_averages(store)
    opp_attack = team_attack(store, opponent_id)
    own_defence = team_defence(store, team_id)
    attack_ratio = opp_attack["scored_per_game"] / max(
        averages["scored_per_game"], 0.1
    )
    cs_prob = _clamp(
        own_defence["clean_sheet_rate"] * (2.0 - attack_ratio) / 1.0,
        0.05,
        0.8,
    )
    # Blend towards the league-average clean-sheet rate so one good or
    # bad run does not dominate.
    return _clamp(0.5 * cs_prob + 0.5 * 0.3, 0.05, 0.8)


def expected_points(store, player, stats, fixture=None):
    """Expected UCL Fantasy points for the player's next fixture.
    Returns (total, breakdown) or (None, None) if the player has no
    next fixture. Pass a fixture to project for that fixture
    instead of the next one."""
    if fixture is None:
        fixture = next_fixture(store, player.get("team_id"))
    if fixture is None:
        return None, None
    position = (player.get("position") or "").upper()
    minutes = float(stats.get("minutes") or 0)
    apps = float(stats.get("appearances") or 0)

    prob = appearance_probability(stats)
    expected_minutes = 90.0 * prob

    if minutes >= 90:
        factor = 90.0 / minutes
        per90_goals = float(stats.get("goals") or 0) * factor
        per90_assists = float(stats.get("assists") or 0) * factor
        per90_saves = float(stats.get("saves") or 0) * factor
    else:
        per90_goals = per90_assists = per90_saves = 0.0

    if str(fixture["home_id"]) == str(player.get("team_id")):
        opponent_id = fixture["away_id"]
        home_factor = 1.1
        is_home = True
    else:
        opponent_id = fixture["home_id"]
        home_factor = 0.95
        is_home = False

    averages = league_averages(store)
    opp_defence = team_defence(store, opponent_id)

    # Opponent leakiness: a team conceding more than average is easier
    # to score against.
    opp_factor = _clamp(
        opp_defence["conceded_per_game"] / max(averages["conceded_per_game"], 0.1),
        0.7,
        1.3,
    )
    expected_goals = per90_goals * (expected_minutes / 90.0) * opp_factor * home_factor
    expected_assists = per90_assists * (expected_minutes / 90.0) * opp_factor * home_factor

    cs_prob = clean_sheet_probability(store, player.get("team_id"), opponent_id, is_home)
    expected_saves = per90_saves * (expected_minutes / 90.0)

    breakdown = {
        "appearance": round(prob * 2, 2),
        "goals": round(expected_goals * GOAL_POINTS.get(position, 4), 2),
        "assists": round(expected_assists * 3, 2),
        "clean sheet": round(
            cs_prob * CLEAN_SHEET_POINTS.get(position, 0), 2
        ),
    }
    if position == "G":
        breakdown["saves"] = round(expected_saves / 3, 2)
    total = round(sum(breakdown.values()), 2)
    breakdown["opponent"] = opponent_id
    breakdown["is_home"] = is_home
    breakdown["fixture_id"] = fixture["espn_id"]
    return total, breakdown


def rank_players(store, limit=20, fixture_by_team=None):
    """All players with a next UCL fixture, ranked by expected
    points for that fixture. Players from eliminated teams are
    excluded. Pass fixture_by_team ({team_id: fixture}) to project
    for a specific gameweek's fixtures instead of each team's next
    fixture. Returns a list of dicts.

    Injury rule: players recorded OUT are excluded entirely (they
    cannot score this gameweek). DOUBT players are kept but flagged
    ("injury_status": "DOUBT") so callers can show the doubt. When
    no injury data exists for a player, "injury_status" is None —
    never a claim that they are fit."""
    from .elimination import eliminated_teams
    from .scout import injury_flag

    out = eliminated_teams(store)
    ranked = []
    players = store.conn.execute("SELECT * FROM players").fetchall()
    for row in players:
        player = dict(row)
        override = UEFA_POSITION_OVERRIDES.get(player.get("name"))
        if override:
            player["position"] = override
        if str(player.get("team_id")) in out:
            continue
        flag = injury_flag(store, player["espn_id"])
        if flag is not None and flag["status"] == "OUT":
            continue
        stats = store.player_stats(player["espn_id"]) or {}
        if not stats.get("appearances"):
            continue
        if fixture_by_team is not None:
            fixture = fixture_by_team.get(str(player.get("team_id")))
            if fixture is None:
                continue
            total, breakdown = expected_points(store, player, stats, fixture=fixture)
        else:
            total, breakdown = expected_points(store, player, stats)
        if total is None:
            continue
        team = store.get_team(player.get("team_id"))
        fixture = store.get_match(breakdown["fixture_id"])
        ranked.append(
            {
                "player": player,
                "team_name": team["name"] if team else "?",
                "expected_points": total,
                "breakdown": breakdown,
                "fixture": fixture,
                "stats": stats,
                "injury_status": flag["status"] if flag else None,
                "injury_detail": flag["detail"] if flag else None,
            }
        )
    ranked.sort(key=lambda r: r["expected_points"], reverse=True)
    return ranked[:limit]
