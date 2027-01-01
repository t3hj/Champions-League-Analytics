"""Expected-points model for the coming gameweek.

Every number is explainable — no black box. For a player with a
next UCL fixture:

    expected points =
        appearance probability + 60-minute probability
            (one point for featuring, one for reaching 60 minutes,
             from how often the player starts)
      + expected goals x goal value for the position
      + expected assists x 3
      + clean-sheet probability x clean-sheet value for the position
      + E[floor(recoveries / 3)] (every 3 recoveries scores 1;
        the game's floor is modelled, not divided away)
      - expected yellow cards
      - 3 x expected red cards
      + goalkeepers: E[floor(saves / 3)]
      - goalkeepers/defenders: E[floor(goals conceded / 2)]

Recoveries are not a rounding term: a typical midfielder makes
about 4-5 a game, worth roughly 1.5 points, so leaving them out
systematically flattered forwards over midfielders and defenders.

The floored terms (recoveries, saves, goals conceded) are
priced conditional on featuring, then weighted by the
appearance probability. Pricing them at the unconditional
expected minutes instead treated a player who either plays 90
minutes or not at all as a certain 45-minute player: at 6
recoveries per 90 and a 50% appearance chance the floor term
read 0.67 points where the mixture is worth 0.83, and the
goals-conceded deduction was understated the same way. The
floor is nonlinear, so the average of the two worlds is not
the world of the average.

Expected goals/assists come from the player's per-90 rates in the UCL
this season, scaled by expected minutes and adjusted for the opponent
(how many goals they concede per game) and home/away. Clean-sheet
probability comes from the player's team defensive record against the
opponent's attack. All inputs and weights are documented here so the
numbers can be argued with.
"""

import math

from .models import canonical_id, fixture_key, instant
from .points import CLEAN_SHEET_POINTS, GOAL_POINTS, expected_floor_points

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


def uefa_position(player):
    """The player's position in the UEFA Fantasy game, which is
    not always ESPN's. Every surface that prices goals, clean
    sheets or like-for-like swaps must use this, not the raw
    ESPN position: the CLI player report used the raw one, so
    Yamal's goals were priced as a forward's (4) there and a
    midfielder's (5) in the projections."""
    if player is None:
        return None
    if not isinstance(player, dict):
        player = dict(player)  # sqlite3.Row from the export
    # Name variants are the same footballer: "lamine yamal",
    # "Desire Doue" (accents dropped by a feed) and a trailing
    # space all missed the override and priced his goals as
    # a forward's on the surfaces that handed the name in.
    import unicodedata

    def _name_key(value):
        if not isinstance(value, str):
            return ""
        plain = "".join(
            char for char in unicodedata.normalize("NFKD", value)
            if not unicodedata.combining(char))
        return " ".join(plain.split()).casefold()

    override = {
        _name_key(name): position
        for name, position in UEFA_POSITION_OVERRIDES.items()
    }.get(_name_key(player.get("name")))
    if override:
        return override
    raw = player.get("position")
    position = raw.strip().upper() if isinstance(raw, str) else ""
    # "GK"/"DEF" priced as no position at all: no clean-sheet
    # or goal value, on a player the feed had labelled fine.
    # ST is a forward in the squad rules; reading it
    # as no position here dropped him from the XI. The
    # detailed spellings (CB, CDM, Striker, ...) are the
    # same positions the squad rules now read; winger
    # stays unknown, as UEFA classifies wingers either
    # way per player.
    return {"G": "G", "GK": "G", "GOALKEEPER": "G",
            "GOAL KEEPER": "G",
            "D": "D", "DEF": "D", "DEFENDER": "D", "CB": "D",
            "LB": "D", "RB": "D", "LWB": "D", "RWB": "D",
            "CENTRE-BACK": "D", "CENTRE BACK": "D",
            "CENTER-BACK": "D", "CENTER BACK": "D",
            "FULL-BACK": "D", "FULL BACK": "D",
            "WING-BACK": "D", "WING BACK": "D",
            "M": "M", "MID": "M", "MIDFIELDER": "M",
            "CDM": "M", "DM": "M", "CM": "M", "CAM": "M",
            "AM": "M", "LM": "M", "RM": "M",
            "DEFENSIVE MIDFIELDER": "M",
            "ATTACKING MIDFIELDER": "M",
            "CENTRAL MIDFIELDER": "M",
            "F": "F", "FWD": "F", "FORWARD": "F",
            "ST": "F", "CF": "F", "SS": "F", "STRIKER": "F",
            "CENTRE FORWARD": "F", "CENTRE-FORWARD": "F",
            "CENTER FORWARD": "F",
            "SECOND STRIKER": "F"}.get(position)


def _clamp(value, low, high):
    return max(low, min(high, value))


def _count(value):
    """A finite, non-negative count from a stats field. Negative
    or non-finite feed values crashed appearance_probability
    (apps=-2 divided by zero) or priced negative goals."""
    if isinstance(value, bool):
        return 0.0
    try:
        number = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return number if math.isfinite(number) and number > 0 else 0.0


def _whole_count(value):
    """A whole event count, or zero. 2.9 goals is corrupt data,
    not a rate: it priced a forward at 0.92 goals per 90 here
    while the points engine and every display surface already
    read the same field as no count at all. Minutes are not an
    event count and keep using _count."""
    number = _count(value)
    return number if number.is_integer() else 0.0



def appearance_probability(stats):
    """Probability the player features in the next game.

    Starts/appearances alone flatters players who only appear when
    selected: a player with 2 starts in 2 appearances after missing
    four matchdays is not a certain starter. Minutes per appearance
    and the appearance count itself therefore both count, with the
    estimate shrunk towards 0.5 until there is a real sample.
    """
    apps = _whole_count(stats.get("appearances"))
    starts = min(_whole_count(stats.get("starts")), apps)
    minutes = _count(stats.get("minutes"))
    if apps == 0:
        return 0.15
    start_rate = starts / apps
    minutes_rate = _clamp((minutes / apps) / 90.0, 0.0, 1.0)
    raw = 0.35 + 0.40 * start_rate + 0.25 * minutes_rate
    weight = apps / (apps + 2.0)  # shrink small samples to 0.5
    return _clamp(weight * raw + (1 - weight) * 0.5, 0.15, 0.98)


def participation_profile(store, player, stats, team_matches=None,
                          starts_by_match=None, roster_counts=None):
    """How much the player actually plays, from team context.

    Season appearances alone flatter a player who started every
    game he featured in but featured in only half his team's
    games (Phil Foden after MD6: 3 starts, 3 appearances, 229
    minutes — but Manchester City had played 6, and he was an
    unused-looking bench option in the last two). The estimate
    therefore uses shares of *team* games and the last three team
    games' starter/bench records:

    - start probability blends the season start share with the
      last-3 start share (shrunk towards the season share);
    - appearance probability adds the player's substitute-
      appearance rate on top of the start probability — a player
      whose appearances all came as starts gets no credit for
      bench games he did not come on in;
    - expected minutes blends minutes per team game with the
      start/appearance probabilities, so missed games count as
      the zeroes they were.

    Roster records are only trusted for a match whose cached
    roster looks complete (>= 34 records — both squads; one
    squad alone is 23, and at the old 22 bar a one-team roster
    read every absent opponent as benched); a player with no
    usable records falls back to season shares alone, and with
    no team context at all to appearance_probability().
    """
    apps = _whole_count(stats.get("appearances"))
    starts = min(_whole_count(stats.get("starts")), apps)
    minutes = _count(stats.get("minutes"))
    if team_matches is None:
        team_matches = store.matches_for_team(
            player.get("team_id"), league="uefa.champions",
            finished_only=True, since=store.season_start(),
        )
    team_matches = _unique_team_matches(
        team_matches, player.get("team_id"))
    team_games = len(team_matches)
    if not team_games or not apps:
        prob = appearance_probability(stats)
        minutes_per_app = (minutes / apps) if apps else 0.0
        return {
            "team_games": team_games,
            "appearances": int(apps),
            "starts": int(starts),
            "minutes": int(minutes),
            "recent_starts": None,
            "recent_games": 0,
            "start_probability": round(prob, 3),
            "appearance_probability": round(prob, 3),
            "expected_minutes": round(
                _clamp(prob * max(minutes_per_app, 15.0), 0.0, 90.0), 1),
            "prob_60": round(
                prob * _clamp(minutes_per_app / 75.0, 0.0, 1.0), 3),
        }
    if starts_by_match is None:
        starts_by_match = {
            row["match_id"]: bool(row["starter"])
            for row in store.player_starts(player.get("espn_id"))
        }
    if roster_counts is None:
        roster_counts = {
            row[0]: row[1]
            for row in store.conn.execute(
                "SELECT match_id, COUNT(*) FROM player_match_starts "
                "GROUP BY match_id"
            )
        }
    recent = sorted(
        team_matches, key=lambda m: m.get("date") or "", reverse=True
    )[:3]
    known_recent = [
        m for m in recent
        if roster_counts.get(canonical_id(m["espn_id"]), 0) >= 34
        or canonical_id(m["espn_id"]) in starts_by_match
    ]
    # No usable roster record at all for a player who has played
    # means the summaries were never fetched for him — do not
    # read absence as being dropped.
    if not any(canonical_id(m["espn_id"]) in starts_by_match
               for m in team_matches):
        known_recent = []
    recent_starts = sum(
        1 for m in known_recent
        if starts_by_match.get(canonical_id(m["espn_id"]))
    )
    season_start_share = _clamp(starts / team_games, 0.0, 1.0)
    if known_recent:
        recent_share = (
            (recent_starts + 2.0 * season_start_share)
            / (len(known_recent) + 2.0)
        )
        start_prob = 0.55 * recent_share + 0.45 * season_start_share
    else:
        start_prob = season_start_share
    # Shrink towards a fringe-player prior until the team has a
    # real sample of games; a certain starter stays near-certain.
    weight = team_games / (team_games + 1.0)
    start_prob = _clamp(
        weight * start_prob + (1 - weight) * 0.35, 0.03, 0.97)
    sub_rate = _clamp((apps - starts) / team_games, 0.0, 1.0)
    appearance_prob = _clamp(
        start_prob + (1.0 - start_prob) * sub_rate, 0.05, 0.98)
    minutes_per_team_game = minutes / team_games
    minutes_per_app = minutes / apps
    typical_start = _clamp(minutes_per_app, 45.0, 85.0)
    typical_sub = _clamp(minutes_per_app, 10.0, 35.0)
    modelled = (
        start_prob * typical_start
        + max(appearance_prob - start_prob, 0.0) * typical_sub
    )
    expected_minutes = _clamp(
        0.5 * minutes_per_team_game + 0.5 * modelled, 0.0, 90.0)
    prob_60 = _clamp(
        start_prob * _clamp(typical_start / 80.0, 0.0, 1.0),
        0.0, appearance_prob)
    return {
        "team_games": team_games,
        "appearances": int(apps),
        "starts": int(starts),
        "minutes": int(minutes),
        "recent_starts": recent_starts if known_recent else None,
        "recent_games": len(known_recent),
        "start_probability": round(start_prob, 3),
        "appearance_probability": round(appearance_prob, 3),
        "expected_minutes": round(expected_minutes, 1),
        "prob_60": round(prob_60, 3),
    }


# Positional per-90 priors used to shrink small samples. Six
# matchdays is a tiny sample: 3 assists in 180 minutes is not a
# 1.5-assists-per-90 player. Rates are pulled towards a typical
# starter at the position with the weight of PRIOR_90S full games,
# so proven output over 450+ minutes still dominates.
PRIOR_90S = 4.0
# Recovery, yellow-card and red-card priors are the per-90 means
# for players with 270+ UCL minutes in the cached data (Dec 2026:
# reds per 90 were G 0.000, D 0.010, M 0.003, F 0.009).
POSITION_PRIORS = {
    "G": {"goals": 0.0, "assists": 0.02, "saves": 3.0,
          "recoveries": 7.5, "yellow_cards": 0.02, "red_cards": 0.0},
    "D": {"goals": 0.08, "assists": 0.10, "saves": 0.0,
          "recoveries": 4.2, "yellow_cards": 0.18, "red_cards": 0.01},
    "M": {"goals": 0.22, "assists": 0.20, "saves": 0.0,
          "recoveries": 4.7, "yellow_cards": 0.19, "red_cards": 0.003},
    "F": {"goals": 0.42, "assists": 0.20, "saves": 0.0,
          "recoveries": 3.3, "yellow_cards": 0.12, "red_cards": 0.009},
}


# Plausible per-90 ceilings. Shrinkage alone does not tame a
# corrupt total: 99 goals in 90 minutes shrank to a 20-per-90
# forward and named him captain of every XI, and 99 yellows
# priced a -20 card term. The caps sit far above real rates
# (the best forwards sustain about a goal a game), so only
# feed glitches are trimmed.
RATE_CAPS = {"goals": 2.0, "assists": 2.0, "saves": 15.0,
             "recoveries": 25.0, "yellow_cards": 2.0,
             "red_cards": 1.0}


def shrunk_per90(total, minutes, position, key):
    """Per-90 rate shrunk towards the positional prior."""
    prior = POSITION_PRIORS.get(position, POSITION_PRIORS["M"])[key]
    nineties = _count(minutes) / 90.0
    rate = (_whole_count(total) + prior * PRIOR_90S) / (nineties + PRIOR_90S)
    return min(rate, RATE_CAPS.get(key, rate))


def league_averages(store, league="uefa.champions", cache=None):
    """Average goals scored and conceded per game across the league,
    from the cached standings. Pass a cache dict to reuse the
    result across one ranking run (the standings do not change
    mid-run); without one every call re-queries."""
    if cache is not None and ("league", league) in cache:
        return cache[("league", league)]
    result = _league_averages(store, league)
    if cache is not None:
        cache[("league", league)] = result
    return result


def _league_averages(store, league):
    rows = store.standings(league)
    if not rows:
        return {"scored_per_game": 1.5, "conceded_per_game": 1.5}
    # Whole counts only: 2.5 played and 5 goals averaged to a
    # plausible-looking 2.0 a game from a table no match made.
    played = sum(_whole_count(r.get("played")) for r in rows)
    scored = sum(_whole_count(r.get("goals_for")) for r in rows)
    if played == 0 or scored == 0:
        # Corrupt standings (negative goals, no goals at all)
        # priced every clean sheet at the clamp and every
        # opponent factor at its ceiling.
        return {"scored_per_game": 1.5, "conceded_per_game": 1.5}
    avg = scored / played
    if not 0.5 <= avg <= 3.0:
        # Implausible as goals per team per game (a corrupt
        # played or goals total): at 0.0045 every clean-sheet
        # probability clamped to the floor, at 1000 to the
        # ceiling, for every team alike. The neutral average
        # is the honest fallback, as for missing standings.
        return {"scored_per_game": 1.5, "conceded_per_game": 1.5}
    return {"scored_per_game": avg, "conceded_per_game": avg}


# Team attack/defence rates are shrunk towards the league average
# with the weight of this many games: after six matchdays a team
# that has conceded twice is not really a 0.33-a-game defence, and
# treating it as one made clean-sheet and opponent factors swing
# on one result.
TEAM_PRIOR_GAMES = 3.0


def _unique_team_matches(matches, team_id):
    """One row per match, and never a team against itself. A
    duplicated clean sheet counted four times shrank the
    defence rate towards a record the team never had; a
    self-fixture priced the same goals as scored and conceded."""
    seen = set()
    unique = []
    for match in matches:
        if canonical_id(match.get("home_id")) == canonical_id(match.get("away_id")):
            continue
        identity = fixture_key(match)
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(match)
    return unique


def team_defence(store, team_id, league="uefa.champions", cache=None):
    """A team's UCL defensive record: goals conceded per game and
    clean-sheet rate, from finished cached matches, shrunk towards
    the league average (see TEAM_PRIOR_GAMES)."""
    if cache is not None and ("defence", canonical_id(team_id), league) in cache:
        return cache[("defence", canonical_id(team_id), league)]
    result = _team_defence(store, team_id, league, cache)
    if cache is not None:
        cache[("defence", canonical_id(team_id), league)] = result
    return result


def _match_score(value):
    """A plausible whole score, or None. A fractional score is
    corrupt, not 1.5 goals; so is 100-0, which priced a
    defender at -183 points through the conceded floor."""
    if value is None or isinstance(value, bool):
        return None
    try:
        score = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if (not math.isfinite(score) or score < 0 or score > 15
            or not score.is_integer()):
        return None
    return score


def _team_defence(store, team_id, league, cache=None):
    matches = _unique_team_matches(
        store.matches_for_team(team_id, league=league, finished_only=True, since=store.season_start(league)),
        team_id)
    if not matches:
        return {"conceded_per_game": 1.5, "clean_sheet_rate": 0.3}
    conceded = 0.0
    clean_sheets = 0
    games = 0
    for match in matches:
        if canonical_id(match.get("home_id")) == canonical_id(team_id):
            score = match.get("away_score")
        elif canonical_id(match.get("away_id")) == canonical_id(team_id):
            score = match.get("home_score")
        else:
            continue
        # A finished match with no score is missing data, not
        # a 0-0: it counted as a clean sheet and dragged the
        # conceded rate down. Corrupt scores are missing too.
        score = _match_score(score)
        if score is None:
            continue
        games += 1
        conceded += score
        if score == 0:
            clean_sheets += 1
    if not games:
        return {"conceded_per_game": 1.5, "clean_sheet_rate": 0.3}
    average = league_averages(store, league, cache=cache)["conceded_per_game"]
    return {
        "conceded_per_game": (
            conceded + TEAM_PRIOR_GAMES * average
        ) / (games + TEAM_PRIOR_GAMES),
        "clean_sheet_rate": (
            clean_sheets + TEAM_PRIOR_GAMES * 0.3
        ) / (games + TEAM_PRIOR_GAMES),
    }


def team_attack(store, team_id, league="uefa.champions", cache=None):
    """A team's UCL attacking record: goals scored per game, shrunk
    towards the league average (see TEAM_PRIOR_GAMES)."""
    if cache is not None and ("attack", canonical_id(team_id), league) in cache:
        return cache[("attack", canonical_id(team_id), league)]
    result = _team_attack(store, team_id, league, cache)
    if cache is not None:
        cache[("attack", canonical_id(team_id), league)] = result
    return result


def _team_attack(store, team_id, league, cache=None):
    matches = _unique_team_matches(
        store.matches_for_team(team_id, league=league, finished_only=True, since=store.season_start(league)),
        team_id)
    if not matches:
        return {"scored_per_game": 1.5}
    scored = 0.0
    games = 0
    for match in matches:
        if canonical_id(match.get("home_id")) == canonical_id(team_id):
            score = match.get("home_score")
        elif canonical_id(match.get("away_id")) == canonical_id(team_id):
            score = match.get("away_score")
        else:
            continue
        score = _match_score(score)
        if score is None:
            continue
        games += 1
        scored += score
    if not games:
        return {"scored_per_game": 1.5}
    average = league_averages(store, league, cache=cache)["scored_per_game"]
    return {
        "scored_per_game": (
            scored + TEAM_PRIOR_GAMES * average
        ) / (games + TEAM_PRIOR_GAMES)
    }


def next_fixture(store, team_id, league="uefa.champions"):
    """The team's next UCL fixture, or None if there is none.
    Only a not-yet-started fixture counts: a live match is not
    a future scoring chance, and pricing it as one disagreed
    with the gameweek clusters, which only take pre fixtures."""
    matches = store.matches_for_team(team_id, league=league)
    # A "pre" fixture dated before the team's latest finished
    # match is stale (postponed and never updated, or a feed
    # leftover): pricing it as the next match put a November
    # fixture ahead of the January one actually coming up.
    latest_played = max(
        ((m.get("date") or "")[:10] for m in matches
         if m.get("state") == "post" and m.get("date")),
        default="")
    upcoming = [
        m for m in matches
        if m.get("state") in (None, "pre")
        # A club cannot play itself: a self-fixture priced the
        # team as its own opponent, home factor and all.
        and canonical_id(m.get("home_id")) != canonical_id(m.get("away_id"))
        and not (m.get("date")
                 and str(m["date"])[:10] < latest_played)
    ]
    if not upcoming:
        return None
    # Undated fixtures sort last: "" sorted first, so a fixture
    # with no date was priced as the next match ahead of the
    # dated one actually coming up.
    upcoming.sort(key=lambda m: (
        instant(m.get("date")) is None,
        instant(m.get("date")) or 0.0,
        str(m.get("date") or "")))
    return upcoming[0]


def clean_sheet_probability(store, team_id, opponent_id, is_home=True, cache=None):
    """Probability the team keeps a clean sheet against this
    opponent: Poisson with mean = own goals-conceded rate scaled
    by the opponent's attack relative to the league average and
    a home factor, so P(clean sheet) = exp(-mean). The old
    formula blended the team's clean-sheet rate with a fixed
    0.3 prior and a linear (2 - attack ratio) term, which put a
    floor of about 0.16 under every defence however strong the
    opponent — a number with no meaning. This uses the same
    expected-concessions mean as the goals-conceded deduction,
    so the two terms cannot disagree."""
    averages = league_averages(store, cache=cache)
    opp_attack = team_attack(store, opponent_id, cache=cache)
    own_defence = team_defence(store, team_id, cache=cache)
    mean_conceded = (
        own_defence["conceded_per_game"]
        * opp_attack["scored_per_game"]
        / max(averages["scored_per_game"], 0.1)
        * (0.92 if is_home else 1.08)
    )
    return _clamp(math.exp(-mean_conceded), 0.02, 0.85)

def expected_points(store, player, stats, fixture=None, participation=None, cache=None):
    """Expected UCL Fantasy points for the player's next fixture.
    Returns (total, breakdown) or (None, None) if the player has no
    next fixture. Pass a fixture to project for that fixture
    instead of the next one."""
    if fixture is None:
        fixture = next_fixture(store, player.get("team_id"))
    if fixture is None:
        return None, None
    # UEFA position, not raw ESPN: rank_players rewrites it, but
    # a direct caller passing Yamal would price his goals as a
    # forward's (4) instead of a midfielder's (5).
    position = uefa_position(player)
    if position is None:
        # No position is not a midfielder with free assists and
        # recoveries: an unlabelled player ranked on appearance
        # points alone and reached the watch list priced as a
        # position he may not play. No projection until the
        # feed labels him.
        return None, None
    minutes = _count(stats.get("minutes"))

    if participation is None:
        participation = participation_profile(store, player, stats)
    # A handed-in profile is clamped to what a footballer can
    # do: probability 2 with 200 expected minutes priced five
    # appearance points, and NaN poisoned the total.
    def _profile_number(key, low, high):
        raw = participation.get(key) if isinstance(
            participation, dict) else None
        if isinstance(raw, bool):
            return low
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            return low
        return _clamp(value, low, high) if math.isfinite(value) else low

    prob = _profile_number("appearance_probability", 0.0, 1.0)
    expected_minutes = _profile_number("expected_minutes", 0.0, 90.0)
    prob_60 = min(
        _profile_number("prob_60", 0.0, 1.0), prob)
    # The three numbers must also agree with each other, not
    # just sit in range alone: a 0% appearance chance with 90
    # expected minutes priced a full match of goals for a
    # player who cannot play, and prob_60 of 0.9 with 10
    # expected minutes banked the 60-minute point on a cameo.
    # Expected minutes are unconditional, so they lie between
    # one minute per appearance and 90 per appearance; prob_60
    # is then bounded by the minutes those appearances hold.
    expected_minutes = _clamp(expected_minutes, prob, 90.0 * prob)
    prob_60 = _clamp(
        prob_60,
        max(0.0, (expected_minutes - 60.0 * prob) / 30.0),
        min(prob, max(0.0, (expected_minutes - prob) / 59.0)))

    per90_goals = shrunk_per90(stats.get("goals"), minutes, position, "goals")
    per90_assists = shrunk_per90(stats.get("assists"), minutes, position, "assists")
    per90_saves = shrunk_per90(stats.get("saves"), minutes, position, "saves")
    per90_recoveries = shrunk_per90(
        stats.get("recoveries"), minutes, position, "recoveries")
    per90_yellows = shrunk_per90(
        stats.get("yellow_cards"), minutes, position, "yellow_cards")
    per90_reds = shrunk_per90(
        stats.get("red_cards"), minutes, position, "red_cards")

    if canonical_id(fixture.get("home_id")) is not None and canonical_id(fixture.get("home_id")) == canonical_id(player.get("team_id")):
        opponent_id = fixture["away_id"]
        home_factor = 1.1
        is_home = True
    elif canonical_id(fixture.get("away_id")) is not None and canonical_id(fixture.get("away_id")) == canonical_id(player.get("team_id")):
        opponent_id = fixture["home_id"]
        home_factor = 0.95
        is_home = False
    else:
        # The player's club is not in this fixture (a stale
        # team_id after a transfer, or the wrong fixture handed
        # in): the else branch used to price him as an away
        # player in a match he cannot play in.
        return None, None

    averages = league_averages(store, cache=cache)
    opp_defence = team_defence(store, opponent_id, cache=cache)

    # Opponent leakiness: a team conceding more than average is easier
    # to score against.
    opp_factor = _clamp(
        opp_defence["conceded_per_game"] / max(averages["conceded_per_game"], 0.1),
        0.7,
        1.3,
    )
    expected_goals = per90_goals * (expected_minutes / 90.0) * opp_factor * home_factor
    expected_assists = per90_assists * (expected_minutes / 90.0) * opp_factor * home_factor

    team_cs_prob = clean_sheet_probability(store, player.get("team_id"), opponent_id, is_home, cache=cache)
    # A clean sheet needs 60 minutes on the pitch, so weight it by
    # the chance of reaching the hour, not by featuring at all.
    # The unweighted team probability is kept separately: the
    # export used to back it out of the weighted points term,
    # which labelled P(clean sheet and 60+ minutes, doubt
    # discount included) as the clean-sheet probability.
    cs_prob = team_cs_prob * _clamp(prob_60 / max(prob, 0.01), 0.0, 1.0) * prob
    # Saves come from the opponent's attack: the same keeper
    # projected the same saves term against the weakest and
    # strongest attacks in the league, while his clean-sheet
    # and conceded terms moved. Scale by the opponent's
    # scoring rate against the league average, clamped like
    # the leakiness factor.
    opp_attack = team_attack(store, opponent_id, cache=cache)
    saves_factor = _clamp(
        opp_attack["scored_per_game"]
        / max(averages["scored_per_game"], 0.1),
        0.7,
        1.3,
    )
    # Floored terms conditional on featuring (see module
    # docstring): minutes if he plays, not minutes averaged
    # over the games he misses, with the appearance chance
    # applied outside the floor.
    play_prob = _clamp(prob, 0.0, 1.0)
    minutes_if_plays = (
        _clamp(expected_minutes / play_prob, 0.0, 90.0)
        if play_prob else 0.0)

    def _floored(per90_rate, per_point, factor=1.0):
        return play_prob * expected_floor_points(
            per90_rate * (minutes_if_plays / 90.0) * factor,
            per_point)
    expected_yellows = per90_yellows * (expected_minutes / 90.0)
    expected_reds = per90_reds * (expected_minutes / 90.0)

    breakdown = {
        "appearance": round(prob + prob_60, 2),
        "goals": round(expected_goals * GOAL_POINTS.get(position, 0), 2),
        "assists": round(expected_assists * 3, 2),
        "clean sheet": round(
            cs_prob * CLEAN_SHEET_POINTS.get(position, 0), 2
        ),
        # Every 3 recoveries scores 1, floored per match.
        "recoveries": round(_floored(per90_recoveries, 3), 2),
        "yellow cards": round(-expected_yellows, 2),
        # A red costs 3. The term is small (about 0.03 points for
        # a typical defender) but leaving it out flattered the
        # most card-prone players in every projection.
        "red cards": round(-3 * expected_reds, 2),
    }
    if position == "G":
        breakdown["saves"] = round(
            _floored(per90_saves, 3, saves_factor), 2)
    if position in ("G", "D"):
        # Every 2 goals conceded costs 1, floored per match.
        # Expected concessions blend the team's own record with
        # the opponent's attack, scaled by minutes on the pitch.
        own_defence = team_defence(store, player.get("team_id"), cache=cache)
        opp_attack = team_attack(store, opponent_id, cache=cache)
        conceded_per90 = (
            own_defence["conceded_per_game"]
            * opp_attack["scored_per_game"]
            / max(averages["scored_per_game"], 0.1)
            * (0.92 if is_home else 1.08)
        )
        breakdown["goals conceded"] = round(
            -_floored(conceded_per90, 2), 2)
    total = round(sum(breakdown.values()), 2)
    breakdown["clean_sheet_probability"] = round(team_cs_prob, 3)
    breakdown["opponent"] = opponent_id
    breakdown["is_home"] = is_home
    breakdown["fixture_id"] = fixture["espn_id"]
    breakdown["participation"] = participation
    return total, breakdown


def rank_players(store, limit=20, fixture_by_team=None,
                 current_availability=True, matchdays_ahead=0):
    """All players with a next UCL fixture, ranked by expected
    points for that fixture. Players from eliminated teams are
    excluded. Pass fixture_by_team ({team_id: fixture}) to project
    for a specific gameweek's fixtures instead of each team's next
    fixture. Returns a list of dicts.

    Injury rule: players recorded OUT are excluded entirely (they
    cannot score this gameweek). DOUBT players are kept but flagged
    ("injury_status": "DOUBT") so callers can show the doubt. When
    no injury data exists for a player, "injury_status" is None —
    never a claim that they are fit.

    Pass current_availability=False for a later matchday: today's
    OUT, one-match ban or DOUBT says nothing certain about a
    matchday weeks away, and applying it there excluded a player
    suspended for one match from every future XI and discounted
    a current doubt forever. The status is still carried and
    flagged as current; it just does not exclude or discount.

    matchdays_ahead prices the ban he can earn in between: a
    player one yellow from a threshold (or any player, via a
    red) who is booked in the matchday before the one being
    projected misses it, and the future XI priced him as a
    certain starter. The chance he is banned for matchday
    +k is the chance the first such card lands in matchday
    +(k-1) and none before it, (1-p)^(k-1) x p at his shrunk
    card rate; the projection scales by one minus that. A
    player already suspended needs no such discount for a
    later matchday — that ban is served in the next one."""
    from .elimination import eliminated_teams
    from .scout import discipline, injury_flag

    if isinstance(matchdays_ahead, bool) or not isinstance(
            matchdays_ahead, (int, float)) \
            or not float(matchdays_ahead).is_integer():
        matchdays_ahead = 0
    matchdays_ahead = max(0, int(matchdays_ahead))

    out = eliminated_teams(store)
    ranked = []
    # Participation context, loaded once: finished current-season
    # matches per team and every player's starter/bench records.
    team_matches = {}
    for row in store.conn.execute(
        "SELECT * FROM matches WHERE league = 'uefa.champions' "
        "AND state = 'post' AND home_score IS NOT NULL AND date >= ?",
        (store.season_start() or "",),
    ):
        match = dict(row)
        team_matches.setdefault(canonical_id(match["home_id"]), []).append(match)
        team_matches.setdefault(canonical_id(match["away_id"]), []).append(match)
    starts_by_player = {}
    roster_counts = {}
    for espn_id, match_id, starter in store.conn.execute(
        "SELECT espn_id, match_id, starter FROM player_match_starts"
    ):
        starts_by_player.setdefault(canonical_id(espn_id), {})[canonical_id(match_id)] = (
            bool(starter))
        roster_counts[canonical_id(match_id)] = (
            roster_counts.get(canonical_id(match_id), 0) + 1)
    # Team and league rates are identical for every player in
    # this run; without the cache each projection re-queried the
    # standings and both teams' match lists.
    rate_cache = {}
    players = store.conn.execute("SELECT * FROM players").fetchall()
    for row in players:
        player = dict(row)
        player["position"] = uefa_position(player)
        if canonical_id(player.get("team_id")) in out:
            continue
        flag = injury_flag(store, player["espn_id"])
        if (current_availability and flag is not None
                and flag["status"] in ("OUT", "SUSPENDED")):
            continue
        disc = discipline(store, player["espn_id"])
        if current_availability and disc.get("suspended"):
            continue
        stats = store.player_stats(player["espn_id"]) or {}
        # Parsed, not truthiness: appearances "0" or -1 is
        # truthy and ranked a player who never played.
        if not _whole_count(stats.get("appearances")):
            continue
        participation = participation_profile(
            store, player, stats,
            team_matches=team_matches.get(canonical_id(player.get("team_id")), []),
            starts_by_match=starts_by_player.get(
                canonical_id(player["espn_id"]), {}),
            roster_counts=roster_counts,
        )
        if fixture_by_team is not None:
            fixture = fixture_by_team.get(canonical_id(player.get("team_id")))
            if fixture is None:
                continue
            total, breakdown = expected_points(
                store, player, stats, fixture=fixture,
                participation=participation, cache=rate_cache)
        else:
            total, breakdown = expected_points(
                store, player, stats, participation=participation,
                cache=rate_cache)
        if total is None:
            continue
        if (current_availability and flag is not None
                and flag["status"] == "DOUBT"):
            # A doubt is not a certain starter: discount the whole
            # projection rather than ranking them at full value.
            # Only the points entries are discounted — the breakdown
            # also carries opponent/fixture ids and is_home, and
            # scaling those (True * 0.8 = 0.8) corrupts them.
            # A doubt must never rank above the same player fit:
            # plain x0.8 lifts a negative projection towards
            # zero, so negative terms move further from zero.
            def _doubt(value):
                return value * 0.8 if value >= 0 else value * 1.2

            breakdown = dict(breakdown)
            for key in ("appearance", "goals", "assists",
                        "clean sheet", "saves", "recoveries",
                        "yellow cards", "red cards", "goals conceded"):
                if key in breakdown:
                    breakdown[key] = round(_doubt(breakdown[key]), 2)
            # The total is the sum of the discounted parts, not
            # the discounted sum: positive parts scale by 0.8 and
            # negative parts by 1.2, so discounting the total
            # separately left a breakdown that did not add up
            # to the headline (10 - 2 read as 6.4 over parts
            # summing to 5.6).
            total = round(sum(
                breakdown[key] for key in (
                    "appearance", "goals", "assists", "clean sheet",
                    "saves", "recoveries", "yellow cards",
                    "red cards", "goals conceded")
                if key in breakdown), 2)
        if matchdays_ahead >= 1 and not disc.get("suspended"):
            per90_yellows = shrunk_per90(
                stats.get("yellow_cards"), _count(stats.get("minutes")),
                player["position"], "yellow_cards")
            per90_reds = shrunk_per90(
                stats.get("red_cards"), _count(stats.get("minutes")),
                player["position"], "red_cards")
            minutes_share = _clamp(
                participation["expected_minutes"] / 90.0, 0.0, 1.0)
            p_card = _clamp(
                ((per90_yellows if disc.get("ban_risk") else 0.0)
                 + per90_reds) * minutes_share, 0.0, 0.5)
            p_banned = (1.0 - p_card) ** (matchdays_ahead - 1) * p_card
            if p_banned > 0:
                breakdown = dict(breakdown)
                for key in ("appearance", "goals", "assists",
                            "clean sheet", "saves", "recoveries",
                            "yellow cards", "red cards",
                            "goals conceded"):
                    if key in breakdown:
                        breakdown[key] = round(
                            breakdown[key] * (1.0 - p_banned), 2)
                total = round(sum(
                    breakdown[key] for key in (
                        "appearance", "goals", "assists",
                        "clean sheet", "saves", "recoveries",
                        "yellow cards", "red cards",
                        "goals conceded")
                    if key in breakdown), 2)
                breakdown["ban_probability"] = round(p_banned, 3)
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
                "participation": participation,
                "discipline": disc,
                "injury_status": flag["status"] if flag else None,
                "injury_detail": flag["detail"] if flag else None,
                "availability_current": current_availability,
            }
        )
    ranked.sort(key=lambda r: r["expected_points"], reverse=True)
    # A fractional or boolean limit is corrupt, not truncated:
    # limit=2.9 returned 2 and limit=True returned 1.
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) \
            or not float(limit).is_integer():
        limit = 0
    return ranked[:max(0, int(limit))]
