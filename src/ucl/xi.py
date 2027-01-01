"""Starting XI builder.

Picks the best XI for a gameweek from projected points, in any of
every legal formation, respecting the UCL Fantasy per-club cap
for the stage (3 in the league phase, rising to 8 for the
final; see max_per_club_for_matchday). The pick is exact for
the XI points sum (min-cost flow
under the club cap), not greedy by position: filling defenders
first can spend a club's three slots and block a better forward.
The captain is the highest projected scorer in that XI (double
points in UCL Fantasy), and the captain's extra copy IS part of
the optimised total: a lower-sum XI built around one star can
beat the best eleven on the total that is actually scored, and
when it does, it is the pick.

Injury rule: players recorded OUT are never picked for the XI —
they cannot score. DOUBT players stay eligible at their
discounted projection (rank_players already marks a doubt down),
flagged doubtful in the reason: excluding them as well punished
the same doubt twice and benched a discounted star for a fringe
certain starter. When no injury data exists for a player, that
is not a reason to drop them; the pick simply carries no injury
signal.

Gameweeks are derived from the fixture calendar: UCL matchdays are
played over a Tuesday/Wednesday pair (the opening matchday runs
to Thursday), so upcoming fixtures within that window form one
gameweek. Gameweek 0 is the next
one; 1 and 2 are the ones after that.
"""

import re

from .espn import UCL
from .models import (
    canonical_id, club_key, fixture_key, instant, name_key,
    utc_date)
from .project import expected_points, rank_players

MAX_PER_CLUB = 3


def max_per_club_for_matchday(matchday):
    """The per-club cap for a matchday (UEFA's stage table).

    League phase (MD1-8) 3, knockout play-offs and round
    of 16 (MD9-12) 4, quarter-finals (MD13-14) 5,
    semi-finals (MD15-16) 6, final (MD17) 8. The cap was
    hardcoded at the league-phase 3 everywhere: a legal
    final squad (8 from one finalist) was rejected, the
    best final XI could not be built under the cap at
    all (two clubs x 3 is six players), and the relaxed
    fallback then blocked the export as illegal. An
    unknown matchday keeps the strict league cap."""
    # Range before float(): a huge int crashed float().
    if isinstance(matchday, bool) \
            or not isinstance(matchday, (int, float)) \
            or not 1 <= matchday <= 17 \
            or not float(matchday).is_integer():
        return MAX_PER_CLUB
    matchday = int(matchday)
    if 9 <= matchday <= 12:
        return 4
    if 13 <= matchday <= 14:
        return 5
    if 15 <= matchday <= 16:
        return 6
    if matchday == 17:
        return 8
    return MAX_PER_CLUB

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
    # 4-5-1 is a legal label in its own right: the counts
    # matched 4-2-3-1, but validate_xi/best_xi rejected
    # the name a manager actually picks as unknown.
    "4-5-1": {
        "G": 1, "D": 4, "M": 5, "F": 1,
        "slots": [
            ("G", 50, 92),
            ("D", 15, 72), ("D", 38, 76), ("D", 62, 76), ("D", 85, 72),
            ("M", 10, 52), ("M", 30, 46), ("M", 50, 50), ("M", 70, 46), ("M", 90, 52),
            ("F", 50, 14),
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
    # The two legal shapes the picker used to miss: the rules
    # need at least 3 defenders, 2 midfielders and 1 forward, so
    # 5-4-1 and 5-2-3 are legal XIs. Without them the "best XI"
    # was only the best of six shapes, and a week when five
    # defenders and three forwards projected best could not be
    # picked at all.
    "5-4-1": {
        "G": 1, "D": 5, "M": 4, "F": 1,
        "slots": [
            ("G", 50, 92),
            ("D", 10, 72), ("D", 30, 77), ("D", 50, 79), ("D", 70, 77), ("D", 90, 72),
            ("M", 15, 50), ("M", 38, 46), ("M", 62, 46), ("M", 85, 50),
            ("F", 50, 14),
        ],
    },
    "5-2-3": {
        "G": 1, "D": 5, "M": 2, "F": 3,
        "slots": [
            ("G", 50, 92),
            ("D", 10, 72), ("D", 30, 77), ("D", 50, 79), ("D", 70, 77), ("D", 90, 72),
            ("M", 35, 48), ("M", 65, 48),
            ("F", 18, 22), ("F", 50, 14), ("F", 82, 22),
        ],
    },
}


def canonical_formation(formation):
    """A formation spelling as its FORMATIONS key, or None.

    "4\u20133\u20133" (en dashes from a copied team sheet), "433",
    "4 3 3", "4/3/3" and " 4-3-3 " were unknown formations
    beside "4-3-3"; only a shape in FORMATIONS counts, so a
    compact "4231" reads as 4-2-3-1 and "4421" stays unknown."""
    if not isinstance(formation, str):
        return None
    # Bracketed and colon/comma/underscore/pipe-separated
    # copies ("(4-3-3)", "4:3:3", "4_3_3") are the same
    # shape beside the en-dash and slash forms.
    # "formation 4-3-3" and "4-3-3 formation" are the
    # shape with its label, beside the bare spelling.
    text = re.sub(r"(?i)^(?:formation|shape)\s*[:=]?\s*",
                  "", formation.strip())
    text = re.sub(r"(?i)\s+(?:formation|shape)$", "", text)
    # A parenthetical note is not part of the shape:
    # "4-3-3 (diamond)" was an unknown formation beside
    # the bare spelling. The same note unbracketed
    # ("4-3-3 diamond", "diamond 4-4-2", "4-3-3 flat")
    # did the same beside its bracketed twin.
    text = re.sub(r"(?<=\S)\s*\([^)]*\)\s*$", "", text)
    text = re.sub(r"(?i)^(?:diamond|flat)\s+", "", text)
    text = re.sub(r"(?i)\s+(?:diamond|flat)$", "", text)
    text = text.strip().strip("()[]")
    for dash in "\u2010\u2011\u2012\u2013\u2014/.:,_|":
        text = text.replace(dash, "-")
    text = "-".join(text.replace("-", " ").split())
    if text in FORMATIONS:
        return text
    digits = text.replace("-", "")
    if digits.isdecimal() and len(digits) in (3, 4):
        for name in FORMATIONS:
            if name.replace("-", "") == digits:
                return name
    return None


def formation_slots(formation):
    """Slot list for a formation: [(position, x, y), ...]."""
    formation = canonical_formation(formation)
    if formation is None:
        raise ValueError(
            f"Unknown formation. Choose from: {', '.join(FORMATIONS)}"
        )
    return FORMATIONS[formation]["slots"]


def formation_counts(formation):
    """How many players per position a formation needs."""
    canonical = canonical_formation(formation)
    if canonical is None:
        # KeyError(None) named no formation and no choices,
        # beside formation_slots' plain ValueError.
        raise ValueError(
            f"Unknown formation '{formation}'. "
            f"Choose from: {', '.join(FORMATIONS)}"
        )
    spec = FORMATIONS[canonical]
    return {pos: spec[pos] for pos in ("G", "D", "M", "F")}


def gameweek_clusters(store, count=3):
    """Group upcoming UCL fixtures into gameweeks (Tue/Wed pairs,
    Thursday included for the opening matchday).
    Returns a list of {"label", "date", "fixtures"} — the next
    `count` gameweeks. Labels use the matchday number: teams have
    played N league-phase games, so the next one is matchday N+1."""
    from datetime import datetime

    upcoming = store.upcoming_fixtures(league=UCL, limit=200)
    # By moment, not date text: an offset spelling sorted a
    # Tuesday-night fixture after Wednesday's and clustered
    # it into the wrong matchday.
    upcoming.sort(key=lambda m: (
        instant(m.get("date")) is None,
        instant(m.get("date")) or 0.0,
        str(m.get("date") or "")))
    clusters = []
    seen_fixtures = set()
    for match in upcoming:
        # One row per fixture: a duplicated cache row listed
        # the same match twice in the matchday, and a stale
        # second fixture for a club in the same cluster
        # overwrote his real one in fixture_by_team below.
        identity = fixture_key(match)
        if identity in seen_fixtures:
            continue
        seen_fixtures.add(identity)
        if canonical_id(match.get("home_id")) is not None and \
                canonical_id(match.get("home_id")) == canonical_id(match.get("away_id")):
            continue
        # The UTC date, not the feed's local first ten
        # characters (see models.utc_date). An unreadable
        # date ("2027-13-99") formed a phantom matchday of
        # its own and pushed every real matchday later.
        date = utc_date(match.get("date"))
        if not date:
            continue
        # Two days from the cluster's first date, not one: the
        # opening matchday runs Tue-Thu, and the Thursday
        # fixtures formed a phantom next matchday of their own,
        # pushing every later label (and XI) one matchday out.
        # Matchdays are a week apart, so a two-day window cannot
        # merge two real ones.
        if clusters and 0 <= _days_between(
                clusters[-1]["date"], date) <= 2:
            clusters[-1]["fixtures"].append(match)
        else:
            clusters.append({"date": date, "fixtures": [match]})
    # A fractional/boolean count truncating into clusters, and
    # a fractional played inventing "Matchday 7.5", are corrupt
    # input, not a label.
    # Range before float(): a huge int count crashed
    # float() instead of reading as every cluster.
    if isinstance(count, int) and not isinstance(count, bool) \
            and count > 1000000:
        count = 1000000
    elif isinstance(count, bool) \
            or not isinstance(count, (int, float)) \
            or not -1000000 <= count <= 1000000 \
            or not float(count).is_integer():
        count = 0
    clusters = clusters[:max(0, int(count))]

    rows = store.standings(UCL)
    played_values = []
    for r in rows:
        value = r.get("played") if isinstance(r, dict) else None
        # UCL Fantasy matchdays run past the league phase
        # (MD9 is the play-off first leg, MD17 the final), so
        # played counts to 16 are a real season. Capping at
        # the league phase's 8 read a knockout table as no
        # games played and labelled it Matchday 1.
        if (isinstance(value, (int, float))
                and not isinstance(value, bool)
                and float(value).is_integer() and 0 <= value <= 16):
            played_values.append(int(value))
    played = max(played_values) if played_values else 0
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

    player = entry.get("player") if isinstance(
        entry.get("player"), dict) else {}
    stats = entry["stats"] if isinstance(entry.get("stats"), dict) else {}
    # A fixture spelled as text ("Tue vs B") in a handed-in
    # ranked list crashed the reason on fixture.get; it is
    # no fixture, as picks.watch_list already reads it.
    fixture = entry.get("fixture")
    if not isinstance(fixture, dict):
        fixture = None
    parts = []

    def _count(key):
        import math

        raw = stats.get(key)
        if isinstance(raw, bool):
            return 0
        try:
            value = float(raw or 0)
        except (TypeError, ValueError, OverflowError):
            return 0
        return (int(value) if math.isfinite(value) and value > 0
                and value.is_integer() else 0)

    goals = _count("goals")
    assists = _count("assists")
    apps = _count("appearances")
    if apps and goals >= 3:
        parts.append(f"{goals} goals in {apps} UCL games this season")
    elif apps and goals >= 1:
        noun = "goal" if goals == 1 else "goals"
        parts.append(f"{goals} {noun} in {apps} games this season")
    if apps and assists >= 2:
        parts.append(f"{assists} assists this season")
    shots = _count("shots_on_target")
    if apps and shots:
        noun = "shot" if shots == 1 else "shots"
        # Season total, labelled: unlabelled it read as recent
        # form (the watch list was fixed for this; the XI
        # reason was not).
        parts.append(f"{shots} {noun} on target this season")
    if fixture is not None:
        if canonical_id(fixture.get("home_id")) is not None and canonical_id(fixture.get("home_id")) == canonical_id(player.get("team_id")):
            parts.append(f"home to {fixture.get('away_name') or '?'}")
            opponent_id = fixture.get("away_id")
        elif canonical_id(fixture.get("away_id")) is not None and canonical_id(fixture.get("away_id")) == canonical_id(player.get("team_id")):
            parts.append(f"away at {fixture.get('home_name') or '?'}")
            opponent_id = fixture.get("home_id")
        else:
            # Neither side is his club: the old else labelled
            # him away at a fixture he is not in.
            opponent_id = None
        if opponent_id is not None:
            difficulty = fixture_difficulty(
                store, player.get("team_id"), count=1)
            # fixture_difficulty rates the NEXT fixture; for a
            # later matchday that rating belongs to a different
            # opponent. Only quote it when it is this fixture.
            if (difficulty
                    and canonical_id(difficulty[0].get("opponent_id"))
                    == canonical_id(opponent_id)
                    and (difficulty[0].get("date") or "")[:10]
                    == (fixture.get("date") or "")[:10]):
                parts.append(
                    f"fixture {difficulty[0]['rating'].title()}")
    risk, risk_detail = (
        rotation_risk(store, player.get("espn_id"))
        if store is not None and player.get("espn_id") is not None
        else (None, ""))
    if risk == "HIGH":
        parts.append(f"rotation risk — {risk_detail}")
    elif risk == "MEDIUM":
        parts.append(f"some rotation risk — {risk_detail}")
    status = entry.get("injury_status")
    if status in ("DOUBT", "OUT", "SUSPENDED"):
        detail = entry.get("injury_detail") or status.lower()
        if entry.get("availability_current", True):
            if status == "DOUBT":
                parts.append(f"doubtful — {detail}")
        else:
            # A later matchday: today's status is information,
            # not a verdict on that week, and the projection was
            # not discounted for it.
            parts.append(
                f"currently {status.lower()} — {detail} "
                "(not applied to this later matchday)")
    return "; ".join(parts) if parts else "steady starter"


def _captains_by_day(cluster, chosen):
    """Best captain per day from the chosen XI: {"tue": {"player",
    "expected_points"} | None, "wed": ...}. UCL matchdays are
    Tue/Wed pairs (Thursday on the opening matchday, which is
    the second night for captain-switch purposes). A day with no XI
    player is None — the captain must be in the XI, and picking
    the best player per day matters because the captain can be
    switched after Tuesday's games."""
    best = {"tue": None, "wed": None}
    for choice in chosen:
        fixture = choice["entry"].get("fixture")
        if not isinstance(fixture, dict):
            continue
        # The actual weekday, not the cluster's first date: a
        # Wednesday-only (or opening Thursday) matchday labelled
        # its captain "Tuesday", implying a switch after games
        # that had not happened. Thursday is the second night.
        from datetime import datetime

        # The UTC weekday: an offset spelling of a Tuesday
        # kickoff read as Wednesday and promised a switch
        # after a night that was still to come.
        fixture_date = utc_date(fixture.get("date"))
        if not fixture_date:
            continue
        weekday = datetime.fromisoformat(fixture_date).weekday()
        # A Monday/Friday fixture is not a matchday night:
        # labelling it "wed" promised a captain switch after
        # games that are not part of this matchday at all.
        # Saturday is the final: its only night, filed as
        # the second so the captain line still names him.
        if weekday == 1:
            day = "tue"
        elif weekday in (2, 3, 5):
            day = "wed"
        else:
            continue
        current = best[day]
        if current is None or choice["expected_points"] > current["expected_points"]:
            espn_id = choice["entry"]["player"].get("espn_id")
            best[day] = {
                "player": choice["entry"]["player"]["name"],
                "player_id": canonical_id(espn_id),
                "expected_points": choice["expected_points"],
                "date": fixture_date,
            }
    return best


def _norm_text(value):
    return name_key(value)


def _club_key(entry):
    """Club identity for the three-per-club cap: the club id
    when the pool carries one, else the club name. Keying the
    cap by name alone merged every unknown club ("?") into one
    club capped at three, and two distinct clubs sharing a name
    into one; an unknown club is not one big club."""
    player = entry.get("player") or {}
    team_id = canonical_id(player.get("team_id"))
    if team_id is not None:
        return ("id", team_id)
    team_name = entry.get("team_name")
    if isinstance(team_name, str) and team_name.strip() \
            and team_name.strip() != "?":
        # " Arsenal", "arsenal" and "Arsenal " are one club;
        # keying the cap on the raw label let a fourth player
        # from it in whenever the pool carried no club id (the
        # fantasy squad check already normalises this way).
        return ("name", club_key(team_name))
    espn_id = canonical_id(player.get("espn_id"))
    return ("unknown", espn_id if espn_id is not None
            else str(id(entry)))


def _points(entry):
    """A finite numeric projection, or None. A string crashed
    the flow's rounding and True picked as 1.0 points."""
    import math

    if not isinstance(entry, dict):
        return None
    raw = entry.get("expected_points")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    # A projection past any footballer's matchday is corrupt:
    # 1e308 overflowed the flow's integer scaling and crashed
    # the pick instead of being left out of it. Range first:
    # isfinite(10**400) itself raises OverflowError.
    return float(raw) if abs(raw) <= 100 \
        and math.isfinite(raw) else None


def _player_identity(entry):
    """Who a pool row is, for the one-slot-per-footballer cap."""
    espn_id = canonical_id((entry.get("player") or {}).get("espn_id"))
    if espn_id is not None:
        return ("id", espn_id)
    # No id is not a shared identity either: keying on the row
    # object let the same id-less player fill two slots, while
    # keying on "None" barred every id-less player. Name plus
    # club is who he is when no id is carried.
    name = (entry.get("player") or {}).get("name")
    return (
        ("name", _norm_text(name), _club_key(entry))
        if _norm_text(name)
        else ("row", id(entry)))


def _exact_pick(by_position, counts, max_per_club=MAX_PER_CLUB,
                club_caps=None, exclude_ids=None,
                exclude_identities=None, _allow_branch=True):
    """Highest-total legal pick, exactly, or None if the pool
    cannot fill the formation under the club cap.

    Min-cost flow: source -> club (cap max_per_club) ->
    player identity (cap 1) -> row (cost = -projected
    points) -> position -> sink (cap = the formation count).
    The identity edge is what stops one footballer filling
    two slots, so
    every row stays in the graph: keeping only his best row
    (a 9-point goalkeeper row beside an 8.9-point defender
    row, with a 10-point keeper also available) threw away
    the defender slot he could actually fill, and the
    "exact" pick was not. Eleven augmentations of
    Bellman-Ford on a graph of a few hundred players is
    trivial, and unlike the old position-by-position greedy
    it cannot spend a club's slots on the wrong position.
    Points are scaled to integer millionths: at
    ten-thousandths a handed-in pool differing only in the
    fifth decimal (5.00004 against 5.00001) tied, and the
    pick took whichever row came first."""
    exclude_ids = exclude_ids or set()

    def _excluded(entry):
        if id(entry) in exclude_ids:
            return True
        if exclude_identities and \
                _player_identity(entry) in exclude_identities:
            return True
        espn_id = canonical_id(
            (entry.get("player") or {}).get("espn_id"))
        # str(None) is "None": excluding an id-less captain by
        # that string barred every other id-less player too.
        return espn_id is not None and espn_id in exclude_ids

    # A player listed at two clubs (a stale pre-transfer row
    # beside the current one) breaks the flow shape below:
    # his identity node hangs from one club, so keeping only
    # his best row threw away the row whose club still had a
    # cap slot, and the "exact" pick scored 27.0 against a
    # legal 35.9. Branch on which club each such player is
    # counted under and take the best flow pick; not picking
    # him at all is inside every branch. Multi-club rows are
    # rare in a real pool, so the branch count is tiny; past
    # a cap the best-row fallback below keeps the pick
    # bounded rather than exact, which is the honest trade.
    if _allow_branch:
        clubs_by_identity = {}
        for pos in ("G", "D", "M", "F"):
            for entry in by_position.get(pos, []):
                if _points(entry) is None or _excluded(entry):
                    continue
                clubs_by_identity.setdefault(
                    _player_identity(entry), set()).add(
                        _club_key(entry))
        multi = {identity: sorted(clubs, key=str)
                 for identity, clubs in clubs_by_identity.items()
                 if len(clubs) > 1}
        branches = 1
        for clubs in multi.values():
            branches *= len(clubs)
        if multi and branches <= 256:
            import itertools

            best = None
            identities = sorted(multi, key=str)
            for choice in itertools.product(
                    *(multi[identity] for identity in identities)):
                chosen_club = dict(zip(identities, choice))
                filtered = {
                    pos: [entry for entry in by_position.get(pos, [])
                          if not isinstance(entry, dict)
                          or _player_identity(entry) not in chosen_club
                          or _club_key(entry)
                          == chosen_club[_player_identity(entry)]]
                    for pos in ("G", "D", "M", "F")}
                picked = _exact_pick(
                    filtered, counts, max_per_club=max_per_club,
                    club_caps=club_caps, exclude_ids=exclude_ids,
                    exclude_identities=exclude_identities,
                    _allow_branch=False)
                if picked is not None and (
                        best is None
                        or sum(c["expected_points"] for c in picked)
                        > sum(c["expected_points"] for c in best)):
                    best = picked
            return best

    # Best row per (player, position): rows that agree on
    # both are the same slot at different prices, and the
    # cheaper copy can never be the right pick. Rows at
    # different positions are different slots and all stay,
    # under the identity cap.
    rows_by_identity = {}
    for pos in ("G", "D", "M", "F"):
        for entry in by_position.get(pos, []):
            if _points(entry) is None or _excluded(entry):
                continue
            rows_by_identity.setdefault(
                _player_identity(entry), []).append((pos, entry))
    players = []
    for identity, rows in rows_by_identity.items():
        clubs_of = {_club_key(entry) for _pos, entry in rows}
        if len(clubs_of) > 1:
            rows = [max(rows, key=lambda r: _points(r[1]))]
        best_by_pos = {}
        for pos, entry in rows:
            current = best_by_pos.get(pos)
            if current is None or _points(entry) > _points(current):
                best_by_pos[pos] = entry
        players.extend(
            (pos, entry) for pos, entry in best_by_pos.items())
    clubs = sorted({_club_key(entry) for _pos, entry in players},
                   key=str)
    identities = sorted(
        {_player_identity(entry) for _pos, entry in players},
        key=str)
    identity_club = {}
    for _pos, entry in players:
        identity_club[_player_identity(entry)] = _club_key(entry)
    # Node ids: 0 source, 1 sink, then clubs, identities, rows,
    # positions.
    club_node = {club: 2 + i for i, club in enumerate(clubs)}
    identity_node = {
        identity: 2 + len(clubs) + i
        for i, identity in enumerate(identities)}
    row_node = {
        i: 2 + len(clubs) + len(identities) + i
        for i in range(len(players))}
    pos_node = {
        pos: 2 + len(clubs) + len(identities) + len(players) + i
        for i, pos in enumerate(("G", "D", "M", "F"))
    }
    graph = [[] for _ in range(
        2 + len(clubs) + len(identities) + len(players) + 4)]

    def add_edge(u, v, cap, cost):
        graph[u].append([v, cap, cost, len(graph[v])])
        graph[v].append([u, 0, -cost, len(graph[u]) - 1])

    for club in clubs:
        cap = (club_caps or {}).get(club, max_per_club)
        add_edge(0, club_node[club], cap, 0)
    for identity in identities:
        # Cap 1 into the identity: one slot per footballer,
        # whichever of his position rows the flow uses.
        add_edge(club_node[identity_club[identity]],
                 identity_node[identity], 1, 0)
    player_edge = {}
    for i, (pos, entry) in enumerate(players):
        cost = -round(entry["expected_points"] * 1000000)
        identity = _player_identity(entry)
        add_edge(identity_node[identity], row_node[i], 1, cost)
        player_edge[i] = graph[identity_node[identity]][-1]
        add_edge(row_node[i], pos_node[pos], 1, 0)
    for pos in ("G", "D", "M", "F"):
        add_edge(pos_node[pos], 1, counts.get(pos, 0), 0)

    wanted = sum(counts.values())
    flow = 0
    while flow < wanted:
        dist = [None] * len(graph)
        prev = [None] * len(graph)
        dist[0] = 0
        for _ in range(len(graph)):
            changed = False
            for u, edges in enumerate(graph):
                if dist[u] is None:
                    continue
                for ei, (v, cap, cost, _rev) in enumerate(edges):
                    if cap > 0 and (
                        dist[v] is None or dist[u] + cost < dist[v]
                    ):
                        dist[v] = dist[u] + cost
                        prev[v] = (u, ei)
                        changed = True
            if not changed:
                break
        if dist[1] is None:
            return None
        node = 1
        while node != 0:
            u, ei = prev[node]
            edge = graph[u][ei]
            edge[1] -= 1
            graph[node][edge[3]][1] += 1
            node = u
        flow += 1
    return [
        {"entry": entry, "position": pos,
         "expected_points": entry["expected_points"]}
        for i, (pos, entry) in enumerate(players)
        if player_edge[i][1] == 0
    ]


def _best_pick_with_captain(by_position, counts, max_per_club=MAX_PER_CLUB):
    """Exact pick for the scored total: XI sum + captain's copy.

    Start from the sum-optimal XI (sum S*, captain C*). Any XI
    beating its scored total S* + C* needs a captain above C*:
    its sum is at most S*, so a captain at or below C* cannot
    close the gap. Only players projected above C* who were left
    out (the club cap or the formation squeezed them out) can
    therefore improve the total, and there are rarely more than a
    handful. Force each one in — one fewer slot at his position,
    one fewer club slot for his club — pick the rest exactly, and
    keep the best scored total. That is exact, not a shortlist
    heuristic: every XI that could win is either the sum-optimal
    one or has one of those players as captain, and for a fixed
    captain the flow pick is optimal."""
    chosen = _exact_pick(by_position, counts, max_per_club=max_per_club)
    if chosen is None:
        return None

    def scored(pick):
        return (sum(c["expected_points"] for c in pick)
                + max(c["expected_points"] for c in pick))

    best, best_total = chosen, scored(chosen)
    captain_points = max(c["expected_points"] for c in chosen)
    picked_ids = {id(c["entry"]) for c in chosen}
    for pos in ("G", "D", "M", "F"):
        if counts.get(pos, 0) < 1:
            continue
        for entry in by_position.get(pos, []):
            if id(entry) in picked_ids:
                continue
            # The forced-captain path bypasses _exact_pick's
            # filtering, so it must apply the same rule itself:
            # an infinite projection left out of the sum-optimal
            # XI was forced in here and won on an infinite total.
            points = _points(entry)
            if points is None or points <= captain_points:
                continue
            rest_counts = dict(counts)
            rest_counts[pos] -= 1
            club_caps = {
                _club_key(entry): max(0, max_per_club - 1)}
            captain_id = canonical_id(
                (entry.get("player") or {}).get("espn_id"))
            rest = _exact_pick(
                by_position, rest_counts, max_per_club=max_per_club,
                club_caps=club_caps,
                exclude_ids={id(entry)} | (
                    {captain_id} if captain_id is not None
                    else set()),
                # An id-less forced captain was excluded by
                # row object only, so his other-position row
                # filled a second slot beside him.
                exclude_identities={_player_identity(entry)})
            if rest is None:
                continue
            pick = rest + [{
                "entry": entry, "position": pos,
                "expected_points": entry["expected_points"],
            }]
            if scored(pick) > best_total:
                best, best_total = pick, scored(pick)
    return best


def _fixture_by_team(cluster):
    """{team_id: fixture} for a cluster, earliest first: a
    club with two rows in one matchday (a stale postponed
    fixture beside the real one) was priced on whichever
    row came last, not the match actually coming up."""
    fixture_by_team = {}
    for fixture in cluster["fixtures"]:
        fixture_by_team.setdefault(canonical_id(fixture.get("home_id")), fixture)
        fixture_by_team.setdefault(canonical_id(fixture.get("away_id")), fixture)
    return fixture_by_team

def _whole_gameweek(gameweek):
    # Range before float(): a huge int gameweek crashed
    # float() with OverflowError instead of reading unknown,
    # as a huge matchday did in fantasy._whole_matchday.
    if isinstance(gameweek, bool) or not isinstance(
            gameweek, (int, float)) \
            or not -100 <= gameweek <= 100 \
            or not float(gameweek).is_integer():
        return None
    return int(gameweek)


def _entry_position(entry):
    from .project import uefa_position

    player = entry.get("player") if isinstance(entry, dict) else None
    return uefa_position(player) if isinstance(player, dict) else None


def _entry_status(entry):
    status = entry.get("injury_status") if isinstance(entry, dict) else None
    return status.strip().upper() if isinstance(status, str) else None


def best_xi(store, formation="4-3-3", gameweek=0, ranked=None):
    """Best XI for a gameweek (0 = next). Returns a dict with the
    formation, gameweek label, 11 players with slot coordinates,
    the captain and the total (captain's points doubled).
    Pass ranked (rank_players output for this gameweek's
    fixtures) to reuse one ranking across formations — the
    export used to re-rank every player for each of the six
    formations in each of four gameweeks."""
    canonical = canonical_formation(formation)
    if canonical is None:
        raise ValueError(
            f"Unknown formation '{formation}'. "
            f"Choose from: {', '.join(FORMATIONS)}"
        )
    formation = canonical
    # Ask for enough clusters to reach this gameweek: the
    # export builds four (this matchday plus three), and the
    # default of three made gameweek 3 return None, silently
    # dropping the fourth matchday from the dashboard.
    gameweek = _whole_gameweek(gameweek)
    if gameweek is None or gameweek < 0:
        return None
    clusters = gameweek_clusters(store, count=max(3, gameweek + 1))
    if gameweek >= len(clusters):
        return None
    cluster = clusters[gameweek]
    fixture_by_team = _fixture_by_team(cluster)

    if ranked is None:
        ranked = rank_players(
            store, limit=10000, fixture_by_team=fixture_by_team,
            current_availability=(gameweek == 0),
            matchdays_ahead=gameweek)

    counts = formation_counts(formation)

    def _available(entry):
        # rank_players has already excluded OUT and SUSPENDED
        # players, and discounted DOUBT players. A doubt is
        # therefore eligible here at the discounted projection,
        # flagged in the reason — the flag is information, not a
        # second veto on top of the discount. (This also stops
        # re-running the availability queries for every candidate
        # in every formation order tried.)
        if gameweek > 0:
            return True
        return _entry_status(entry) not in ("OUT", "SUSPENDED")

    by_position = {"G": [], "D": [], "M": [], "F": []}
    for entry in ranked:
        # "GK"/"DEF" aliases and a lowercase "out" in a handed-in
        # ranked list: the alias was dropped from the pool and
        # the ruled-out player stayed pickable.
        pos = _entry_position(entry)
        player = entry.get("player") if isinstance(entry, dict) \
            else None
        if pos in by_position and _available(entry) and \
                isinstance(player, dict) and \
                _norm_text(player.get("name")):
            by_position[pos].append(entry)

    # Exact pick under the stage's club cap (see
    # _exact_pick). The old greedy tried five position
    # orders and took the best of those, which is not the
    # best legal XI when clubs are tight.
    matchday = cluster.get("matchday")
    club_cap = max_per_club_for_matchday(matchday)
    chosen = _best_pick_with_captain(
        by_position, counts, max_per_club=club_cap)
    club_cap_relaxed = False
    if chosen is None:
        # The pool cannot fill 11 under the club cap (should not
        # happen with all 36 clubs in the data). Fill without the
        # cap rather than failing, but say so in the result: an
        # XI over the stage cap is not a legal Fantasy XI
        # and must never be presented as one.
        chosen = _best_pick_with_captain(
            by_position, counts, max_per_club=11)
        club_cap_relaxed = chosen is not None
    if chosen is None:
        return {
            "formation": formation,
            "gameweek": gameweek,
            "matchday": matchday,
            "max_per_club": club_cap,
            "label": cluster["label"],
            "players": [],
            "captain": None,
            "captains": {"tue": None, "wed": None},
            "total_points": 0,
            "total_points_no_captain": 0,
            "short": True,
            "club_cap_relaxed": False,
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
                "team_name": entry.get("team_name") or "?",
                "position": pos,
                "x": x,
                "y": y,
                "expected_points": entry["expected_points"],
                "reason": _pick_reason(store, entry),
                "discipline": entry.get("discipline"),
                "injury_status": entry.get("injury_status"),
                "injury_detail": entry.get("injury_detail"),
                "captain": entry is captain_entry,
            }
        )
    return {
        "formation": formation,
        "gameweek": gameweek,
        "matchday": matchday,
        "max_per_club": club_cap,
        "label": cluster["label"],
        "players": players,
        "captain": captain_entry["player"]["name"],
        "captains": captains,
        "total_points": total,
        "total_points_no_captain": total_no_captain,
        "short": False,
        "club_cap_relaxed": club_cap_relaxed,
    }


def alternates(store, formation="4-3-3", gameweek=0, per_position=15,
               ranked=None):
    """Top alternatives per position for the given gameweek, for
    swapping players on the dashboard. Returns
    {position: [{player, team, expected_points, reason}]}."""
    # Ask for enough clusters to reach this gameweek: the
    # export builds four (this matchday plus three), and the
    # default of three made gameweek 3 return None, silently
    # dropping the fourth matchday from the dashboard.
    gameweek = _whole_gameweek(gameweek)
    if gameweek is None or gameweek < 0:
        return {}
    # A huge count is capped like a merely large one, not
    # crashed on float() conversion before the cap.
    if isinstance(per_position, bool) or not isinstance(
            per_position, (int, float)) \
            or per_position != per_position \
            or per_position in (float("inf"), float("-inf")):
        per_position = 0
    elif per_position > 10000:
        per_position = 10000
    elif per_position < 0:
        per_position = 0
    elif not float(per_position).is_integer():
        per_position = 0
    per_position = max(0, int(per_position))
    clusters = gameweek_clusters(store, count=max(3, gameweek + 1))
    if gameweek >= len(clusters):
        return {}
    cluster = clusters[gameweek]
    fixture_by_team = _fixture_by_team(cluster)
    if ranked is None:
        ranked = rank_players(
            store, limit=10000, fixture_by_team=fixture_by_team,
            current_availability=(gameweek == 0),
            matchdays_ahead=gameweek)
    out = {"G": [], "D": [], "M": [], "F": []}
    seen_ids = set()
    # Top alternatives means top by projection, not first in
    # whatever order a handed-in ranking arrived in: an
    # unsorted list filled the swap options with its first
    # rows and dropped the best alternate entirely.
    ranked = sorted(
        (entry for entry in ranked if isinstance(entry, dict)),
        key=lambda entry: (
            _points(entry) is not None, _points(entry) or 0.0),
        reverse=True)
    for entry in ranked:
        # Same availability rule as best_xi, applied here too:
        # rank_players normally excludes OUT/SUSPENDED for the
        # current matchday, but a ranked list handed in from
        # elsewhere (or an older export) must not put a ruled-out
        # player one swap away from the XI.
        if gameweek == 0 and _entry_status(entry) in (
                "OUT", "SUSPENDED"):
            continue
        player = entry.get("player")
        if not isinstance(player, dict) \
                or not _norm_text(player.get("name")):
            continue
        espn_id = player.get("espn_id")
        # Id 0 is an id: `or ""` read it as none, so his
        # duplicated row offered him twice. No id at all is
        # name-plus-club identity, as in the XI pick: keying
        # dedupe on the id alone offered an id-less player
        # twice, then crashed reading the missing id back.
        player_id = canonical_id(espn_id)
        identity = _player_identity(entry)
        if identity in seen_ids:
            continue
        pos = _entry_position(entry)
        # An infinite or text projection is not a swap option:
        # it headed the alternates list above every real one.
        if _points(entry) is None:
            continue
        # Marked seen only once offered: a first copy at an
        # unknown position blocked his valid copy entirely.
        if pos in out and len(out[pos]) < per_position:
            seen_ids.add(identity)
            out[pos].append(
                {
                    "player": player["name"],
                    "player_id": player_id,
                    "team": entry.get("team_name") or "?",
                    "expected_points": entry["expected_points"],
                    "reason": _pick_reason(store, entry),
                    "injury_status": entry.get("injury_status"),
                    "injury_detail": entry.get("injury_detail"),
                    # Without this the dashboard swap dropped the
                    # ban-risk flag the XI slot was showing.
                    "discipline": entry.get("discipline"),
                }
            )
    return out
