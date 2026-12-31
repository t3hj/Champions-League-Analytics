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
    position = player.get("position")
    return position.upper() if isinstance(position, str) else ""


def _known_club(team):
    """A club label that can be counted against the cap. The
    export writes "?" for a club it does not know; counting
    every "?" as one club failed a legal squad (and blocked
    every unknown-club transfer suggestion) for a data gap,
    the same merge the XI cap was fixed for."""
    return team if isinstance(team, str) and team and team != "?" else None


def _identity(player):
    """Who a squad/pool entry is. Names collide — two Pedrinhos
    play in this competition — so identity is the player id
    when carried, else name plus club. Name alone called the
    second Pedrinho a duplicate and a transfer out replaced
    both of them."""
    player_id = player.get("player_id") or player.get("id")
    if player_id:
        return ("id", str(player_id))
    # Without an id, name alone: the same name at another club
    # may be the same player after a transfer, and treating him
    # as a second footballer would duplicate him.
    name = player.get("name") or player.get("player")
    return ("name", name)


def _same_player(a, b):
    a_id = a.get("player_id") or a.get("id")
    b_id = b.get("player_id") or b.get("id")
    if a_id and b_id:
        # Two different ids are two footballers, even with the
        # same name: the name fallback below called the second
        # Pedrinho "already in the squad" and blocked the swap.
        return str(a_id) == str(b_id)
    if _identity(a) == _identity(b):
        return True
    # One side may carry an id the other lacks; name plus club
    # still identifies the same footballer.
    a_name = a.get("name") or a.get("player")
    b_name = b.get("name") or b.get("player")
    return bool(a_name) and a_name == b_name


def validate_squad(squad):
    """Check a 15-player squad against the league-phase rules.
    `squad` is a list of dicts with "name", "position" and "team".
    Returns a list of error strings (empty when the squad is valid).
    Budget is deliberately not checked — there are no real prices."""
    errors = []
    identities = [_identity(p) for p in squad]
    if len(identities) != len(set(identities)):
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
        team = _known_club(player.get("team"))
        if team:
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
    if prev_record.get("chip") in CHIPS:
        return FREE_TRANSFERS
    try:
        used = max(0, int(prev_record.get("transfers_used") or 0))
        available = int(
            prev_record.get("free_available") or FREE_TRANSFERS)
    except (TypeError, ValueError, OverflowError):
        return FREE_TRANSFERS
    available = max(0, min(FREE_TRANSFERS + MAX_ROLLED, available))
    rolled = MAX_ROLLED if used < available else 0
    return FREE_TRANSFERS + rolled


def transfer_cost(n_transfers, free_available, chip=None):
    """Points a matchday's transfers cost: each transfer beyond the
    free allowance costs 4 points. A Wildcard or Limitless chip
    makes every transfer that matchday free."""
    if chip in CHIPS:
        return 0
    try:
        extra = max(0, max(0, int(n_transfers))
                    - max(0, int(free_available)))
    except (TypeError, ValueError, OverflowError):
        extra = 0
    return extra * EXTRA_TRANSFER_COST


def projected_total(xi_points, captain_points):
    """Projected matchday total for a starting XI: the XI's points
    plus the captain's points again (the captain scores double).
    `xi_points` is the sum of the XI's expected points and
    `captain_points` the captain's expected points."""
    import math

    try:
        total = float(xi_points) + float(captain_points)
    except (TypeError, ValueError):
        return 0.0
    return round(total, 2) if math.isfinite(total) else 0.0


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
    if any(_same_player(p, in_player) for p in squad):
        raise ValueError(f"{in_player.get('name')} is already in the squad.")
    replaced = []
    done = False
    for player in squad:
        if not done and player.get("name") == out_name:
            replaced.append(in_player)
            done = True
        else:
            replaced.append(player)
    return replaced


def suggest_transfers(squad, pool, xi_names, limit=5):
    """Transfer suggestions measured against the user's own squad:
    for each starting-XI player, the best same-position player in
    `pool` who is not in the squad and projects higher. Returns a
    list of {"out", "in", "gain", "in_points", "out_points",
    "in_team", "in_doubt"} sorted by gain, highest first.

    `pool` entries are dicts with "player", "position", "team",
    "expected_points" and optional "injury_status" (OUT players
    never appear in the pool — the export excludes them, which is
    exactly why a starter missing from the pool still gets a
    suggestion: he is the player who most needs replacing, and
    skipping him left the injured starter with no suggestion at
    all. His baseline is the bench cover, or zero). DOUBT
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
    import math

    def _points(entry):
        try:
            value = float(entry.get("expected_points"))
        except (TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None

    # Identity, not name alone: two Pedrinhos at different clubs
    # are two footballers. Keying the pool by name let the second
    # overwrite the first, so the starter was priced as his
    # namesake and neither could ever be suggested.
    def _pool_id(entry):
        return entry.get("player_id") or entry.get("id")

    def _matches(squad_player, entry):
        squad_id = squad_player.get("player_id") or squad_player.get("id")
        entry_id = _pool_id(entry)
        if squad_id and entry_id:
            return str(squad_id) == str(entry_id)
        name = squad_player.get("name") or squad_player.get("player")
        if name != entry.get("player"):
            return False
        # No ids to separate them: same name at a different club
        # is a different player when both clubs are known.
        squad_team = squad_player.get("team")
        entry_team = entry.get("team")
        return not (squad_team and entry_team
                    and squad_team != entry_team)

    def _pool_entry_for(squad_player):
        for entry in pool:
            if _points(entry) is not None and _matches(squad_player, entry):
                return entry
        return None

    # The XI as squad entries (first name match each), so a
    # same-name bench player still counts as bench cover.
    xi_entries = []
    for xi_name in xi_names:
        match = next(
            (p for p in squad
             if (p.get("name") or p.get("player")) == xi_name
             and p not in xi_entries), None)
        if match is not None:
            xi_entries.append(match)
    def _ruled_out(entry):
        disc = entry.get("discipline")
        return (
            entry.get("injury_status") in ("OUT", "SUSPENDED")
            or (isinstance(disc, dict) and disc.get("suspended"))
        )

    suggestions = []
    for name in xi_names:
        starter = next(
            (p for p in squad
             if (p.get("name") or p.get("player")) == name), None)
        mine = (_pool_entry_for(starter) if starter is not None
                else next((e for e in pool
                           if e.get("player") == name
                           and _points(e) is not None), None))
        if mine is None and starter is None:
            continue
        # A starter with no pool entry (ruled out, no fixture, or
        # an eliminated club — the export pool excludes all
        # three) projects zero this matchday; his position comes
        # from the squad entry. A ruled-out starter handed in
        # with a projection is zero too: he cannot score it.
        out_points = (
            0.0 if mine is None or _ruled_out(mine)
            else _points(mine))
        pos = _norm_position(mine) if mine is not None else (
            _norm_position(starter))
        if pos not in SQUAD_COUNTS:
            continue
        # Club counts after the outgoing player leaves the squad:
        # only him, not every squad player who shares his name.
        clubs = {}
        for player in squad:
            if player is starter:
                continue
            team = _known_club(player.get("team"))
            if team:
                clubs[team] = clubs.get(team, 0) + 1
        best = None
        for entry in pool:
            if _points(entry) is None:
                continue
            if any(_matches(p, entry) for p in squad):
                continue
            if _norm_position(entry) != pos:
                continue
            entry_club = _known_club(entry.get("team"))
            if entry_club and clubs.get(entry_club, 0) >= MAX_PER_CLUB:
                continue
            if _ruled_out(entry):
                # The export pool excludes them; a pool handed in
                # from elsewhere must not suggest a ruled-out
                # player as the upgrade.
                continue
            # Parsed points, not the raw field: a string "9.0"
            # in the pool crashed the comparison against a
            # float, and the gain arithmetic after it.
            if best is None or _points(entry) > _points(best):
                best = entry
        if best is None:
            continue
        bench_best = None
        for player in squad:
            if any(player is xi_player for xi_player in xi_entries):
                continue
            entry = _pool_entry_for(player)
            if entry is None or _ruled_out(entry):
                # Ruled-out bench cover is not cover: starting
                # him is not free, it is impossible, and pricing
                # the transfer against his projection hid the
                # gain from replacing the starter.
                continue
            if _norm_position(entry) != pos:
                continue
            if (bench_best is None
                    or _points(entry) > _points(bench_best)):
                bench_best = entry
        baseline = out_points
        bench_name = None
        if bench_best is not None and _points(bench_best) > baseline:
            baseline = _points(bench_best)
            bench_name = bench_best["player"]
        gain = round(_points(best) - baseline, 2)
        if gain <= 0:
            continue
        suggestions.append(
            {
                "out": name,
                "out_id": (str(starter.get("player_id")
                               or starter.get("id"))
                           if starter is not None
                           and (starter.get("player_id")
                                or starter.get("id")) else None),
                "in": best["player"],
                "in_id": (str(_pool_id(best))
                          if _pool_id(best) else None),
                "gain": gain,
                "in_points": _points(best),
                "out_points": out_points,
                "in_team": best["team"],
                "in_doubt": best.get("injury_status") == "DOUBT",
                "baseline_points": baseline,
                "bench_alternative": bench_name,
            }
        )
    suggestions.sort(key=lambda s: s["gain"], reverse=True)
    try:
        limit = max(0, int(limit))
    except (TypeError, ValueError, OverflowError):
        limit = 0
    return suggestions[:limit]
