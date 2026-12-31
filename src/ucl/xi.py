"""Starting XI builder.

Picks the best XI for a gameweek from projected points, in any of
six formations, respecting the UCL Fantasy rule of at most 3 players
per club. The captain is the highest projected scorer (double
points in UCL Fantasy).

Injury rule: players recorded OUT are never picked for the XI —
they cannot score. DOUBT players stay eligible at their
discounted projection (rank_players already marks a doubt down),
flagged doubtful in the reason: excluding them as well punished
the same doubt twice and benched a discounted star for a fringe
certain starter. When no injury data exists for a player, that
is not a reason to drop them; the pick simply carries no injury
signal.

Gameweeks are derived from the fixture calendar: UCL matchdays are
played over a Tuesday/Wednesday pair, so upcoming fixtures within
the same Tue/Wed window form one gameweek. Gameweek 0 is the next
one; 1 and 2 are the ones after that.
"""

from .espn import UCL
from .project import expected_points, rank_players

MAX_PER_CLUB = 3

# Slot coordinates on the pitch view (x, y as percentages; y=0 is
# the opposition goal, y=100 is our goal line). Shared with the
# dashboard, which positions slots with the same numbers.
FORMATIONS = {
    "4-3-3": {
        "G": 1, "D": 4, "M": 3, "F": 3,
        "slots": [
            ("G", 50, 92),
            ("D", 15, 72), ("D", 38, 76), ("D", 62, 76), ("D", 85, 72),
            ("M", 25, 52), ("M", 50, 46), ("M", 75, 52),
            ("F", 18, 22), ("F", 50, 14), ("F", 82, 22),
        ],
    },
    "4-4-2": {
        "G": 1, "D": 4, "M": 4, "F": 2,
        "slots": [
            ("G", 50, 92),
            ("D", 15, 72), ("D", 38, 76), ("D", 62, 76), ("D", 85, 72),
            ("M", 15, 52), ("M", 38, 48), ("M", 62, 48), ("M", 85, 52),
            ("F", 35, 16), ("F", 65, 16),
        ],
    },
    "3-5-2": {
        "G": 1, "D": 3, "M": 5, "F": 2,
        "slots": [
            ("G", 50, 92),
            ("D", 22, 74), ("D", 50, 78), ("D", 78, 74),
            ("M", 12, 50), ("M", 32, 44), ("M", 50, 40), ("M", 68, 44), ("M", 88, 50),
            ("F", 35, 16), ("F", 65, 16),
        ],
    },
    "4-2-3-1": {
        "G": 1, "D": 4, "M": 5, "F": 1,
        "slots": [
            ("G", 50, 92),
            ("D", 15, 72), ("D", 38, 76), ("D", 62, 76), ("D", 85, 72),
            ("M", 35, 58), ("M", 65, 58),
            ("M", 20, 36), ("M", 50, 30), ("M", 80, 36),
            ("F", 50, 12),
        ],
    },
    "3-4-3": {
        "G": 1, "D": 3, "M": 4, "F": 3,
        "slots": [
            ("G", 50, 92),
            ("D", 22, 74), ("D", 50, 78), ("D", 78, 74),
            ("M", 15, 50), ("M", 38, 46), ("M", 62, 46), ("M", 85, 50),
            ("F", 18, 22), ("F", 50, 14), ("F", 82, 22),
        ],
    },
    "5-3-2": {
        "G": 1, "D": 5, "M": 3, "F": 2,
        "slots": [
            ("G", 50, 92),
            ("D", 10, 72), ("D", 30, 77), ("D", 50, 79), ("D", 70, 77), ("D", 90, 72),
            ("M", 25, 50), ("M", 50, 44), ("M", 75, 50),
            ("F", 35, 16), ("F", 65, 16),
        ],
    },
}


def formation_slots(formation):
    """Slot list for a formation: [(position, x, y), ...]."""
    if formation not in FORMATIONS:
        raise ValueError(
            f"Unknown formation '{formation}'. "
            f"Choose from: {', '.join(FORMATIONS)}"
        )
    return FORMATIONS[formation]["slots"]


def formation_counts(formation):
    """How many players per position a formation needs."""
    spec = FORMATIONS[formation]
    return {pos: spec[pos] for pos in ("G", "D", "M", "F")}


def gameweek_clusters(store, count=3):
    """Group upcoming UCL fixtures into gameweeks (Tue/Wed pairs).
    Returns a list of {"label", "date", "fixtures"} — the next
    `count` gameweeks. Labels use the matchday number: teams have
    played N league-phase games, so the next one is matchday N+1."""
    from datetime import datetime

    upcoming = store.upcoming_fixtures(league=UCL, limit=200)
    upcoming.sort(key=lambda m: m.get("date") or "")
    clusters = []
    for match in upcoming:
        date = (match.get("date") or "")[:10]
        if not date:
            continue
        if clusters and _days_between(clusters[-1]["date"], date) <= 1:
            clusters[-1]["fixtures"].append(match)
        else:
            clusters.append({"date": date, "fixtures": [match]})
    clusters = clusters[:count]

    rows = store.standings(UCL)
    played = max((r["played"] or 0) for r in rows) if rows else 0
    for i, cluster in enumerate(clusters):
        matchday = played + i + 1
        try:
            day = datetime.fromisoformat(cluster["date"]).strftime("%a %d %b %Y")
        except ValueError:
            day = cluster["date"]
        cluster["label"] = f"Matchday {matchday} ({day})"
        cluster["matchday"] = matchday
    return clusters


def _days_between(date_a, date_b):
    from datetime import date

    def _parse(text):
        year, month, day = (int(part) for part in text.split("-"))
        return date(year, month, day)

    try:
        return (_parse(date_b) - _parse(date_a)).days
    except (ValueError, TypeError):
        return 99


def _pick_reason(store, entry):
    """One-line reason a player made the XI: form, fixture and
    availability in plain language."""
    from .scout import fixture_difficulty, rotation_risk

    player = entry["player"]
    stats = entry["stats"]
    fixture = entry["fixture"]
    parts = []
    goals = int(stats.get("goals") or 0)
    assists = int(stats.get("assists") or 0)
    apps = int(stats.get("appearances") or 0)
    if goals >= 3:
        parts.append(f"{goals} goals in {apps} UCL games this season")
    elif goals >= 1:
        noun = "goal" if goals == 1 else "goals"
        parts.append(f"{goals} {noun} in {apps} games this season")
    if assists >= 2:
        parts.append(f"{assists} assists this season")
    if stats.get("shots_on_target"):
        shots = int(stats["shots_on_target"])
        noun = "shot" if shots == 1 else "shots"
        parts.append(f"{shots} {noun} on target")
    if fixture is not None:
        if str(fixture["home_id"]) == str(player.get("team_id")):
            parts.append(f"home to {fixture['away_name']}")
        else:
            parts.append(f"away at {fixture['home_name']}")
        difficulty = fixture_difficulty(store, player.get("team_id"), count=1)
        if difficulty:
            parts.append(f"fixture {difficulty[0]['rating'].title()}")
    risk, risk_detail = rotation_risk(store, player["espn_id"])
    if risk == "HIGH":
        parts.append(f"rotation risk — {risk_detail}")
    elif risk == "MEDIUM":
        parts.append(f"some rotation risk — {risk_detail}")
    if entry.get("injury_status") == "DOUBT":
        detail = entry.get("injury_detail") or "doubtful"
        parts.append(f"doubtful — {detail}")
    return "; ".join(parts) if parts else "steady starter"


def _captains_by_day(cluster, chosen):
    """Best captain per day from the chosen XI: {"tue": {"player",
    "expected_points"} | None, "wed": ...}. UCL matchdays are
    Tue/Wed pairs, so the cluster's earliest fixture date is
    Tuesday and any later date is Wednesday. A day with no XI
    player is None — the captain must be in the XI, and picking
    the best player per day matters because the captain can be
    switched after Tuesday's games."""
    dates = sorted(
        {(f.get("date") or "")[:10] for f in cluster["fixtures"] if f.get("date")}
    )
    first = dates[0] if dates else None
    best = {"tue": None, "wed": None}
    for choice in chosen:
        fixture = choice["entry"].get("fixture")
        if fixture is None:
            continue
        day = "tue" if (fixture.get("date") or "")[:10] == first else "wed"
        current = best[day]
        if current is None or choice["expected_points"] > current["expected_points"]:
            best[day] = {
                "player": choice["entry"]["player"]["name"],
                "player_id": str(choice["entry"]["player"]["espn_id"]),
                "expected_points": choice["expected_points"],
                "date": (fixture.get("date") or "")[:10] or None,
            }
    return best


def best_xi(store, formation="4-3-3", gameweek=0):
    """Best XI for a gameweek (0 = next). Returns a dict with the
    formation, gameweek label, 11 players with slot coordinates,
    the captain and the total (captain's points doubled)."""
    if formation not in FORMATIONS:
        raise ValueError(
            f"Unknown formation '{formation}'. "
            f"Choose from: {', '.join(FORMATIONS)}"
        )
    clusters = gameweek_clusters(store)
    if gameweek < 0 or gameweek >= len(clusters):
        return None
    cluster = clusters[gameweek]
    fixture_by_team = {}
    for fixture in cluster["fixtures"]:
        fixture_by_team[str(fixture["home_id"])] = fixture
        fixture_by_team[str(fixture["away_id"])] = fixture

    ranked = rank_players(store, limit=10000, fixture_by_team=fixture_by_team)

    counts = formation_counts(formation)

    def _available(entry):
        # rank_players has already excluded OUT and SUSPENDED
        # players, and discounted DOUBT players. A doubt is
        # therefore eligible here at the discounted projection,
        # flagged in the reason — the flag is information, not a
        # second veto on top of the discount. (This also stops
        # re-running the availability queries for every candidate
        # in every formation order tried.)
        return entry.get("injury_status") not in ("OUT", "SUSPENDED")

    # Fill the XI position by position, best projected points first,
    # respecting the 3-per-club rule. Which position goes first
    # changes the outcome when clubs are tight, so several orders
    # are tried and the highest-total complete XI wins. With 36
    # clubs the first order normally fills all 11 slots.
    by_position = {"G": [], "D": [], "M": [], "F": []}
    for entry in ranked:
        pos = (entry["player"].get("position") or "").upper()
        if pos in by_position:
            by_position[pos].append(entry)

    def _try_order(order):
        club_count = {}
        chosen = []
        for pos in order:
            for entry in by_position[pos]:
                if sum(1 for c in chosen if c["position"] == pos) >= counts[pos]:
                    break
                if not _available(entry):
                    continue
                club = entry["team_name"]
                if club_count.get(club, 0) >= MAX_PER_CLUB:
                    continue
                club_count[club] = club_count.get(club, 0) + 1
                chosen.append(
                    {
                        "entry": entry,
                        "position": pos,
                        "expected_points": entry["expected_points"],
                    }
                )
        return chosen if len(chosen) == 11 else None

    orders = [
        ("D", "M", "F", "G"),
        ("F", "M", "D", "G"),
        ("M", "F", "D", "G"),
        ("D", "F", "M", "G"),
        ("G", "D", "M", "F"),
    ]
    best = None
    for order in orders:
        chosen = _try_order(order)
        if chosen is None:
            continue
        total = sum(c["expected_points"] for c in chosen)
        if best is None or total > best[0]:
            best = (total, chosen)
    if best is None:
        # The pool cannot fill 11 under the club cap (should not
        # happen with all 36 clubs in the data). Fall back to
        # filling the gaps without the cap rather than failing.
        club_count = {}
        chosen = []
        for pos in ("G", "D", "M", "F"):
            for entry in by_position[pos]:
                if sum(1 for c in chosen if c["position"] == pos) >= counts[pos]:
                    break
                if not _available(entry):
                    continue
                club = entry["team_name"]
                club_count[club] = club_count.get(club, 0) + 1
                chosen.append(
                    {
                        "entry": entry,
                        "position": pos,
                        "expected_points": entry["expected_points"],
                    }
                )
        if len(chosen) != 11:
            return {
                "formation": formation,
                "gameweek": gameweek,
                "label": cluster["label"],
                "players": [],
                "captain": None,
                "captains": {"tue": None, "wed": None},
                "total_points": 0,
                "total_points_no_captain": 0,
                "short": True,
            }
        best = (sum(c["expected_points"] for c in chosen), chosen)
    chosen = best[1]
    captains = _captains_by_day(cluster, chosen)

    chosen.sort(key=lambda c: c["expected_points"], reverse=True)
    captain_entry = chosen[0]["entry"]
    total_no_captain = round(sum(c["expected_points"] for c in chosen), 2)
    total = round(total_no_captain + chosen[0]["expected_points"], 2)

    slots = formation_slots(formation)
    players = []
    by_pos_chosen = {"G": [], "D": [], "M": [], "F": []}
    for choice in chosen:
        by_pos_chosen[choice["position"]].append(choice)
    for pos in by_pos_chosen:
        by_pos_chosen[pos].sort(key=lambda c: c["expected_points"], reverse=True)
    slot_index = {"G": 0, "D": 0, "M": 0, "F": 0}
    for pos, x, y in slots:
        choice = by_pos_chosen[pos][slot_index[pos]]
        slot_index[pos] += 1
        entry = choice["entry"]
        player = entry["player"]
        players.append(
            {
                "player": player,
                "team_name": entry["team_name"],
                "position": pos,
                "x": x,
                "y": y,
                "expected_points": entry["expected_points"],
                "reason": _pick_reason(store, entry),
                "discipline": entry.get("discipline"),
                "captain": entry is captain_entry,
            }
        )
    return {
        "formation": formation,
        "gameweek": gameweek,
        "label": cluster["label"],
        "players": players,
        "captain": captain_entry["player"]["name"],
        "captains": captains,
        "total_points": total,
        "total_points_no_captain": total_no_captain,
        "short": False,
    }


def alternates(store, formation="4-3-3", gameweek=0, per_position=15):
    """Top alternatives per position for the given gameweek, for
    swapping players on the dashboard. Returns
    {position: [{player, team, expected_points, reason}]}."""
    clusters = gameweek_clusters(store)
    if gameweek < 0 or gameweek >= len(clusters):
        return {}
    cluster = clusters[gameweek]
    fixture_by_team = {}
    for fixture in cluster["fixtures"]:
        fixture_by_team[str(fixture["home_id"])] = fixture
        fixture_by_team[str(fixture["away_id"])] = fixture
    ranked = rank_players(store, limit=10000, fixture_by_team=fixture_by_team)
    out = {"G": [], "D": [], "M": [], "F": []}
    for entry in ranked:
        pos = (entry["player"].get("position") or "").upper()
        if pos in out and len(out[pos]) < per_position:
            out[pos].append(
                {
                    "player": entry["player"]["name"],
                    "player_id": str(entry["player"]["espn_id"]),
                    "team": entry["team_name"],
                    "expected_points": entry["expected_points"],
                    "reason": _pick_reason(store, entry),
                    "injury_status": entry.get("injury_status"),
                    "injury_detail": entry.get("injury_detail"),
                }
            )
    return out
