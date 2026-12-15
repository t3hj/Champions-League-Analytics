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
    """Probability the player features in the next game.

    Starts/appearances alone flatters players who only appear when
    selected: a player with 2 starts in 2 appearances after missing
    four matchdays is not a certain starter. Minutes per appearance
    and the appearance count itself therefore both count, with the
    estimate shrunk towards 0.5 until there is a real sample.
    """
    apps = float(stats.get("appearances") or 0)
    starts = float(stats.get("starts") or 0)
    minutes = float(stats.get("minutes") or 0)
    if apps == 0:
        return 0.15
    start_rate = starts / apps
    minutes_rate = _clamp((minutes / apps) / 90.0, 0.0, 1.0)
    raw = 0.35 + 0.40 * start_rate + 0.25 * minutes_rate
    weight = apps / (apps + 2.0)  # shrink small samples to 0.5
    return _clamp(weight * raw + (1 - weight) * 0.5, 0.15, 0.98)


# Positional per-90 priors used to shrink small samples. Six
# matchdays is a tiny sample: 3 assists in 180 minutes is not a
# 1.5-assists-per-90 player. Rates are pulled towards a typical
# starter at the position with the weight of PRIOR_90S full games,
# so proven output over 450+ minutes still dominates.
PRIOR_90S = 4.0
POSITION_PRIORS = {
    "G": {"goals": 0.0, "assists": 0.02, "saves": 3.0},
    "D": {"goals": 0.08, "assists": 0.10, "saves": 0.0},
    "M": {"goals": 0.22, "assists": 0.20, "saves": 0.0},
    "F": {"goals": 0.42, "assists": 0.20, "saves": 0.0},
}


def shrunk_per90(total, minutes, position, key):
    """Per-90 rate shrunk towards the positional prior."""
    prior = POSITION_PRIORS.get(position, POSITION_PRIORS["M"])[key]
    nineties = max(float(minutes or 0), 0.0) / 90.0
    return (float(total or 0) + prior * PRIOR_90S) / (nineties + PRIOR_90S)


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
    matches = store.matches_for_team(team_id, league=league, finished_only=True, since=store.season_start(league))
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
    matches = store.matches_for_team(team_id, league=league, finished_only=True, since=store.season_start(league))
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
    # bad run does not dominate, then apply a modest home edge.
    blended = 0.5 * cs_prob + 0.5 * 0.3
    return _clamp(blended * (1.12 if is_home else 0.90), 0.05, 0.8)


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
    # Expected minutes from the player's own minutes per appearance
    # (a 20-minute substitute does not become a 90-minute player),
    # scaled by the chance of featuring at all.
    minutes_per_app = (minutes / apps) if apps else 0.0
    expected_minutes = _clamp(prob * max(minutes_per_app, 15.0), 0.0, 90.0)
    # Probability of reaching 60 minutes (the second appearance
    # point): starters who usually last the hour, not every player
    # who features.
    starts = float(stats.get("starts") or 0)
    prob_60 = prob * _clamp(minutes_per_app / 75.0, 0.0, 1.0) if apps else 0.0
    if starts and apps and starts / apps >= 0.8 and minutes_per_app >= 70:
        prob_60 = max(prob_60, prob * 0.9)

    per90_goals = shrunk_per90(stats.get("goals"), minutes, position, "goals")
    per90_assists = shrunk_per90(stats.get("assists"), minutes, position, "assists")
    per90_saves = shrunk_per90(stats.get("saves"), minutes, position, "saves")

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
    # A clean sheet needs 60 minutes on the pitch, so weight it by
    # the chance of reaching the hour, not by featuring at all.
    cs_prob = cs_prob * _clamp(prob_60 / max(prob, 0.01), 0.0, 1.0) * prob
    expected_saves = per90_saves * (expected_minutes / 90.0)

    breakdown = {
        "appearance": round(prob + prob_60, 2),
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
    from .scout import discipline, injury_flag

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
        if flag is not None and flag["status"] in ("OUT", "SUSPENDED"):
            continue
        if discipline(store, player["espn_id"]).get("suspended"):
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
        if flag is not None and flag["status"] == "DOUBT":
            # A doubt is not a certain starter: discount the whole
            # projection rather than ranking them at full value.
            total = round(total * 0.8, 2)
            breakdown = {
                k: (round(v * 0.8, 2) if isinstance(v, (int, float)) else v)
                for k, v in breakdown.items()
            }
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
                "discipline": discipline(store, player["espn_id"]),
                "injury_status": flag["status"] if flag else None,
                "injury_detail": flag["detail"] if flag else None,
            }
        )
    ranked.sort(key=lambda r: r["expected_points"], reverse=True)
    return ranked[:limit]
