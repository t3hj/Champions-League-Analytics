"""UCL Fantasy team rules — the source of truth for the dashboard's
"My UCL Fantasy team" feature.

Rules verified against UEFA's official Fantasy rules page
(gaming.uefa.com, 2026/27):

- Squad: 15 players — 2 goalkeepers, 5 defenders, 5 midfielders,
  3 forwards. Budget €100m (rising to €105m from Matchday 9).
- Players per club by stage: 3 in the league phase (MD1-8),
  4 in the play-offs and round of 16 (MD9-12), 5 in the
  quarter-finals (MD13-14), 6 in the semi-finals (MD15-16)
  and 8 in the final (MD17).
- Starting XI: 11 players in a valid formation — 1 goalkeeper, at
  least 3 defenders, at least 2 midfielders, at least 1 forward.
- Free transfers by matchday: unlimited before MD1, MD9 and
  MD11; 2 per league-phase matchday with at most 1 unused
  rolling over; then 2 (MD10), 3 (MD12), 5 (MD13), 3 (MD14),
  5 (MD15), 3 (MD16) and 5 (MD17), with no rollover once
  the knockout stage starts. Each extra transfer costs 4.
- The captain's points are doubled. The captain can be switched
  between the Tuesday and Wednesday games of a matchday — only the
  player holding the armband at the end of the matchday scores double.
- Chips, each usable once per season and never on MD1, MD9
  or MD11 (the unlimited-transfer matchdays): Wildcard
  (unlimited transfers for one matchday, budget still
  applies) and Limitless (unlimited transfers for one
  matchday, no budget limit).

Budget is NOT enforced here: UEFA publishes no Fantasy prices
through any API, and this project never invents prices, so the
squad builder checks positions and the per-club cap only. The
Limitless chip's "no budget" benefit is therefore moot in this tool
and is noted as such wherever chips are shown.

The functions here work on plain dicts so the dashboard JavaScript
can mirror them exactly, and so the state can be stored as one
versioned JSON object (see the "My UCL Fantasy team" section of the
README for the state shape and the sync plan).
"""

import re

from .models import canonical_id, club_key, name_key, plain_number
from .points import canonical_position as _canonical_position
from .xi import (
    FORMATIONS, canonical_formation,
    max_per_club_for_matchday)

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
    # "GK" was an unknown position here while the points and
    # projection models priced it as a goalkeeper, so a GK
    # could not be transferred in for a G.
    if not isinstance(player, dict):
        return ""
    position = player.get("position")
    if not isinstance(position, str):
        return ""
    return _canonical_position(position) or ""


def _count(value):
    """A whole non-negative count, or None. True spent a free
    transfer and 2.9 transfers cost as 2."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value >= 0 else None
    if isinstance(value, str):
        text = value.strip()
        # "²".isdigit() is True but int() rejects it, and a
        # 5000-digit string crashes int() on the conversion
        # limit: a corrupt count is None, never a traceback
        # out of transfer_cost/free_transfers/suggest.
        # ASCII only: an Arabic-digit "١٠" spent ten
        # transfers for a 32-point hit no manager took.
        if text.isascii() and text.isdecimal() \
                and len(text) <= 18:
            return int(text)
        return None
    return value if isinstance(value, int) and value >= 0 else None


def _plain_number(value):
    """A finite float from a number or a plain decimal
    string, or None (models.plain_number, the one reader:
    float() alone read "1_0" as a 10-point projection)."""
    return plain_number(value)


def _chip(value):
    # "wild-card" and "wild card" are the Wildcard: exact
    # matching charged four points a transfer for a chip
    # week and banked a free transfer after it. The label
    # forms a manager writes in notes ("Wildcard chip",
    # "limitless!", "chip: wildcard") did the same.
    if not isinstance(value, str):
        return None
    # "Played wildcard", "wildcard used", "wildcards" and
    # "wildcard (MD6)" charged four points a transfer for a
    # chip week beside "Wildcard chip". A negated note
    # ("wildcard not used") is not the chip.
    words = re.findall(r"[a-z]+", value.lower())
    if any(word in ("not", "no", "never", "unused",
                    "without") for word in words):
        return "".join(words)
    # "Wildcard week", "wildcard activated", "on
    # wildcard" and "wildcard: yes" are the same note
    # beside "played wildcard"; "LL" is Limitless beside
    # the "WC" twin.
    words = [word for word in words if word not in (
        "chip", "played", "playing", "used", "using",
        "my", "the", "md", "matchday", "gw", "gameweek",
        "week", "activated", "activate", "active", "on",
        "yes")]
    text = "".join(words)
    text = {"wildcards": "wildcard",
            "limitlesses": "limitless"}.get(text, text)
    return {"wc": "wildcard",
            "ll": "limitless"}.get(text, text)


def _players(rows):
    return [r for r in rows if isinstance(r, dict)] \
        if isinstance(rows, (list, tuple)) else []


def _known_club(team):
    """A club label that can be counted against the cap. The
    export writes "?" for a club it does not know; counting
    every "?" as one club failed a legal squad (and blocked
    every unknown-club transfer suggestion) for a data gap,
    the same merge the XI cap was fixed for."""
    if not isinstance(team, str):
        return None
    team = team.strip()
    return team if team and team != "?" else None


def _club_key(team):
    """Club identity for the cap (models.club_key): accents,
    spacing, generic FC/CF suffixes and short names ("Man
    City", "PSG") are one club, not three."""
    return club_key(_known_club(team))

def _name_key(value):
    return name_key(value)


def _player_id(player):
    # Id 0 is an id; True is not. 0 and 0.0 are the same id:
    # str() split them and the squad held him twice.
    for key in ("player_id", "id"):
        value = canonical_id(player.get(key))
        if value is not None:
            return value
    return None


def _identity(player):
    """Who a squad/pool entry is. Names collide — two Pedrinhos
    play in this competition — so identity is the player id
    when carried, else name plus club. Name alone called the
    second Pedrinho a duplicate and a transfer out replaced
    both of them."""
    if not isinstance(player, dict):
        return ("name", None)
    player_id = _player_id(player)
    if player_id is not None:
        return ("id", player_id)
    # Without an id, name alone: the same name at another club
    # may be the same player after a transfer, and treating him
    # as a second footballer would duplicate him.
    return ("name", _name_key(player.get("name") or player.get("player")))


def _same_player(a, b):
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    a_id = _player_id(a)
    b_id = _player_id(b)
    if a_id is not None and b_id is not None:
        # Two different ids are two footballers, even with the
        # same name: the name fallback below called the second
        # Pedrinho "already in the squad" and blocked the swap.
        return a_id == b_id
    a_name = _name_key(a.get("name") or a.get("player"))
    b_name = _name_key(b.get("name") or b.get("player"))
    if not a_name or a_name != b_name:
        return False
    # Name alone when an id is missing on either side: the
    # same name at another club may be the same player after
    # a transfer with a stale squad label, and duplicating
    # him is worse than blocking a namesake. With ids on
    # both sides (above) namesakes are told apart exactly.
    return True


def validate_squad(squad, matchday=None):
    """Check a 15-player squad against the rules for a
    matchday (the per-club cap rises by stage; unknown
    keeps the league-phase cap).
    `squad` is a list of dicts with "name", "position" and "team".
    Returns a list of error strings (empty when the squad is valid).
    Budget is deliberately not checked — there are no real prices."""
    club_cap = max_per_club_for_matchday(matchday)
    errors = []
    if not isinstance(squad, (list, tuple)):
        return ["The squad is not a list of players."]
    if any(not isinstance(p, dict) for p in squad):
        errors.append("The squad has a corrupt player row.")
    squad = _players(squad)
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
        # A nameless row validated as a squad player: nothing
        # could name him in an XI, a transfer or a suggestion.
        if not _name_key(player.get("name") or player.get("player")):
            errors.append("The squad has a player with no name.")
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
    labels = {}
    for player in squad:
        key = _club_key(player.get("team"))
        if key:
            clubs[key] = clubs.get(key, 0) + 1
            labels.setdefault(key, _known_club(player.get("team")))
    for key, count in sorted(clubs.items()):
        team = labels[key]
        if count > club_cap:
            errors.append(
                f"{team} has {count} players in the squad "
                f"(maximum {club_cap} per club)."
            )
    return errors


def validate_xi(xi_names, squad, formation):
    """Check an 11-player starting XI: all players in the squad,
    the formation's position counts, and a goalkeeper in goal.
    Returns a list of error strings (empty when the XI is valid)."""
    errors = []
    canonical = canonical_formation(formation)
    if canonical is None:
        return [f"Unknown formation '{formation}'."]
    formation = canonical
    if not isinstance(xi_names, (list, tuple)) or any(
            not isinstance(n, str) for n in xi_names):
        return ["The starting XI is not a list of player names."]
    squad = _players(squad)
    if len(xi_names) != 11:
        errors.append(f"The starting XI has {len(xi_names)} players, not 11.")
    # Names as identity, normalised: "Pedrinho" and
    # " pedrinho" in one XI is one player twice, and either
    # spelling finds him in the squad. But two Pedrinhos in
    # the squad are two footballers: keying the XI lookup
    # on the first namesake counted the forward Pedrinho
    # in a 5-3-2 the defender Pedrinho was starting in,
    # rejected the legal XI naming both, and called the
    # second one a duplicate. Each XI name is assigned a
    # distinct squad namesake, choosing the assignment
    # that best fits the formation.
    by_name = {}
    for player in squad:
        key = _name_key(player.get("name") or player.get("player"))
        if key:
            by_name.setdefault(key, []).append(player)
    name_keys = [_name_key(n) for n in xi_names]
    for key in set(name_keys):
        if key and name_keys.count(key) > len(by_name.get(key, [])):
            errors.append("The starting XI has a player twice.")
            break
    for name in xi_names:
        # A blank XI name matched the nameless squad row on
        # their shared None key and started nobody.
        if not _name_key(name) or _name_key(name) not in by_name:
            errors.append(f"{name} is in the XI but not in the squad.")
    want = {pos: FORMATIONS[formation][pos] for pos in ("G", "D", "M", "F")}
    entries = [by_name[key] for key in name_keys
               if key and key in by_name]
    entries.sort(key=len)
    best = {"score": -1, "counts": {"G": 0, "D": 0, "M": 0, "F": 0}}

    def _assign(index, used, counts):
        score = sum(min(counts[pos], want[pos]) for pos in counts)
        if score + (len(entries) - index) <= best["score"]:
            return
        if index == len(entries):
            if score > best["score"]:
                best["score"] = score
                best["counts"] = dict(counts)
            return
        tried = set()
        for player in entries[index]:
            if id(player) in used:
                continue
            pos = _norm_position(player)
            # Namesakes at one position are interchangeable
            # for the counts; trying each multiplies the
            # search without changing any outcome.
            if pos in tried:
                continue
            tried.add(pos)
            used.add(id(player))
            if pos in counts:
                counts[pos] += 1
            _assign(index + 1, used, counts)
            if pos in counts:
                counts[pos] -= 1
            used.discard(id(player))
        # No namesake left for this slot (the duplicate
        # error above already says so): count the rest.
        if all(id(player) in used for player in entries[index]):
            _assign(index + 1, used, counts)

    _assign(0, set(), {"G": 0, "D": 0, "M": 0, "F": 0})
    counts = best["counts"]
    for pos in ("G", "D", "M", "F"):
        if counts[pos] != want[pos]:
            errors.append(
                f"The {formation} needs {want[pos]} "
                f"{'goalkeeper' if pos == 'G' else 'defender' if pos == 'D' else 'midfielder' if pos == 'M' else 'forward'}"
                f"{'s' if want[pos] > 1 else ''} but the XI has {counts[pos]}."
            )
    return errors


# Free-transfer allowance by matchday (UEFA's table).
# None is unlimited: before MD1, MD9 and MD11 everyone
# rebuilds free. Knockout allowances do not roll over.
FREE_TRANSFERS_BY_MATCHDAY = {
    1: None, 9: None, 10: 2, 11: None, 12: 3, 13: 5,
    14: 3, 15: 5, 16: 3, 17: 5,
}
# Chips cannot be played on the unlimited matchdays.
CHIP_BARRED_MATCHDAYS = (1, 9, 11)


def _whole_matchday(matchday):
    # Range before float(): a huge int matchday crashed
    # float() with OverflowError instead of reading unknown.
    if isinstance(matchday, bool) \
            or not isinstance(matchday, (int, float)) \
            or not 1 <= matchday <= 17 \
            or not float(matchday).is_integer():
        return None
    return int(matchday)


def chip_allowed(chip, matchday):
    """Whether a chip may be played on a matchday. MD1,
    MD9 and MD11 already give everyone unlimited
    transfers, so UEFA bars both chips there; the
    dashboard offered (and burned) them anyway."""
    if _chip(chip) not in CHIPS:
        return False
    # An unknown matchday is not a matchday known to be
    # unbarred: None was "not in (1, 9, 11)", so a corrupt
    # or missing matchday offered (and could burn) a chip
    # on a week UEFA may bar it. Fail closed, as the
    # per-club cap does for an unknown matchday.
    whole = _whole_matchday(matchday)
    return whole is not None \
        and whole not in CHIP_BARRED_MATCHDAYS


def free_transfers(prev_record, matchday=None):
    """Free transfers available for a matchday, from the previous
    matchday's record (or None for the first recorded matchday).
    None means unlimited (before MD1, MD9 and MD11).

    `prev_record` is a dict with "transfers_used" (free transfers
    consumed that matchday — the number of transfers made, capped
    at the free allowance), "free_available" and "chip" (None,
    "wildcard" or "limitless"). In the league phase base is 2
    and one unused free transfer rolls over, so a matchday
    where fewer free transfers were used than were available
    banks one extra for the next matchday. A chip matchday
    banks nothing — every transfer there was free already,
    so there is no unused free transfer to roll over.
    Knockout matchdays have their own allowance (up to 5)
    and no rollover: pricing MD13 at the league 2+1
    charged -8 for five transfers UEFA gives free."""
    matchday = _whole_matchday(matchday)
    if matchday in FREE_TRANSFERS_BY_MATCHDAY:
        return FREE_TRANSFERS_BY_MATCHDAY[matchday]
    if matchday == 2:
        # MD1 was unlimited, not a 2-transfer allowance
        # with one unused to roll into MD2.
        return FREE_TRANSFERS
    if not isinstance(prev_record, dict) or not prev_record:
        return FREE_TRANSFERS
    if _chip(prev_record.get("chip")) in CHIPS:
        return FREE_TRANSFERS
    used = _count(prev_record.get("transfers_used"))
    # free_available=0 is a real record, not a missing one:
    # `or FREE_TRANSFERS` turned it into 2 and banked a third
    # free transfer that was never earned.
    raw_available = prev_record.get("free_available")
    available = (FREE_TRANSFERS if raw_available is None
                 else _count(raw_available))
    if used is None or available is None:
        return FREE_TRANSFERS
    available = max(0, min(FREE_TRANSFERS + MAX_ROLLED, available))
    rolled = MAX_ROLLED if used < available else 0
    return FREE_TRANSFERS + rolled


def transfer_cost(n_transfers, free_available, chip=None):
    """Points a matchday's transfers cost: each transfer beyond the
    free allowance costs 4 points. A Wildcard or Limitless chip
    makes every transfer that matchday free, as does an
    unlimited allowance (free_available None, MD1/9/11)."""
    if _chip(chip) in CHIPS or free_available is None:
        return 0
    transfers = _count(n_transfers)
    free = _count(free_available)
    if transfers is None or free is None:
        # Corrupt counts price at 0 (the established contract),
        # but they no longer truncate into a plausible cost:
        # 2.9 transfers used to cost as 2.
        return 0
    # More free transfers than the largest allowance (5,
    # the quarter/semi/final first legs) is corrupt state,
    # not a free matchday: free_available=99 priced five
    # transfers at nothing, and capping at the league
    # 2+1 charged for knockout transfers given free.
    free = min(free, max(
        value for value in FREE_TRANSFERS_BY_MATCHDAY.values()
        if value is not None))
    return max(0, transfers - free) * EXTRA_TRANSFER_COST


def projected_total(xi_points, captain_points):
    """Projected matchday total for a starting XI: the XI's points
    plus the captain's points again (the captain scores double).
    `xi_points` is the sum of the XI's expected points and
    `captain_points` the captain's expected points."""
    xi = _plain_number(xi_points)
    captain = _plain_number(captain_points)
    if xi is None or captain is None:
        return 0.0
    return round(xi + captain, 2)


def apply_transfer(squad, out_name, in_player, matchday=None):
    """Return a new squad list with `out_name` replaced by
    `in_player` (a dict with "name", "position", "team"). The
    incoming player must play the same position as the outgoing
    one; raises ValueError otherwise. The original list is not
    changed."""
    squad = _players(squad)
    if not isinstance(in_player, dict):
        raise ValueError("The incoming player is not a player record.")
    if not _name_key(in_player.get("name") or in_player.get("player")):
        raise ValueError("The incoming player has no name.")
    candidates = [
        p for p in squad
        if _name_key(p.get("name") or p.get("player"))
        and _name_key(p.get("name") or p.get("player"))
        == _name_key(out_name)]
    # Two Pedrinhos, a forward and a defender: selling the
    # defender for a defender was refused because the first
    # namesake is a forward. The incoming position says
    # which namesake is leaving; with no position match
    # (or several) the first namesake goes, as before.
    out = next(
        (p for p in candidates
         if _norm_position(p)
         and _norm_position(p) == _norm_position(in_player)),
        candidates[0] if candidates else None)
    if out is None:
        raise ValueError(f"{out_name} is not in the squad.")
    # Two unknown positions compared equal and passed: a
    # positionless player transferred in for a positionless
    # player, and the squad validator only found it later.
    if not _norm_position(out) or \
            _norm_position(in_player) != _norm_position(out):
        raise ValueError(
            f"{in_player.get('name')} is a "
            f"{_norm_position(in_player)}; {out_name} is a "
            f"{_norm_position(out)} — transfers are like for like."
        )
    if any(_same_player(p, in_player) for p in squad):
        raise ValueError(f"{in_player.get('name')} is already in the squad.")
    # The club cap binds the resulting squad: apply_transfer
    # happily built a four-from-one-club squad and left the
    # breach for a later validation to find.
    in_club = _known_club(in_player.get("team"))
    if in_club:
        club_count = sum(
            1 for p in squad
            if p is not out
            and _club_key(p.get("team")) == _club_key(in_club))
        club_cap = max_per_club_for_matchday(matchday)
        if club_count >= club_cap:
            raise ValueError(
                f"That would be {club_count + 1} players from "
                f"{in_club} (maximum {club_cap} per club).")
    return [in_player if player is out else player
            for player in squad]


def suggest_transfers(squad, pool, xi_names, limit=5,
                      matchday=None):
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
    never breaks the stage per-club cap: a candidate whose club
    would pass it in the squad (after the outgoing player
    leaves) is skipped.

    Gain is measured against the best option already owned for
    that XI spot — the starter or the best bench cover who can
    take it, at another position too when the formation change
    stays legal — not the starter alone: if the bench forward
    already projects above the starter, starting him is free
    and a transfer only gains the excess over him. Gain is one matchday, gross of
    any -4 transfer cost, and includes the captain effect: a
    signing who takes the armband gains his excess over the
    captain he replaces as well as over the man he replaces.
    Left out, a 9-point star replacing a 4-point forward
    (captain copy worth +1 over the current 8-point captain)
    ranked below a 7.5-point defender replacing a 2-point one,
    though the star move scores more. The Tuesday-to-Wednesday
    captain-switch option is still not priced.

    With a full legal squad and XI handed in, gain is exact:
    the best XI-plus-captain total the squad can field after
    the transfer, minus the best it can field before it,
    re-optimised over every formation. The bench-cover
    formula above is not that number: a 6-point signing for a
    2-point forward, with a 7-point bench midfielder as cover,
    read as no gain at all, when starting both the signing
    and the bench man (dropping a 3-point midfielder) gains
    a point. A partial squad or XI keeps the bench-cover
    formula, which is all the handed-in data can price."""
    club_cap = max_per_club_for_matchday(matchday)

    def _points(entry):
        if not isinstance(entry, dict):
            return None
        value = _plain_number(entry.get("expected_points"))
        # Past any real projection is corrupt, and 1e308
        # priced a transfer gain of infinity.
        return value if value is not None and abs(value) <= 100 \
            else None

    squad = _players(squad)
    pool = [e for e in _players(pool)
            if _name_key(e.get("player"))]
    if not isinstance(xi_names, (list, tuple)):
        return []
    # A duplicated XI name suggested the same transfer twice.
    # Spellings are identity here too: " pedrínho" in the XI
    # found no starter beside squad "Pedrinho" and got no
    # suggestion at all, and the two spellings together
    # suggested his transfer twice. Resolve each XI name to
    # the squad player it names (first unmatched namesake)
    # and dedupe on that player, not the name: two Pedrinhos
    # starting together collapsed into one XI slot, so the
    # second namesake never got a suggestion and his points
    # vanished from the captain baseline.
    xi_slots = []
    claimed = set()
    seen_slots = set()
    for raw_name in xi_names:
        if not isinstance(raw_name, str):
            continue
        match = next(
            (p for p in squad
             if id(p) not in claimed
             and _name_key(p.get("name") or p.get("player"))
             and _name_key(p.get("name") or p.get("player"))
             == _name_key(raw_name)), None)
        if match is not None:
            claimed.add(id(match))
            slot = (match.get("name") or match.get("player"),
                    match)
            key = ("squad", id(match))
        else:
            slot = (raw_name, None)
            key = ("name", _name_key(raw_name))
        if key in seen_slots:
            continue
        seen_slots.add(key)
        xi_slots.append(slot)

    # Identity, not name alone: two Pedrinhos at different clubs
    # are two footballers. Keying the pool by name let the second
    # overwrite the first, so the starter was priced as his
    # namesake and neither could ever be suggested.
    def _pool_id(entry):
        return _player_id(entry)

    def _matches(squad_player, entry):
        squad_id = _player_id(squad_player)
        entry_id = _pool_id(entry)
        if squad_id is not None and entry_id is not None:
            return squad_id == entry_id
        name = _name_key(
            squad_player.get("name") or squad_player.get("player"))
        if not name or name != _name_key(entry.get("player")):
            return False
        # No ids to separate them: same name at a different club
        # is a different player when both clubs are known.
        squad_team = _club_key(squad_player.get("team"))
        entry_team = _club_key(entry.get("team"))
        return not (squad_team and entry_team
                    and squad_team != entry_team)

    def _status_norm(entry):
        status = entry.get("injury_status")
        if not isinstance(status, str):
            return ""
        return " ".join(status.strip().upper()
                        .replace("-", " ").replace("_", " ")
                        .strip("().[]:").split())

    def _ruled_out(entry):
        disc = entry.get("discipline")
        status = _status_norm(entry)
        # Lowercase "out" was suggested as the upgrade, and a
        # suspended flag of "false" (text) ruled a fit player
        # out by truthiness. The spelled-out forms were
        # suggested too: "injured", "Out injured",
        # "Suspended (1 match)", "banned", "unavailable" and
        # "not in squad" are the same ruling-out as OUT /
        # SUSPENDED, while a recovered/not-injured spelling
        # is the opposite and stays suggestible.
        if status.startswith(("NOT INJURED", "NOT SUSPENDED",
                              "NOT RULED OUT", "NO LONGER",
                              "RECOVERED", "BACK FROM",
                              "AVAILABLE", "FIT", "NO INJURY",
                              "INJURY FREE", "BAN APPEAL",
                              "APPEAL SUCCESSFUL",
                              "OUT OF FAVOUR", "OUT OF FAVOR",
                              "OUT OF FORM",
                              # Playing through an injury is
                              # a doubt, not a ruling-out:
                              # the INJURY suffix vetoed a
                              # man who is playing. Absent
                              # from training is a doubt
                              # beside absent.
                              "PLAYING THROUGH",
                              "ABSENT FROM TRAINING",
                              # A ban risk is not a ban: "one
                              # yellow from ban" and "close to
                              # a ban" were vetoed by the BAN
                              # suffix, so a fit player who can
                              # play this matchday was never
                              # suggested at all.
                              "ONE YELLOW", "ONE BOOKING",
                              "ONE CARD", "CLOSE TO A BAN",
                              "AT RISK OF", "BAN RISK",
                              "SUSPENSION RISK",
                              "RISK OF A BAN",
                              "RISK OF SUSPENSION",
                              # "Just back from injury" and
                              # "cleared of injury" were
                              # vetoed by the INJURY suffix:
                              # a returning/cleared man is
                              # available (a doubt below),
                              # not ruled out.
                              "JUST BACK", "CLEARED",
                              "RETURN FROM",
                              "RETURNED FROM")):
            ruled = False
        else:
            # A setback/tear, a tournament or personal
            # absence, a sent-off/ban spelling and an
            # illness/surgery spelling were suggested as
            # the upgrade beside OUT, at the same gain.
            ruled = status in (
                "OUT", "SUSPENDED", "SUSPENSION", "BANNED",
                "BAN", "INJURED", "INJURY", "RULED OUT",
                "SIDELINED", "UNAVAILABLE", "NOT AVAILABLE",
                "NOT IN SQUAD", "NOT IN THE SQUAD",
                "INELIGIBLE", "NOT ELIGIBLE", "CUP TIED",
                "ON LOAN", "LEFT CLUB", "LEFT THE CLUB",
                "RELEASED", "RED CARD", "ILL", "SICK",
                "ABSENT", "MISSING", "NOT REGISTERED",
                "UNREGISTERED", "STILL INJURED",
                "STILL OUT", "REMAINS OUT",
                "REMAINS SIDELINED", "NOT RECOVERED",
                "FAILED TO RECOVER", "SETBACK",
                "INJURY SETBACK", "RELAPSE", "REINJURED",
                "LIMPED OFF", "STRETCHERED OFF",
                "CARRIED OFF", "WITHDRAWN INJURED",
                "SUBBED OFF INJURED", "WEEKS AWAY",
                "MONTHS AWAY", "NO RETURN DATE",
                "YET TO RETURN", "CONTINUES TO MISS OUT",
                "PERSONAL REASONS", "FAMILY REASONS",
                "BEREAVEMENT", "PATERNITY LEAVE",
                "COMPASSIONATE LEAVE",
                "INTERNATIONAL DUTY", "AFCON",
                "ASIAN CUP", "OLYMPICS", "WORLD CUP",
                "EUROS", "COPA AMERICA", "VISA ISSUES",
                "VISA ISSUE", "WORK PERMIT",
                "REGISTRATION PENDING",
                "PENDING REGISTRATION", "RETIRED",
                "FREE AGENT", "CONTRACT TERMINATED",
                "SENT OFF", "ONE MATCH BAN",
                "SERVING A BAN", "SERVING A SUSPENSION",
                "SERVING SUSPENSION", "DOPING BAN",
                "FAILED DRUG TEST", "FAILED DRUGS TEST",
                "ILLNESS", "FLU", "COVID", "CONCUSSION",
                "SURGERY", "OPERATION", "FRACTURE",
                "HOSPITALISED", "HOSPITALIZED",
                "IN A BOOT", "ON CRUTCHES", "IN A CAST",
                "SEASON OVER", "LONG TERM INJURY",
                "LONG TERM ABSENTEE", "EXPECTED TO MISS",
                "WILL MISS", "MISSES OUT",
                "FAILED FITNESS TEST",
                "OMITTED", "LEFT OUT",
                "JOINED ANOTHER CLUB",
                "LEAVING CLUB",
                # Not fit/unfit, out of contract, a leave
                # of absence, rehab and not-in-contention
                # were suggested beside OUT.
                "NOT FIT", "UNFIT", "OUT OF CONTRACT",
                "WITHOUT A CLUB", "CLUBLESS",
                "CONTRACT EXPIRED", "LEAVE OF ABSENCE",
                "EXTENDED LEAVE", "IN REHAB",
                "UNDERGOING REHAB", "IN REHABILITATION",
                "NOT IN CONTENTION", "OUT OF CONTENTION",
                "NOT INVOLVED", "DID NOT FEATURE",
                "NOT TRAVELLING", "NOT TRAVELING",
                "NO CHANCE", "ZERO CHANCE",
                "NOT YET ELIGIBLE", "YET TO BE REGISTERED",
                "REGISTRATION INCOMPLETE",
                # "Will not feature", a confirmed absence,
                # a personal leave of absence, a departure
                # and a return date still unknown were all
                # suggested as the upgrade, unflagged.
                "WILL NOT FEATURE", "WILL NOT PLAY",
                "ABSENCE CONFIRMED",
                "PERSONAL LEAVE OF ABSENCE",
                "RETURN DATE UNKNOWN",
                "BACK NEXT WEEK",
                "WILL BE MISSING",
                # No-part/sidelines/absence spellings, a
                # failed medical, a cancelled contract and
                # a travelling-squad omission were suggested
                # as the upgrade beside "will not feature".
                "WON'T PLAY", "WILL NOT BE AVAILABLE",
                "NOT GOING TO PLAY", "ON THE SIDELINES",
                "NO TIMELINE FOR RETURN", "RETURN DATE TBC",
                "INDEFINITE ABSENCE", "LONG TERM ABSENCE",
                "EXTENDED ABSENCE", "ABSENCE",
                "WILL SIT OUT", "SITTING OUT",
                "NOT IN TRAVELLING SQUAD",
                "NOT IN TRAVELING SQUAD",
                "LEFT OUT OF TRAVELLING SQUAD",
                "DID NOT TRAVEL WITH SQUAD",
                "NOT PART OF SQUAD", "DEREGISTERED",
                "CONTRACT CANCELLED", "CONTRACT CANCELED",
                "WILL PLAY NO PART", "PLAYS NO PART",
                "NO PART TO PLAY", "TAKES NO PART",
                "WILL TAKE NO PART", "MEDICALLY RULED OUT",
                "NOT MEDICALLY CLEARED",
                "NOT CLEARED TO PLAY",
                "FAILED MEDICAL",
                "SUSPENSION STARTS NOW",
                "BAN BEGINS THIS WEEK") or status.startswith((
                    "DEPARTED ", "PERSONAL LEAVE")) or (
                    status.startswith("JOINED ")
                    and status.endswith(" ON LOAN")) or status.startswith((
                    "OUT ", "SUSPENDED ", "BANNED ",
                    "RULED OUT ", "INJURED ", "TORN ",
                    "RUPTURED ", "BROKEN ", "FRACTURED ",
                    "DISLOCATED ")) or status.endswith((
                        " TEAR", " BAN"))
            # A qualified absence was suggested as the
            # upgrade beside its bare twin: "unavailable
            # for selection", "will miss out", "not
            # selected", "concussion protocol", a named
            # injury ("head injury") and an operation
            # still required. Minor/slight/carrying an
            # injury stay doubts, not rulings-out.
            # A temporal qualifier hid the bare word:
            # "sidelined until January", "absent until",
            # "missing for the match", "ill until Friday",
            # "ineligible until", "on loan until June",
            # "loaned/transferred/retired/released/
            # sacked ..." and paperwork still pending
            # were all suggested as the upgrade.
            ruled = ruled or status.startswith((
                "UNAVAILABLE ", "WILL MISS ",
                "NOT SELECTED", "CONCUSSION ",
                "SIDELINED ", "ABSENT ", "MISSING ",
                "ILL ", "SICK ", "INELIGIBLE ",
                "CUP TIED ", "ON LOAN ", "LOANED ",
                "TRANSFERRED ", "RETIRED ", "RELEASED ",
                "SACKED ", "NOT FIT", "UNFIT",
                "SET TO MISS", "EXPECTED TO MISS",
                "AWAITING VISA", "AWAITING A WORK PERMIT",
                "AWAITING WORK PERMIT",
                "AWAITING CLEARANCE",
                "AWAITING REGISTRATION",
                "AWAITING HIS VISA", "AWAITING HER VISA",
                "AWAITING INTERNATIONAL CLEARANCE",
                "WORK PERMIT PENDING", "VISA PENDING",
                "NO CHANCE", "ZERO CHANCE")) or (
                re.match(r"0\s*(?:%|PERCENT) CHANCE",
                         status) is not None) or (
                status.endswith((
                    "OPERATION REQUIRED",
                    "SURGERY REQUIRED"))) or (
                status.endswith(" INJURY") and status not in (
                    "MINOR INJURY", "SLIGHT INJURY",
                    "CARRYING AN INJURY")) or (
                # Any suspension ("two match suspension",
                # "yellow card suspension") beside any ban;
                # a lifted/served/appealed one is not, and
                # ban-risk spellings never reach here.
                status.endswith(" SUSPENSION")
                and not status.startswith((
                    "SUSPENSION LIFTED", "SUSPENSION OVER",
                    "SUSPENSION ENDED",
                    "SUSPENSION COMPLETED",
                    "SUSPENSION OVERTURNED")))
        if ruled:
            return True
        # A discipline flag under its other names, a
        # match count, a "1" string and the same flag on
        # the entry itself were suggested beside
        # {"suspended": true}.
        for source in (disc, entry):
            if not isinstance(source, dict):
                continue
            for key in ("suspended", "banned", "suspension",
                        "red_card", "sent_off", "ineligible",
                        "unavailable", "injured", "out"):
                flag = source.get(key)
                if flag is True or flag == 1 or (
                        isinstance(flag, str)
                        and flag.strip().lower()
                        in ("true", "yes", "1")):
                    return True
            for key in ("suspended_matches",
                        "matches_banned", "ban_matches",
                        "suspension_matches"):
                count = _count(source.get(key))
                if count:
                    return True
        return False

    def _is_doubt(entry):
        # "questionable" and a "fitness test" were suggested
        # unflagged beside DOUBT/DOUBTFUL, as were a named
        # strain/problem, limited training, an injury
        # scare and out-of-favour.
        status = _status_norm(entry)
        # A negated doubt is not a doubt: "no injury
        # doubt" was flagged by the DOUBT suffix. Fit or
        # available despite a knock is available, not a
        # doubt, beside its FPL spelling.
        if status.startswith(("NO ", "NOT ")) and \
                status.endswith("DOUBT"):
            return False
        if status.startswith(("FIT DESPITE ",
                              "AVAILABLE DESPITE ",
                              "CLEARED DESPITE ")):
            return False
        return status in (
            "DOUBT", "DOUBTFUL", "QUESTIONABLE",
            "FITNESS TEST", "LATE FITNESS TEST", "KNOCK",
            "UNCERTAIN", "50/50", "50 50",
            "SELECTION DOUBT", "INJURY DOUBT",
            "DEAD LEG", "CARRYING A KNOCK",
            "CARRYING AN INJURY", "PLAYING THROUGH PAIN",
            "NOT FULLY FIT", "HALF FIT",
            "LIMITED TRAINING", "MODIFIED TRAINING",
            "INDIVIDUAL TRAINING", "MISSED TRAINING",
            "AWAITING SCAN", "SCAN PENDING",
            "CLOSE TO RETURN", "NEARING RETURN",
            "COULD FEATURE", "MIGHT FEATURE",
            "PUSHING TO BE FIT", "BATTLING TO BE FIT",
            "STRUGGLING TO BE FIT", "EXPECTED BACK",
            "DUE BACK", "INJURY SCARE", "MINOR INJURY",
            "SLIGHT INJURY", "OUT OF FAVOUR",
            "OUT OF FAVOR", "TRANSFER LISTED",
            "DROPPED",
            # A qualified doubt was suggested unflagged
            # beside DOUBT: "serious/big doubt", "touch
            # and go", not match fit, a bare body part
            # beside "hamstring", cramp/fatigue/rested.
            "TOUCH AND GO", "NOT MATCH FIT",
            "LACKING MATCH FITNESS", "ON THE MEND",
            "ASSESSMENT NEEDED", "SCAN NEEDED",
            "ANKLE", "KNEE", "CRAMP", "FATIGUE",
            # Minutes/rotation/bench risk and a return
            # still being eased were suggested unflagged
            # beside DOUBT: flagged here, never vetoed.
            "LIMITED MINUTES", "MINUTES CAP",
            "ROTATION RISK", "BENCH RISK",
            "EXPECTED TO BE BENCHED",
            "SHORT OF FITNESS", "EASED BACK",
            "NEAR RETURN", "RETURN IMMINENT",
            "RESTED", "PROBABLE",
            # A matchday decision, an assessment still to
            # come, a precautionary withdrawal and a first
            # game back were suggested unflagged beside
            # DOUBT.
            "GAME TIME DECISION", "WILL BE ASSESSED",
            "TO BE ASSESSED", "LATE DECISION",
            "DECISION ON MATCHDAY", "MATCHDAY CALL",
            "PRECAUTIONARY", "WITHDRAWN AS A PRECAUTION",
            "AHEAD OF SCHEDULE", "INJURY NOT SERIOUS",
            "ONLY JUST RETURNED", "JUST BACK FROM INJURY",
            "FIRST GAME BACK",
            "RETURNING TO ACTION") or status.startswith((
                "NOT EXPECTED TO FEATURE",
                "NOT EXPECTED TO PLAY",
                "NOT EXPECTED TO START",
                "CAPPED AT")) or status.endswith((
                " STRAIN", " KNOCK", " PROBLEM", " SPASM",
                " ISSUE", " TIGHTNESS", " SORENESS",
                " STIFFNESS", " SWELLING", " BRUISING",
                " DISCOMFORT", " NIGGLE", " TWINGE",
                " PAIN", " DOUBT")) or status.startswith((
                    "EXPECTED BACK", "DUE BACK",
                    # A temporal qualifier hid the doubt:
                    # "doubtful/questionable/uncertain/
                    # knock for Saturday", unlikely to
                    # feature, a minutes limit, playing
                    # through injury and an appeal still
                    # pending were suggested unflagged.
                    "DOUBTFUL ", "QUESTIONABLE ",
                    "UNCERTAIN ", "KNOCK ", "UNLIKELY",
                    "MINUTES LIMIT", "PLAYING THROUGH",
                    "BAN APPEAL PENDING",
                    "SUSPENSION APPEAL PENDING",
                    "APPEAL PENDING",
                    "ABSENT FROM TRAINING")) or (
                    re.match(
                        r"[1-9][0-9]?\s*(?:%|PERCENT) CHANCE",
                        status) is not None)

    def _pool_entry_for(squad_player):
        # Best row per player, not the first: a duplicated
        # pool row priced the starter at whichever copy came
        # first, so a stale 1-point row beside his real
        # 8-point row invented a 12-point transfer gain. A
        # fit copy beats a ruled-out copy of the same man.
        matches = [
            entry for entry in pool
            if _points(entry) is not None
            and _matches(squad_player, entry)]
        if not matches:
            return None
        return max(matches, key=lambda e: (
            not _ruled_out(e), _points(e)))

    def _pool_entry_named(name):
        matches = [
            entry for entry in pool
            if _name_key(entry.get("player")) is not None
            and _name_key(entry.get("player")) == _name_key(name)
            and _points(entry) is not None]
        if not matches:
            return None
        return max(matches, key=lambda e: (
            not _ruled_out(e), _points(e)))

    # The XI as squad entries, so a same-name bench player
    # still counts as bench cover.
    xi_entries = [starter for _name, starter in xi_slots
                  if starter is not None]
    # Projected points of every XI slot (ruled out or
    # missing from the pool is zero), for the captain
    # effect. Keyed by slot, not name: namesakes are two
    # starters with two projections.
    xi_points = []
    for xi_name, starter in xi_slots:
        entry = (_pool_entry_for(starter) if starter is not None
                 else _pool_entry_named(xi_name))
        xi_points.append(
            0.0 if entry is None or _ruled_out(entry)
            else _points(entry))

    # Exact re-optimisation, when the handed-in squad and XI
    # are full and legal (see docstring).
    squad_counts = {p: 0 for p in SQUAD_COUNTS}
    for player in squad:
        pos = _norm_position(player)
        if pos in squad_counts:
            squad_counts[pos] += 1
    xi_counts_all = {p: 0 for p in SQUAD_COUNTS}
    for xi_player in xi_entries:
        pos = _norm_position(xi_player)
        if pos in xi_counts_all:
            xi_counts_all[pos] += 1
    legal_xi_counts = [
        {p: spec[p] for p in SQUAD_COUNTS}
        for spec in FORMATIONS.values()]
    squad_clubs = {}
    for player in squad:
        key = _club_key(player.get("team"))
        if key:
            squad_clubs[key] = squad_clubs.get(key, 0) + 1
    exact_mode = (
        len(squad) == SQUAD_SIZE
        and squad_counts == SQUAD_COUNTS
        and len(xi_entries) == 11
        and xi_counts_all in legal_xi_counts
        and all(count <= club_cap
                for count in squad_clubs.values()))

    def _squad_entry(player):
        entry = _pool_entry_for(player)
        available = entry is not None and not _ruled_out(entry)
        return {
            "pos": _norm_position(player),
            "club": _club_key(player.get("team")),
            "points": _points(entry) if available else 0.0,
            "available": available,
        }

    def _best_total(entries):
        """Best XI-plus-captain total from a 15, over every
        formation. Ruled-out players fill a slot only when
        no available player at that position can."""
        import itertools

        best = None
        for spec in FORMATIONS.values():
            pools = []
            feasible = True
            for pos in ("G", "D", "M", "F"):
                want = spec[pos]
                available = [e for e in entries
                             if e["pos"] == pos and e["available"]]
                if len(available) >= want:
                    pools.append(list(itertools.combinations(
                        available, want)))
                else:
                    unavailable = [
                        e for e in entries
                        if e["pos"] == pos and not e["available"]]
                    short = want - len(available)
                    if len(unavailable) < short:
                        feasible = False
                        break
                    pools.append([
                        tuple(available) + extra
                        for extra in itertools.combinations(
                            unavailable, short)])
            if not feasible:
                continue
            for combo in itertools.product(*pools):
                flat = [e for group in combo for e in group]
                clubs = {}
                for e in flat:
                    if e["club"]:
                        clubs[e["club"]] = \
                            clubs.get(e["club"], 0) + 1
                if clubs and max(clubs.values()) > club_cap:
                    continue
                total = sum(e["points"] for e in flat)
                captain = max(e["points"] for e in flat)
                scored = total + captain
                if best is None or scored > best[0]:
                    best = (scored, captain)
        return best

    exact_entries = (
        [_squad_entry(player) for player in squad]
        if exact_mode else None)
    exact_before = _best_total(exact_entries) if exact_mode else None
    if exact_before is None:
        exact_mode = False

    suggestions = []
    for slot_index, (name, starter) in enumerate(xi_slots):
        mine = (_pool_entry_for(starter) if starter is not None
                else _pool_entry_named(name))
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
        # The squad slot's position, not the pool row's:
        # a defender whose pool row says midfielder (a
        # position reclassification, a stale row) was
        # suggested a midfielder replacement, a transfer
        # the game does not allow like-for-like.
        pos = (_norm_position(starter)
               if starter is not None
               and _norm_position(starter) in SQUAD_COUNTS
               else _norm_position(mine))
        if pos not in SQUAD_COUNTS:
            continue
        # Club counts after the outgoing player leaves the squad:
        # only him, not every squad player who shares his name.
        clubs = {}
        for player in squad:
            if player is starter:
                continue
            team = _club_key(player.get("team"))
            if team:
                clubs[team] = clubs.get(team, 0) + 1
        # Every legal candidate, not just the best: keeping one
        # per starter meant the dedupe below dropped the second
        # starter who wanted the same star, and his next-best
        # signing was never considered at all.
        candidates = []
        for entry in pool:
            if _points(entry) is None:
                continue
            if any(_matches(p, entry) for p in squad):
                continue
            if _norm_position(entry) != pos:
                continue
            entry_club = _club_key(entry.get("team"))
            if entry_club and clubs.get(entry_club, 0) >= club_cap:
                continue
            if _ruled_out(entry):
                # The export pool excludes them; a pool handed in
                # from elsewhere must not suggest a ruled-out
                # player as the upgrade.
                continue
            candidates.append(entry)
        if not candidates:
            continue
        # Bench cover need not be like-for-like: a bench
        # midfielder taking a weak forward's spot in a legal
        # formation change (4-3-3 to 4-4-2) is just as free as
        # a bench forward doing it. Pricing only same-position
        # cover claimed a +5.0 gain for a 6-point signing when
        # the 7-point bench midfielder already held the spot
        # and the armband. Only a full, legal XI handed in
        # proves the change stays legal; a partial XI keeps
        # the same-position baseline.
        xi_counts = {p: 0 for p in SQUAD_COUNTS}
        for xi_player in xi_entries:
            xi_pos = _norm_position(xi_player)
            if xi_pos in xi_counts:
                xi_counts[xi_pos] += 1
        legal_counts = [
            {p: spec[p] for p in SQUAD_COUNTS}
            for spec in FORMATIONS.values()]
        full_legal_xi = (
            len(xi_entries) == 11 and xi_counts in legal_counts)

        def _bench_can_cover(player, entry):
            # The bench slot's position, not the pool row's,
            # as for the starter above: a bench defender
            # whose pool row says forward was priced as
            # forward cover, and the 6-point signing for a
            # 2-point forward read as no gain at all. The
            # dashboard mirror already reads the squad slot.
            bench_pos = _norm_position(player)
            if bench_pos not in SQUAD_COUNTS:
                bench_pos = _norm_position(entry)
            if bench_pos == pos:
                return True
            if not full_legal_xi or bench_pos not in SQUAD_COUNTS:
                return False
            changed = dict(xi_counts)
            changed[pos] -= 1
            changed[bench_pos] += 1
            return changed in legal_counts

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
            if not _bench_can_cover(player, entry):
                continue
            if (bench_best is None
                    or _points(entry) > _points(bench_best)):
                bench_best = entry
        baseline = out_points
        bench_name = None
        if bench_best is not None and _points(bench_best) > baseline:
            baseline = _points(bench_best)
            bench_name = bench_best["player"]
        # Captain effect: the armband goes to the best starter
        # either way, so the signing gains only his excess
        # over the captain the no-transfer XI (bench cover
        # started, if he is the baseline) would field.
        remaining = [points for index, points
                     in enumerate(xi_points)
                     if index != slot_index]
        if exact_mode:
            # A signing who projects no more than the man he
            # replaces cannot raise the re-optimised total
            # (same position, club cap already checked), and
            # only the best few per starter can survive the
            # dedupe below.
            # One row per signing before the cut: twenty
            # duplicated pool rows of the star filled the
            # twenty slots, so when another starter took
            # him in the dedupe below, this starter's
            # distinct next-best signing — sliced out
            # behind the copies — was never considered.
            seen_candidates = set()
            unique_candidates = []
            for candidate in sorted(
                    (c for c in candidates
                     if _points(c) > out_points),
                    key=_points, reverse=True):
                key = (("id", _pool_id(candidate))
                       if _pool_id(candidate) is not None
                       else ("name",
                             _name_key(candidate.get("player")),
                             _club_key(candidate.get("team"))))
                if key in seen_candidates:
                    continue
                seen_candidates.add(key)
                unique_candidates.append(candidate)
            candidates = unique_candidates[:20]
        for best in candidates:
            captain_gain = (
                max([_points(best)] + remaining)
                - max([baseline] + remaining))
            gain = round(
                _points(best) - baseline + captain_gain, 2)
            if exact_mode and starter is not None:
                index = next(
                    i for i, player in enumerate(squad)
                    if player is starter)
                after_entries = list(exact_entries)
                after_entries[index] = {
                    "pos": pos,
                    "club": _club_key(best.get("team")),
                    "points": _points(best),
                    "available": True,
                }
                after = _best_total(after_entries)
                if after is None:
                    continue
                gain = round(after[0] - exact_before[0], 2)
                captain_gain = after[1] - exact_before[1]
            if gain <= 0:
                continue
            suggestions.append(
            {
                "out": name,
                "out_id": (_player_id(starter)
                           if starter is not None else None),
                "in": best["player"],
                "in_id": _pool_id(best),
                "gain": gain,
                "in_points": _points(best),
                "out_points": out_points,
                "in_team": best.get("team"),
                # Lowercase "doubt" was suggested unflagged,
                # while the ruled-out check above normalises.
                "in_doubt": _is_doubt(best),
                "baseline_points": baseline,
                "bench_alternative": bench_name,
                "captain_gain": round(captain_gain, 2),
                # Dedupe identity for the outgoing slot:
                # namesakes share the "out" name but are
                # two sales. Stripped before returning.
                "_out_key": (("squad", id(starter))
                             if starter is not None
                             else ("name", _name_key(name))),
            }
        )
    # Equal gains sell the weakest starter: the dedupe below
    # keeps one use of each signing, and stable order kept
    # whichever starter came first in the XI list — selling a
    # 5-point forward and keeping the 2-point one for the
    # same gain.
    suggestions.sort(key=lambda s: (-s["gain"], s["out_points"]))
    # One suggestion per incoming player, the best use of him:
    # the same signing headed the list three times (once per
    # starter he could replace), crowding out every other move
    # and reading as three transfers that cannot all happen.
    # One per outgoing player too, now that every candidate is
    # priced: his best remaining signing is the suggestion, and
    # the runner-up for the same starter is not a second move.
    seen_incoming = set()
    seen_outgoing = set()
    unique = []
    for suggestion in suggestions:
        # Id 0 is an id, and a signing spelled two ways
        # ("Man City"/"Manchester City") is one signing.
        key = (("id", suggestion["in_id"])
               if suggestion["in_id"] is not None
               else ("name", _name_key(suggestion["in"]),
                     _club_key(suggestion["in_team"])))
        if key in seen_incoming \
                or suggestion["_out_key"] in seen_outgoing:
            continue
        seen_incoming.add(key)
        seen_outgoing.add(suggestion["_out_key"])
        del suggestion["_out_key"]
        unique.append(suggestion)
    limit = _count(limit)
    return unique[:limit] if limit is not None else []
