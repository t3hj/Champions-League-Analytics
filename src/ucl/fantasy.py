"""UCL Fantasy team rules — the source of truth for the dashboard's
"My UCL Fantasy team" feature.

Rules verified against UEFA's official Fantasy pages (uefa.com) and
Fantasy Football Scout's 2025/26 guide, for the league phase:

- Squad: 15 players — 2 goalkeepers, 5 defenders, 5 midfielders,
  3 forwards. Budget €100m (rising to €105m from Matchday 9).
- At most 3 players from any one club (league phase).
- Starting XI: 11 players in a valid formation — 1 goalkeeper, at
  least 3 defenders, at least 2 midfielders, at least 1 forward.
- 2 free transfers per matchday; at most 1 unused free transfer
  rolls over to the next matchday; each extra transfer costs 4 points.
- The captain's points are doubled. The captain can be switched
  between the Tuesday and Wednesday games of a matchday — only the
  player holding the armband at the end of the matchday scores double.
- Chips, each usable once per season: Wildcard (unlimited transfers
  for one matchday, budget still applies) and Limitless (unlimited
  transfers for one matchday, no budget limit).

Budget is NOT enforced here: UEFA publishes no Fantasy prices
through any API, and this project never invents prices, so the
squad builder checks positions and the 3-per-club rule only. The
Limitless chip's "no budget" benefit is therefore moot in this tool
and is noted as such wherever chips are shown.

The functions here work on plain dicts so the dashboard JavaScript
can mirror them exactly, and so the state can be stored as one
versioned JSON object (see the "My UCL Fantasy team" section of the
README for the state shape and the sync plan).
"""

from .xi import FORMATIONS

SQUAD_COUNTS = {"G": 2, "D": 5, "M": 5, "F": 3}
SQUAD_SIZE = 15
MAX_PER_CLUB = 3
FREE_TRANSFERS = 2
MAX_ROLLED = 1
EXTRA_TRANSFER_COST = 4
CHIPS = ("wildcard", "limitless")
CHIP_LABELS = {
    "wildcard": "Wildcard",
    "limitless": "Limitless",
}


def _norm_position(player):
    return (player.get("position") or "").upper()


def validate_squad(squad):
    """Check a 15-player squad against the league-phase rules.
    `squad` is a list of dicts with "name", "position" and "team".
    Returns a list of error strings (empty when the squad is valid).
    Budget is deliberately not checked — there are no real prices."""
    errors = []
    names = [p.get("name") for p in squad]
    if len(names) != len(set(names)):
        errors.append("The squad has a player twice.")
    if len(squad) != SQUAD_SIZE:
        errors.append(
            f"The squad has {len(squad)} players; a UCL Fantasy squad "
            f"has {SQUAD_SIZE}."
        )
    counts = {"G": 0, "D": 0, "M": 0, "F": 0}
    for player in squad:
        pos = _norm_position(player)
        if pos in counts:
            counts[pos] += 1
        else:
            errors.append(
                f"{player.get('name')} has unknown position "
                f"'{player.get('position')}'."
            )
    for pos, want in SQUAD_COUNTS.items():
        if counts[pos] != want:
            errors.append(
                f"The squad needs {want} "
                f"{'goalkeeper' if pos == 'G' else 'defender' if pos == 'D' else 'midfielder' if pos == 'M' else 'forward'}"
                f"{'s' if want > 1 else ''} but has {counts[pos]}."
            )
    clubs = {}
    for player in squad:
        team = player.get("team") or "?"
        clubs[team] = clubs.get(team, 0) + 1
    for team, count in sorted(clubs.items()):
        if count > MAX_PER_CLUB:
            errors.append(
                f"{team} has {count} players in the squad "
                f"(maximum {MAX_PER_CLUB} per club)."
            )
    return errors


def validate_xi(xi_names, squad, formation):
    """Check an 11-player starting XI: all players in the squad,
    the formation's position counts, and a goalkeeper in goal.
    Returns a list of error strings (empty when the XI is valid)."""
    errors = []
    if formation not in FORMATIONS:
        return [f"Unknown formation '{formation}'."]
    if len(xi_names) != 11:
        errors.append(f"The starting XI has {len(xi_names)} players, not 11.")
    if len(set(xi_names)) != len(xi_names):
        errors.append("The starting XI has a player twice.")
    by_name = {p.get("name"): p for p in squad}
    for name in xi_names:
        if name not in by_name:
            errors.append(f"{name} is in the XI but not in the squad.")
    counts = {"G": 0, "D": 0, "M": 0, "F": 0}
    for name in xi_names:
        player = by_name.get(name)
        if player is None:
            continue
        pos = _norm_position(player)
        if pos in counts:
            counts[pos] += 1
    want = {pos: FORMATIONS[formation][pos] for pos in ("G", "D", "M", "F")}
    for pos in ("G", "D", "M", "F"):
        if counts[pos] != want[pos]:
            errors.append(
                f"The {formation} needs {want[pos]} "
                f"{'goalkeeper' if pos == 'G' else 'defender' if pos == 'D' else 'midfielder' if pos == 'M' else 'forward'}"
                f"{'s' if want[pos] > 1 else ''} but the XI has {counts[pos]}."
            )
    return errors


def free_transfers(prev_record):
    """Free transfers available for a matchday, from the previous
    matchday's record (or None for the first recorded matchday).

    `prev_record` is a dict with "transfers_used" (free transfers
    consumed that matchday — the number of transfers made, capped
    at the free allowance), "free_available" and "chip" (None,
    "wildcard" or "limitless"). Base is 2; one unused free transfer
    rolls over, so a matchday where fewer free transfers were used
    than were available banks one extra for the next matchday.
    A chip matchday banks nothing — every transfer there was free
    already, so there is no unused free transfer to roll over."""
    if not prev_record:
        return FREE_TRANSFERS
    if prev_record.get("chip"):
        return FREE_TRANSFERS
    used = int(prev_record.get("transfers_used") or 0)
    available = int(prev_record.get("free_available") or FREE_TRANSFERS)
    rolled = MAX_ROLLED if used < available else 0
    return FREE_TRANSFERS + rolled


def transfer_cost(n_transfers, free_available, chip=None):
    """Points a matchday's transfers cost: each transfer beyond the
    free allowance costs 4 points. A Wildcard or Limitless chip
    makes every transfer that matchday free."""
    if chip in CHIPS:
        return 0
    extra = max(0, int(n_transfers) - int(free_available))
    return extra * EXTRA_TRANSFER_COST


def projected_total(xi_points, captain_points):
    """Projected matchday total for a starting XI: the XI's points
    plus the captain's points again (the captain scores double).
    `xi_points` is the sum of the XI's expected points and
    `captain_points` the captain's expected points."""
    return round(float(xi_points) + float(captain_points), 2)


def apply_transfer(squad, out_name, in_player):
    """Return a new squad list with `out_name` replaced by
    `in_player` (a dict with "name", "position", "team"). The
    incoming player must play the same position as the outgoing
    one; raises ValueError otherwise. The original list is not
    changed."""
    out = next((p for p in squad if p.get("name") == out_name), None)
    if out is None:
        raise ValueError(f"{out_name} is not in the squad.")
    if _norm_position(in_player) != _norm_position(out):
        raise ValueError(
            f"{in_player.get('name')} is a "
            f"{_norm_position(in_player)}; {out_name} is a "
            f"{_norm_position(out)} — transfers are like for like."
        )
    if any(p.get("name") == in_player.get("name") for p in squad):
        raise ValueError(f"{in_player.get('name')} is already in the squad.")
    return [in_player if p.get("name") == out_name else p for p in squad]


def suggest_transfers(squad, pool, xi_names, limit=5):
    """Transfer suggestions measured against the user's own squad:
    for each starting-XI player, the best same-position player in
    `pool` who is not in the squad and projects higher. Returns a
    list of {"out", "in", "gain", "in_points", "out_points",
    "in_team", "in_doubt"} sorted by gain, highest first.

    `pool` entries are dicts with "player", "position", "team",
    "expected_points" and optional "injury_status" (OUT players
    never appear in the pool — the export excludes them). DOUBT
    players are suggested only if they still project higher, and
    are flagged so the dashboard can show the doubt. A suggestion
    never breaks the 3-per-club rule: a candidate whose club would
    reach 4 players in the squad (after the outgoing player leaves)
    is skipped.

    Gain is measured against the best option already owned at
    that position — the starter or the best bench cover — not
    the starter alone: if the bench forward already projects
    above the starter, starting him is free and a transfer only
    gains the excess over him. Gain is one matchday, gross:
    before any -4 transfer cost and before captain effects."""
    in_squad = {p.get("name") for p in squad}
    points = {}
    for entry in pool:
        points[entry["player"]] = entry
    suggestions = []
    for name in xi_names:
        mine = points.get(name)
        if mine is None:
            continue
        pos = (mine.get("position") or "").upper()
        # Club counts after the outgoing player leaves the squad.
        clubs = {}
        for player in squad:
            if player.get("name") == name:
                continue
            team = player.get("team") or "?"
            clubs[team] = clubs.get(team, 0) + 1
        best = None
        for entry in pool:
            if entry["player"] in in_squad:
                continue
            if (entry.get("position") or "").upper() != pos:
                continue
            if clubs.get(entry.get("team") or "?", 0) >= MAX_PER_CLUB:
                continue
            disc = entry.get("discipline") or {}
            if disc.get("suspended"):
                continue
            if entry.get("injury_status") in ("OUT", "SUSPENDED"):
                # The export pool excludes them; a pool handed in
                # from elsewhere must not suggest a ruled-out
                # player as the upgrade.
                continue
            if best is None or entry["expected_points"] > best["expected_points"]:
                best = entry
        if best is None:
            continue
        bench_best = None
        for player in squad:
            if player.get("name") in xi_names:
                continue
            entry = points.get(player.get("name"))
            if entry is None:
                continue
            if (entry.get("position") or "").upper() != pos:
                continue
            if (bench_best is None
                    or entry["expected_points"]
                    > bench_best["expected_points"]):
                bench_best = entry
        baseline = mine["expected_points"]
        bench_name = None
        if (bench_best is not None
                and bench_best["expected_points"] > baseline):
            baseline = bench_best["expected_points"]
            bench_name = bench_best["player"]
        gain = round(best["expected_points"] - baseline, 2)
        if gain <= 0:
            continue
        suggestions.append(
            {
                "out": name,
                "in": best["player"],
                "gain": gain,
                "in_points": best["expected_points"],
                "out_points": mine["expected_points"],
                "in_team": best["team"],
                "in_doubt": best.get("injury_status") == "DOUBT",
                "baseline_points": baseline,
                "bench_alternative": bench_name,
            }
        )
    suggestions.sort(key=lambda s: s["gain"], reverse=True)
    return suggestions[:limit]
