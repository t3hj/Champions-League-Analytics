"""Legality checks for an exported dashboard payload.

One copy, shared by the export gate (``ucl.export``) and the
publish guard (``scripts/check_dashboard_data.py``). The two
gates each carried their own XI rules and disagreed: the
export passed a blank captain, an illegal 2-3-5 formation and
four players from one club that the guard then blocked, so a
broken export was only caught after it had replaced the
published file in the workflow's working tree. Alternates
were checked by neither: a striker filed under "G" swapped
into goal (the dashboard slot lends him its position), a
duplicate or NaN alternate headed the swap list, and an
alternate with no club bypassed the 3-per-club swap cap.
"""

import math
import re

from .models import canonical_id, club_key, name_key
from .xi import max_per_club_for_matchday


def rows(value):
    """Dict rows from a payload list; anything else is no rows,
    and the caller reports the shortfall instead of crashing."""
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    # A 400-digit JSON integer is a huge int, and
    # isfinite() on it raises OverflowError instead of
    # reading as no number.
    if isinstance(value, int):
        return float(value) if abs(value) < 10 ** 30 else None
    return float(value) if math.isfinite(value) else None


def xi_problems(xi):
    """Why this XI must not publish, worded for the headline XI.

    Callers showing another XI prefix the label. An absent XI
    is no problem here — missing-XI is the caller's call, and
    the guard's partial-data contract keeps it that way.
    """
    problems = []
    if not xi:
        return problems
    if not isinstance(xi, dict):
        return ["best XI is not an object"]
    xi_players = rows(xi.get("players"))
    if len(xi_players) != 11:
        problems.append(
            f"best XI has {len(xi_players)} players, expected 11")
    if xi_players and name_key(xi.get("captain")) not in {
            name_key(p.get("player")) for p in xi_players}:
        problems.append("best XI captain is not in the XI")
    # The cap is the stage's, not always the league
    # phase's 3: a final XI with eight from one finalist
    # is legal, and the hardcoded 3 blocked it (and every
    # knockout XI built to the real cap) at this gate.
    # The matchday field and the label must agree, so a
    # relabelled league XI cannot borrow the final's cap.
    matchday = xi.get("matchday")
    if isinstance(matchday, bool) \
            or not isinstance(matchday, (int, float)) \
            or not 1 <= matchday <= 17 \
            or not float(matchday).is_integer():
        matchday = None
    # [0-9], not \d: Python's \d matches Arabic digits, so
    # a "Matchday ٥" label borrowed matchday 5's club cap.
    label_match = re.match(
        r"Matchday ([0-9]+)\b", str(xi.get("label") or ""))
    # A 5000-digit label crashed int() on its conversion
    # limit; no real matchday label is that long.
    label_matchday = int(label_match.group(1)) \
        if label_match and len(label_match.group(1)) <= 2 else None
    if matchday is not None and label_matchday is not None \
            and int(matchday) != label_matchday:
        problems.append(
            f"best XI matchday {int(matchday)} does not match "
            f"its label {xi.get('label')!r}")
    club_cap = max_per_club_for_matchday(
        matchday if matchday is not None else label_matchday)
    if xi.get("max_per_club") is not None \
            and xi.get("max_per_club") != club_cap:
        problems.append(
            f"best XI max_per_club {xi.get('max_per_club')!r} "
            f"is not the stage cap {club_cap}")
    # The XI must be a legal Fantasy XI, not just eleven names:
    # the builder's no-cap fallback used to publish four players
    # from one club with nothing downstream noticing.
    if xi.get("club_cap_relaxed"):
        problems.append(
            f"best XI was built without the {club_cap}-per-club "
            "cap (club_cap_relaxed) — it is not a legal "
            "Fantasy XI"
        )
    xi_ids = [canonical_id(p.get("player_id")) for p in xi_players
              if canonical_id(p.get("player_id")) is not None]
    if len(xi_ids) != len(set(xi_ids)):
        problems.append("best XI contains a player twice")
    club_counts = {}
    club_labels = {}
    for slot in xi_players:
        key = club_key(slot.get("team"))
        if key:
            club_counts[key] = club_counts.get(key, 0) + 1
            club_labels.setdefault(key, slot.get("team"))
        elif xi_players:
            # An unknown club was skipped, so eleven unknowns
            # passed the 3-per-club cap by being uncountable.
            problems.append("best XI has a player with no club")
            break
    for key, count in sorted(club_counts.items()):
        if count > club_cap:
            problems.append(
                f"best XI has {count} players from "
                f"{club_labels[key]} (max {club_cap} per club)"
            )
    formation = str(xi.get("formation") or "").strip()
    parts = formation.split("-")
    if xi_players and not (len(parts) >= 3
                           and all(p.isascii() and p.isdigit() for p in parts)):
        problems.append(f"best XI formation {formation!r} is unreadable")
    if xi_players and len(parts) >= 3 and all(p.isascii() and p.isdigit() for p in parts):
        # 4-2-3-1 is 4-5-1 in squad counts: sum the middle lines.
        wanted = {"G": 1, "D": int(parts[0]),
                  "M": sum(int(p) for p in parts[1:-1]),
                  "F": int(parts[-1])}
        # Matching the shape is not being a legal shape:
        # 2-3-5 and 3-6-1 matched their own counts and
        # published, though no squad (5D/5M/3F, at least
        # 3 defenders and 2 midfielders) can field them.
        if not (3 <= wanted["D"] <= 5 and 2 <= wanted["M"] <= 5
                and 1 <= wanted["F"] <= 3
                and wanted["D"] + wanted["M"] + wanted["F"] == 10):
            problems.append(
                f"best XI formation {formation} is not a legal "
                "UCL Fantasy formation")
        got = {}
        for slot in xi_players:
            if slot.get("position"):
                got[slot["position"]] = got.get(slot["position"], 0) + 1
        if got != wanted:
            problems.append(
                f"best XI positions {got} do not match formation {formation}"
            )
    # The pitch marks the captain from the per-slot flag and
    # the total line names xi["captain"]: two flagged slots
    # showed two (C)s for one doubled score, and none showed
    # a captain the pitch never marked. Only judged when the
    # export carries flags at all.
    if xi_players and any("captain" in slot for slot in xi_players):
        flagged = [slot for slot in xi_players
                   if slot.get("captain") is True]
        if len(flagged) != 1 or (
                xi.get("captain") and flagged and
                name_key(flagged[0].get("player"))
                != name_key(xi.get("captain"))):
            problems.append(
                "best XI captain flag does not mark exactly "
                "the named captain")
    # The headline total must be the XI sum plus the captain's
    # extra copy. Its no-captain twin is displayed beside it:
    # 999 published next to a correct headline total.
    if xi_players and (xi.get("total_points") is not None
                       or xi.get("total_points_no_captain") is not None):
        total = number(xi.get("total_points"))
        no_captain = number(xi.get("total_points_no_captain"))
        slot_points = [number(p.get("expected_points"))
                       for p in xi_players]
        captain_slots = [
            number(p.get("expected_points")) for p in xi_players
            if name_key(p.get("player"))
            and name_key(p.get("player")) == name_key(xi.get("captain"))]
        if (xi.get("total_points") is not None and total is None) \
                or (xi.get("total_points_no_captain") is not None
                    and no_captain is None) \
                or any(v is None for v in slot_points):
            problems.append(
                "best XI total or expected_points is not a number")
        else:
            if no_captain is not None and abs(
                    no_captain - sum(slot_points)) > 0.05:
                problems.append(
                    f"best XI total_points_no_captain "
                    f"{xi['total_points_no_captain']} does not match "
                    f"XI sum {round(sum(slot_points), 2)}")
            if total is not None and captain_slots \
                    and len(set(captain_slots)) > 1:
                # Captain is a name in the export; two same-name
                # slots make the doubled score ambiguous.
                problems.append(
                    "best XI captain name matches two different scores")
            elif total is not None and captain_slots and abs(
                    total - (sum(slot_points) + captain_slots[0])) > 0.05:
                problems.append(
                    f"best XI total {xi['total_points']} does not match "
                    f"XI sum {round(sum(slot_points), 2)} + captain "
                    f"{captain_slots[0]}"
                )
    return problems


def alternates_problems(alternates, label="alternates"):
    """Why these swap alternates must not publish.

    The dashboard offers ``alternates[slot.position]`` and the
    swapped-in player inherits the slot's position, so the
    list key is a claim about every row in it. A row carrying
    a different position, no club (the swap cap skips unknown
    clubs), a non-finite or implausible projection, or the
    same player twice (under either id spelling, or in two
    position lists) is a broken swap list, not a choice.
    """
    problems = []
    if not alternates:
        return problems
    if not isinstance(alternates, dict):
        return [f"{label} is not an object"]
    seen = set()
    for position, value in alternates.items():
        if position not in ("G", "D", "M", "F"):
            problems.append(
                f"{label} lists alternates under unknown "
                f"position {position!r}")
            continue
        if not isinstance(value, list):
            problems.append(
                f"{label}[{position!r}] is not a list")
            continue
        for row in value:
            if not isinstance(row, dict):
                problems.append(
                    f"{label}[{position!r}] has a row that is "
                    "not an object")
                break
            if not name_key(row.get("player")):
                problems.append(
                    f"{label}[{position!r}] has a player with "
                    "no name")
                break
            if row.get("position") and row["position"] != position:
                problems.append(
                    f"{label}[{position!r}] offers "
                    f"{row.get('player')} whose position is "
                    f"{row['position']}")
                break
            if not club_key(row.get("team")):
                problems.append(
                    f"{label}[{position!r}] offers "
                    f"{row.get('player')} with no club — the "
                    "swap cap cannot count him")
                break
            points = number(row.get("expected_points"))
            if points is None or abs(points) > 14:
                problems.append(
                    f"{label}[{position!r}] offers "
                    f"{row.get('player')} with implausible "
                    f"expected_points {row.get('expected_points')!r}")
                break
            player_id = canonical_id(row.get("player_id"))
            identity = ("id", player_id) if player_id is not None \
                else ("name", name_key(row.get("player")),
                      club_key(row.get("team")))
            if identity in seen:
                problems.append(
                    f"{label} offers {row.get('player')} twice")
                break
            seen.add(identity)
    return problems


def other_xi_problems(data):
    """Legality of every non-headline XI the dashboard can show.

    A relaxed or over-cap formation XI was publishable while
    the default was clean, and an XI filed under a formation
    key it does not match showed the wrong shape under that
    tab. Returns (problems, current_xi_players) — the players
    of the current matchday's formation XIs, for the caller's
    ruled-out check; a later matchday's XI is exempt there.
    """
    problems = []
    current_players = []
    by_formation = data.get("xi_by_formation") \
        if isinstance(data, dict) else None
    groups = [
        (formation, xi, True)
        for formation, xi in
        (by_formation.items() if isinstance(by_formation, dict) else [])
    ] + [
        (f"{upcoming.get('label', 'upcoming')} {formation}", xi, False)
        for upcoming in rows(data.get("upcoming_xi")
                              if isinstance(data, dict) else None)
        for formation, xi in (
            upcoming.get("formations").items()
            if isinstance(upcoming.get("formations"), dict) else [])
    ]
    for label, other, is_current in groups:
        if not other:
            problems.append(f"{label} XI is missing")
            continue
        key_formation = str(label).rsplit(" ", 1)[-1]
        if isinstance(other, dict) and other.get("formation") and \
                str(other["formation"]).strip() != key_formation:
            problems.append(
                f"{label}: XI formation {other['formation']!r} "
                "does not match the formation it is filed under")
        for problem in xi_problems(other):
            problems.append(f"{label}: {problem}")
        if is_current and isinstance(other, dict):
            current_players.extend(rows(other.get("players")))
    return problems, current_players


def ruled_matches(ruled, candidates):
    """A ruled-out row against candidate rows, by id where the
    export carries one: names collide (two Pedrinhos), so a
    name match can fail a good export or pass a bad one."""
    ruled_id = canonical_id(ruled.get("player_id"))
    if ruled_id is not None:
        return any(canonical_id(row.get("player_id")) == ruled_id
                   for row in candidates)
    return any(name_key(row.get("player"))
               and name_key(row.get("player"))
               == name_key(ruled.get("player"))
               for row in candidates)
