"""Scout view: a player or team across every competition, plus the
extra signals a scout needs — rotation risk, discipline and
suspension risk, availability, fixture difficulty and clean-sheet
probability.

Everything here reads from the local cache only. Data comes from
ESPN (see espn.py); where ESPN has no data, the functions say so
instead of guessing.
"""

from .espn import ALL_COMPETITIONS, UCL
from .models import canonical_id

# UEFA rule from 2026/27 (Regulations Article 63.02): as from
# the league phase a player is suspended for one match after
# four yellow cards that did not result in a red, then after
# every subsequent even-numbered yellow (6th, 8th, ...). This
# replaced the old three-then-odd thresholds, which suspended
# every player on 3, 5 or 7 yellows a match early and read a
# player on 3 as already banned instead of one away. All
# yellow cards expire on completion of the quarter-finals
# (63.04) — a pending suspension from a threshold reached in
# the quarter-finals still applies, but no new accumulation
# ban can follow: at most three matches (semi-final legs and
# final) remain, short of the four-yellow threshold.
def _is_ban_threshold(yellows):
    return yellows >= 4 and yellows % 2 == 0


def _next_ban(yellows):
    if yellows < 4:
        return 4
    return yellows + 2 if yellows % 2 == 0 else yellows + 1


def _quarter_finals_complete(store):
    """Whether the quarter-finals are finished, so accumulated
    yellows have expired. Eight finished quarter-final matches
    (four two-legged ties), or any finished semi-final/final,
    prove it; anything less proves nothing."""
    return _expiry_boundary(store)[0]


def _expiry_boundary(store):
    """(quarter-finals complete, first post-expiry day or None).

    A yellow dated on or after the second value was shown
    after the tally expired, so it cannot complete an
    accumulation ban however the season total reads: three
    yellows before the quarter-finals plus one in the
    semi-final first leg is one post-expiry yellow, not the
    four-yellow threshold. With eight finished
    quarter-finals the boundary is the day after the last
    one; a finished semi-final/final alone proves expiry
    before that match, so its own day is post-expiry."""
    from datetime import date, timedelta

    from .elimination import _round_name

    try:
        rows = store.conn.execute(
            "SELECT round, date FROM matches WHERE league = ? "
            "AND state = 'post'", (UCL,)).fetchall()
    except Exception:  # noqa: BLE001 - no matches table, no expiry
        return False, None
    quarter_days = []
    later_days = []
    for round_name, match_date in rows:
        day = match_date[:10] if isinstance(match_date, str) \
            and len(match_date) >= 10 else None
        name = _round_name(round_name)
        if name == "quarter-final":
            quarter_days.append(day)
        elif name in ("semi-final", "final"):
            later_days.append(day)
    if len(quarter_days) < 8 and not later_days:
        return False, None
    boundaries = []
    known_quarter = [day for day in quarter_days if day]
    if len(quarter_days) >= 8 and known_quarter:
        try:
            boundaries.append(
                (date.fromisoformat(max(known_quarter))
                 + timedelta(days=1)).isoformat())
        except ValueError:
            pass
    known_later = [day for day in later_days if day]
    if known_later:
        boundaries.append(min(known_later))
    return True, min(boundaries) if boundaries else None

COMBINED_KEYS = (
    "appearances",
    "minutes",
    "starts",
    "goals",
    "assists",
    "shots",
    "shots_on_target",
    "big_chances_created",
    "big_chances_missed",
    "recoveries",
    "clean_sheets",
    "saves",
    "goals_conceded",
    "yellow_cards",
    "red_cards",
)


def _stat(value):
    """A finite, non-negative stat count. A corrupt value
    ("x", NaN, -2) crashed the combined summary and the
    rotation label, or read as a negative tally."""
    import math

    if isinstance(value, bool):
        return 0.0
    try:
        number = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    # Season counts are whole: 2.9 goals in the combined
    # summary was a tally no match produced.
    return (number if math.isfinite(number) and number > 0
            and number.is_integer() else 0.0)


def league_display_name(league):
    if not isinstance(league, str):
        return league
    return ALL_COMPETITIONS.get(league, league)


def all_comp_summary(store, espn_id):
    """Season stats for one player in every cached competition, plus
    combined totals. Returns {"per_league": {league: stats},
    "combined": {key: total}}."""
    per_league = store.all_comp_stats(espn_id)
    combined = {key: 0 for key in COMBINED_KEYS}
    for stats in per_league.values():
        for key in COMBINED_KEYS:
            combined[key] += _stat(stats.get(key))
    return {"per_league": per_league, "combined": combined}


def rotation_risk(store, espn_id):
    """How safe is this player's place in the team?

    Judged against his team's games, not just the games he
    featured in: starting 3 of 3 appearances is not a safe place
    if the team played 6 and he was on the bench for the last
    two. Uses the last three team games' starter/bench records
    plus season appearance/start shares. Returns (label, detail)
    where label is LOW, MEDIUM or HIGH.
    """
    from .project import participation_profile

    stats = store.player_stats(espn_id) or {}
    apps = _stat(stats.get("appearances"))
    starts_total = min(_stat(stats.get("starts")), apps)
    if apps == 0:
        return "HIGH", "no UCL appearances yet this season"
    row = store.conn.execute(
        "SELECT * FROM players WHERE espn_id = ?", (str(espn_id),)
    ).fetchone()
    player = dict(row) if row else {"espn_id": espn_id, "team_id": None}
    profile = participation_profile(store, player, stats)
    team_games = profile["team_games"]
    recent_games = profile["recent_games"]
    recent_starts = profile["recent_starts"]
    if not team_games:
        ratio = starts_total / apps
        label = "LOW" if ratio >= 0.8 else (
            "MEDIUM" if ratio >= 0.5 else "HIGH")
        return label, (
            f"starts {starts_total:.0f} of {apps:.0f} UCL appearances")
    # Appearances can exceed this club's games after a mid-season
    # move (stats follow the player); a share above 1 read as
    # the safest place in the team.
    app_share = min(apps / team_games, 1.0)
    start_share = min(starts_total / team_games, 1.0)
    recent_share = (
        recent_starts / recent_games if recent_games else start_share)
    if recent_share >= 0.67 and start_share >= 0.6:
        label = "LOW"
    elif (
        (recent_games >= 2 and recent_starts == 0)
        or (recent_share <= 0.34 and app_share <= 0.6)
        or (start_share < 0.35 and recent_share < 0.5)
    ):
        label = "HIGH"
    else:
        label = "MEDIUM"
    detail = (
        f"{apps:.0f} appearances, {starts_total:.0f} starts and "
        f"{_stat(stats.get('minutes')):.0f} minutes in "
        f"{team_games} team games"
    )
    if recent_games:
        detail = (
            f"started {recent_starts} of last {recent_games} UCL "
            f"games; {detail}"
        )
    return label, detail


def discipline(store, espn_id):
    """Yellow/red cards and suspension risk in the UCL. Returns a
    dict with counts and a plain-English risk line."""
    stats = store.player_stats(espn_id) or {}

    def _cards(key):
        # A corrupt count ("x", NaN, -2) crashed the export or
        # read as a clean record with a negative tally.
        if isinstance(stats.get(key), bool):
            return 0
        try:
            value = float(stats.get(key) or 0)
        except (TypeError, ValueError, OverflowError):
            return 0
        import math

        # 2.9 yellows truncating to 2 invented a ban-risk flag;
        # True read as one yellow.
        return (int(value) if math.isfinite(value) and value > 0
                and value.is_integer() else 0)

    yellows = _cards("yellow_cards")
    reds = _cards("red_cards")

    if _is_ban_threshold(yellows):
        risk = (
            f"{yellows} yellows — a one-match ban was due at {yellows}; "
            "check the team sheet for whether it has been served"
        )
    elif yellows == 3:
        risk = "3 yellows — one away from a one-match ban"
    elif yellows > 0:
        next_ban = _next_ban(yellows)
        noun = "yellow" if yellows == 1 else "yellows"
        risk = f"{yellows} {noun} — {next_ban - yellows} away from a ban"
    else:
        risk = "no yellows yet"

    suspended = False
    yellow_ban_determined = False
    red_ban_determined = False
    yellows_expired, post_expiry_from = _expiry_boundary(store)
    # Yellow-card ban: threshold reached in the team's latest
    # finished UCL match means the ban is due next match. If a
    # match has been played since, the ban was served.
    if _is_ban_threshold(yellows):
        yellow_events = store.player_events(
            espn_id, event_type="yellow", since=store.season_start(UCL))
        player_row = store.conn.execute(
            "SELECT team_id FROM players WHERE espn_id = ?",
            (str(espn_id),),
        ).fetchone()
        if yellow_events and player_row and player_row["team_id"]:
            team_matches = store.matches_for_team(
                player_row["team_id"], league=UCL, finished_only=True,
                since=store.season_start(UCL))
            if team_matches:
                latest = max(m["date"] or "" for m in team_matches)
                last_yellow = max(e["date"] or "" for e in yellow_events)
                if last_yellow and len(yellow_events) >= yellows:
                    yellow_ban_determined = True
                if last_yellow and post_expiry_from and \
                        last_yellow[:10] >= post_expiry_from:
                    # The threshold yellow itself came after
                    # the tally expired (three before the
                    # quarter-finals, the fourth in the
                    # semi-final): no accumulation ban can
                    # follow, however the season total reads.
                    # Suspending him for the second leg was
                    # the expiry rule applied to the risk
                    # line but not to the suspension.
                    yellow_ban_determined = True
                    risk = (
                        f"{yellows} yellows — expired after the "
                        "quarter-finals; no yellow-card ban "
                        "can follow")
                elif last_yellow and last_yellow[:10] >= latest[:10]:
                    suspended = True
                    risk = f"{yellows} yellows — suspended for the next match"
                elif last_yellow:
                    # A match has been played since the threshold
                    # yellow, so that ban has been served; the
                    # next one is two yellows away, not due now.
                    next_ban = _next_ban(yellows)
                    risk = (
                        f"{yellows} yellows — ban served; "
                        f"{next_ban - yellows} away from the next ban")
    # Season-scoped like the yellow check above: an unscoped red
    # from a previous season, compared against an unscoped match
    # list, could suspend a player for a ban served a year ago.
    # Dates are compared by day — event dates and match dates do
    # not always carry the same time part, and "2026-12-10" sorts
    # before "2026-12-10T20:00Z" as a string.
    red_events = store.player_events(
        espn_id, event_type="red", since=store.season_start(UCL))
    if red_events:
        # A red in the team's most recent finished UCL match means
        # the player is suspended for the next one.
        team_matches = []
        player = store.conn.execute(
            "SELECT team_id FROM players WHERE espn_id = ?",
            (str(espn_id),),
        ).fetchone()
        if player and player["team_id"]:
            team_matches = store.matches_for_team(
                player["team_id"], league=UCL, finished_only=True,
                since=store.season_start(UCL),
            )
        if team_matches:
            latest = max(m["date"] or "" for m in team_matches)
            last_red = max(e["date"] or "" for e in red_events)
            if last_red and len(red_events) >= reds:
                red_ban_determined = True
            if last_red and last_red[:10] >= latest[:10]:
                suspended = True
                # Keep the yellow-card line too: replacing it hid
                # how close the player is to the next ban.
                risk = ("sent off in the last UCL match — suspended "
                        f"for the next match; {risk}")
    # Yellows expire on completion of the quarter-finals: a
    # player on 3 (or 5) yellows was flagged one away from a
    # ban through the semi-finals and final, when no
    # accumulation ban can follow — at most three matches
    # remain, short of the four-yellow threshold. A pending
    # suspension from a threshold reached in the
    # quarter-finals still applies, so a suspended player
    # keeps that line, and an undated threshold tally stays
    # unconfirmed below rather than expiring on a guess —
    # until his team has played a semi-final: a pending
    # quarter-final ban was served in that leg, and a
    # threshold reached after expiry is no ban at all, so
    # either way nothing is due for the next match. Leaving
    # it unconfirmed discounted him through the final.
    if yellows_expired and _is_ban_threshold(yellows) \
            and not yellow_ban_determined and not suspended:
        from .elimination import _round_name

        player_row = store.conn.execute(
            "SELECT team_id FROM players WHERE espn_id = ?",
            (str(espn_id),),
        ).fetchone()
        if player_row and player_row["team_id"]:
            team_matches = store.matches_for_team(
                player_row["team_id"], league=UCL,
                finished_only=True,
                since=store.season_start(UCL))
            if any(_round_name(m.get("round")) in
                   ("semi-final", "final")
                   for m in team_matches):
                yellow_ban_determined = True
    if yellows_expired and not suspended and yellows and not (
            _is_ban_threshold(yellows)
            and not yellow_ban_determined):
        risk = (
            f"{yellows} yellows — expired after the "
            "quarter-finals; no yellow-card ban can follow")
    # A threshold tally (or a red) with no event record to
    # date it is not a clean bill: the ban may be due next
    # match or already served, and the data cannot say. The
    # risk line said "check the team sheet" for yellows but
    # a red with no yellows read as "no yellows yet", and
    # nothing machine-readable carried the doubt at all.
    ban_unconfirmed = bool(
        not suspended and (
            (_is_ban_threshold(yellows)
             and not yellow_ban_determined)
            or (reds > 0 and not red_ban_determined)))
    if ban_unconfirmed and reds > 0 and not red_ban_determined:
        risk = (
            f"{reds} red card{'s' if reds != 1 else ''} — "
            "whether the ban has been served is unconfirmed; "
            + risk)
    return {
        "yellow_cards": yellows,
        "red_cards": reds,
        "risk": risk,
        "suspended": suspended,
        # One yellow from the next threshold, and the
        # quarter-finals not yet complete (after them the
        # tally has expired and no accumulation ban can
        # follow). The dashboard used yellows >= 2, which
        # flagged a player on 4 or 6 yellows (ban just
        # served, two away from the next) as BAN RISK.
        "ban_risk": bool(
            not suspended and not yellows_expired
            and _is_ban_threshold(yellows + 1)),
        "ban_unconfirmed": ban_unconfirmed,
    }


def injury_flag(store, espn_id):
    """Normalised injury status for a player, or None if no injury
    source lists them. Returns {"status": "OUT" | "DOUBT" |
    "SUSPENDED", "injury_type", "return_date", "detail", "source"}.
    Best source first (API-Football, then FPL for Premier League
    clubs or FotMob elsewhere — see store.injuries_for_player).
    Legacy ESPN rows carry free-text statuses ("Out", "Doubtful",
    ...); unknown status text is flagged as a doubt rather than
    trusted."""
    def _text(value):
        return value.strip() if isinstance(value, str) else ""

    def _parse_dt(value):
        # A naive timestamp crashed the age check (naive minus
        # aware); feeds do send them, so read naive as UTC.
        from datetime import datetime, timezone

        if not isinstance(value, str) or not value.strip():
            return None
        try:
            parsed = datetime.fromisoformat(
                value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    for row in store.injuries_for_player(espn_id):
        raw = _text(row.get("status")).upper()
        if raw in ("OUT", "INJURED"):
            status = "OUT"
        elif raw in ("DOUBT", "DOUBTFUL", "QUESTIONABLE"):
            status = "DOUBT"
        elif raw == "SUSPENDED":
            status = "SUSPENDED"
        elif raw in ("AVAILABLE", "FIT", "ACTIVE"):
            # A row explicitly saying fit is not a doubt.
            continue
        else:
            status = "DOUBT"
        detail = _text(row.get("detail")) or _text(
            row.get("injury_type"))
        return_date = row.get("return_date")
        if not isinstance(return_date, str) or not return_date.strip():
            return_date = None
        # An unparseable return ("unknown") is no return date:
        # it read as "expected return unknown" and, below, as a
        # future return that kept an old OUT current forever.
        parsed_return = _parse_dt(return_date) if return_date else None
        if parsed_return is not None and "return" not in detail.lower():
            pretty = parsed_return.strftime("%d %b %Y")
            detail = (
                f"{detail} — expected return {pretty}".strip(" —")
                if detail
                else f"expected return {pretty}"
            )
        # Stale OUT records must not exclude a player forever:
        # a passed return date, or a record untouched for over
        # two weeks, downgrades OUT to DOUBT (never to fit).
        if status == "OUT":
            from datetime import datetime, timezone
            stale = False
            if parsed_return is not None:
                stale = parsed_return.date() < datetime.now(timezone.utc).date()
            # Fuzzy FotMob returns ("Early December 2026",
            # "About 1-2 weeks" from its last-updated date) have
            # no return_date; once that window has passed the
            # OUT is unconfirmed, not current.
            future_return = (parsed_return is not None and not stale) or "out for season" in detail.lower()
            if not stale:
                import re
                from datetime import date, timedelta
                months = {m: i + 1 for i, m in enumerate(
                    ["january","february","march","april","may","june",
                     "july","august","september","october","november",
                     "december"])}
                m = re.search(r"(early|mid|late) ([a-z]+) (\d{4})",
                              detail.lower())
                if m and m.group(2) in months:
                    end_day = {"early": 10, "mid": 20, "late": 28}[m.group(1)]
                    stale = date(int(m.group(3)), months[m.group(2)],
                                 end_day) < datetime.now(timezone.utc).date()
                    future_return = not stale
                m2 = re.search(r"about (\d+)-(\d+) weeks.*?last updated "
                               r"(\d{1,2}) ([a-z]{3}) (\d{4})", detail.lower())
                if m2:
                    mon = {v[:3]: k for k, v in
                           ((i + 1, n) for i, n in enumerate(months))}.get(m2.group(4))
                    if mon:
                        try:
                            # "last updated 99 Nov" crashed the
                            # whole flag; a corrupt fuzzy date is
                            # no date, and a huge week count
                            # overflowed timedelta the same way.
                            base = date(int(m2.group(5)), mon,
                                        int(m2.group(3)))
                            stale = base + timedelta(
                                weeks=min(int(m2.group(2)), 520)) < \
                                datetime.now(timezone.utc).date()
                        except (ValueError, OverflowError):
                            pass
            updated = row.get("updated")
            if updated and not stale and not future_return:
                parsed_updated = _parse_dt(updated)
                if parsed_updated is not None:
                    age = datetime.now(timezone.utc) - parsed_updated
                    stale = age.total_seconds() > 14 * 86400
            # Self-healing: starts recorded after this injury row
            # landed supersede it. Two starts clear it; one start
            # downgrades OUT to DOUBT (never straight to fit).
            starts_after = 0
            if updated:
                parsed_updated = _parse_dt(updated)
                # An unparseable "updated" is missing data, not a
                # reason to crash the whole export: the stale
                # check above already treats it as no timestamp,
                # and no starts can be dated against it either.
                try:
                    if parsed_updated is None:
                        raise ValueError("unparseable updated")
                    updated_date = parsed_updated.date()
                    starts_after = sum(
                        1 for s in store.player_starts(espn_id)
                        if s.get("starter") and s.get("date")
                        and str(s["date"])[:10] > updated_date.isoformat()
                    )
                except (ValueError, AttributeError):
                    starts_after = 0
            if starts_after >= 2:
                continue
            if starts_after == 1:
                stale = True
            if stale:
                status = "DOUBT"
                detail = (detail + " (stale injury record — status unconfirmed)").strip()
        elif status in ("DOUBT", "SUSPENDED"):
            # The stale check used to cover OUT only, so an old
            # SUSPENDED row vetoed a player forever (a ban is one
            # match) and an old DOUBT discounted him forever with
            # no sign the record was old. A record untouched for
            # over two weeks, with no future return date, is
            # unconfirmed: SUSPENDED downgrades to DOUBT and both
            # carry the stale label. Neither becomes "fit".
            from datetime import datetime, timezone
            stale = False
            if parsed_return is not None:
                stale = parsed_return.date() < datetime.now(timezone.utc).date()
            updated = row.get("updated")
            if updated and not stale and parsed_return is None:
                parsed_updated = _parse_dt(updated)
                if parsed_updated is not None:
                    age = datetime.now(timezone.utc) - parsed_updated
                    stale = age.total_seconds() > 14 * 86400
            if stale:
                status = "DOUBT"
                if "stale injury record" not in detail:
                    detail = (detail + " (stale injury record — status unconfirmed)").strip()
        return {
            "status": status,
            "injury_type": row.get("injury_type"),
            "return_date": return_date,
            "detail": detail,
            "source": row.get("source"),
        }
    return None


def _injury_coverage_for_player(store, espn_id):
    """Has a real injury source reported for this player, recently?
    Coverage is a whole league (API-Football) or one team (FPL).
    ESPN fetches never set coverage: its empty lists are known to
    be missing data, not proof of fitness. Returns "fresh",
    "stale" or None: a coverage row from last month used to make
    every unlisted player AVAILABLE indefinitely, the same stale
    claim the dashboard banner exists to prevent. Three days is
    the freshness window store.injuries_for_player already uses
    for a complete sweep."""
    from datetime import datetime, timezone

    coverage = store.injury_coverage()
    scopes = [f"league:{UCL}"]
    player = store.conn.execute(
        "SELECT team_id FROM players WHERE espn_id = ?",
        (str(espn_id),),
    ).fetchone()
    if player and player["team_id"]:
        scopes.append(f"team:{player['team_id']}")
    present = [coverage[scope] for scope in scopes if scope in coverage]
    if not present:
        return None
    for row in present:
        try:
            updated = datetime.fromisoformat(
                str(row.get("updated")).replace("Z", "+00:00"))
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - updated).total_seconds()
        except (TypeError, ValueError):
            continue
        if -3600 <= age < 3 * 86400:
            return "fresh"
    return "stale"


def availability(store, espn_id):
    """Is the player available for the next game? Returns
    (status, detail): AVAILABLE, SUSPENDED, INJURED, DOUBTFUL or
    NO DATA.

    AVAILABLE is only returned when a real injury source reported
    for the player's league or team and the player is absent from
    it. With no injury data at all, the answer is NO DATA — never
    AVAILABLE. (ESPN's injury lists are often empty even when
    players are known to be out, so an empty ESPN list is "no
    data", never proof of fitness.)
    """
    disc = discipline(store, espn_id)
    if disc["suspended"]:
        # The discipline line says which ban it is: a yellow-card
        # ban was reported as a sending-off here.
        return "SUSPENDED", disc["risk"]
    flag = injury_flag(store, espn_id)
    if flag is not None:
        if flag["status"] == "OUT":
            return "INJURED", flag["detail"]
        if flag["status"] == "DOUBT":
            return "DOUBTFUL", flag["detail"]
        return "SUSPENDED", flag["detail"]
    coverage = _injury_coverage_for_player(store, espn_id)
    if coverage == "fresh":
        return "AVAILABLE", "no injury recorded in the latest injury data"
    if coverage == "stale":
        return "NO DATA", "Injury data is stale — availability unconfirmed"
    return "NO DATA", "No injury data available"


def fixture_difficulty(store, team_id, count=3):
    """The team's next `count` UCL fixtures, each rated by opponent
    strength (UCL rank) and home/away. Returns a list of dicts with
    opponent, rank, home, date, rating (EASY/MEDIUM/HARD) and a
    1-3 score (1 = easiest)."""
    standings = {canonical_id(r["espn_id"]): r for r in store.standings(UCL)}
    # Range before float(): a huge int count crashed
    # float() instead of reading as every fixture.
    if isinstance(count, int) and not isinstance(count, bool) \
            and count > 1000000:
        count = 1000000
    elif isinstance(count, bool) \
            or not isinstance(count, (int, float)) \
            or not -1000000 <= count <= 1000000 \
            or not float(count).is_integer():
        count = 0
    count = max(0, int(count))
    fixtures = []
    matches = store.matches_for_team(team_id, league=UCL)
    # Same stale-fixture rule as next_fixture: a "pre" fixture
    # dated before the latest finished match is not upcoming.
    latest_played = max(
        ((m.get("date") or "")[:10] for m in matches
         if m.get("state") == "post" and m.get("date")),
        default="")
    upcoming = [
        m for m in matches
        if m.get("state") in (None, "pre")
        # Only the club's own fixtures, and never against
        # itself: anything else rated a stranger's fixture (or
        # the club as its own opponent) as this club's run.
        and canonical_id(team_id) is not None
        and canonical_id(team_id) in (
            canonical_id(m.get("home_id")),
            canonical_id(m.get("away_id")))
        and canonical_id(m.get("home_id")) is not None
        and canonical_id(m.get("home_id"))
        != canonical_id(m.get("away_id"))
        and not (m.get("date")
                 and str(m["date"])[:10] < latest_played)
    ]
    # Undated fixtures sort last: "" sorted first, so a fixture
    # with no date was priced as the next match ahead of the
    # dated one actually coming up.
    upcoming.sort(key=lambda m: (not m.get("date"), m.get("date") or ""))
    # One row per fixture: a duplicated cache row listed the
    # same match three times as the next three fixtures.
    seen_fixtures = set()
    unique_upcoming = []
    for match in upcoming:
        fixture_id = canonical_id(match.get("espn_id"))
        identity = (("id", fixture_id) if fixture_id is not None
                    else (match.get("date"),
                          canonical_id(match.get("home_id")),
                          canonical_id(match.get("away_id"))))
        if identity in seen_fixtures:
            continue
        seen_fixtures.add(identity)
        unique_upcoming.append(match)
    for match in unique_upcoming[:count]:
        if canonical_id(match["home_id"]) == canonical_id(team_id):
            opponent_id, is_home = match["away_id"], True
            opponent_name = match["away_name"]
        else:
            opponent_id, is_home = match["home_id"], False
            opponent_name = match["home_name"]
        rank = (standings.get(canonical_id(opponent_id)) or {}).get("rank")
        # A corrupt rank (NaN, "x", 0, 99) is no rank: NaN
        # clamped to the easiest score there is, and 99 was
        # silently read as 36th. Unknown rates as average.
        if isinstance(rank, bool):
            rank = None
        try:
            rank = float(rank) if rank is not None else None
        except (TypeError, ValueError, OverflowError):
            rank = None
        if rank is not None:
            import math

            # True was rank 1 (hardest) and 1.5 truncated to it.
            if (not math.isfinite(rank) or not 1 <= rank <= 36
                    or not rank.is_integer()):
                rank = None
            else:
                rank = int(rank)
        # Continuous score from opponent rank (1 = hardest in a
        # 36-team league) instead of three coarse buckets, which
        # rated rank 9 at home and rank 24 at home identically
        # "EASY". 0.5 easiest, 3.5 hardest.
        if rank is None:
            base = 2.0
        else:
            base = 3.5 - (max(1, min(36, rank)) - 1) / 35.0 * 3.0
        score = base + (0.25 if not is_home else -0.25)
        score = max(0.5, min(3.5, score))
        rating = "EASY" if score <= 1.5 else ("MEDIUM" if score <= 2.5 else "HARD")
        fixtures.append(
            {
                "opponent": opponent_name,
                "opponent_id": str(opponent_id),
                "opponent_rank": rank,
                "home": is_home,
                "date": match.get("date"),
                "rating": rating,
                "score": round(score, 1),
            }
        )
    return fixtures


def clean_sheet_probability(store, team_id, opponent_id, is_home):
    """Probability the team keeps a clean sheet, from its defensive
    record against the opponent's attack. Same formula the
    projection model uses (see project.py)."""
    from .project import clean_sheet_probability as _cs_prob

    return _cs_prob(store, team_id, opponent_id, is_home)


def fantasy_price(store, espn_id):
    """UEFA Fantasy price and points-per-cost, if prices are known.

    Returns (price, points_per_cost) — both None for now. UEFA
    Fantasy prices are only visible inside the game itself; no
    public API publishes them, and no free-key service checked
    (API-Football, football-data.org, RapidAPI's Champions League
    API) includes them, so the app does not invent prices. The
    plumbing is here so a price source can fill it in later.
    """
    return None, None
