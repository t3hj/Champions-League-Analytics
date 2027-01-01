"""Elimination tracking.

UCL format (2026-27, 36-team league phase, 8 matches each):
- Ranks 1-8 go straight to the round of 16.
- Ranks 9-24 go to two-legged knockout play-offs.
- Ranks 25-36 are eliminated after Matchday 8 (no Europa League
  drop-down).
- Play-off, round-of-16, quarter-final and semi-final losers are
  eliminated at each step.

Before Matchday 8 is complete, nobody is out yet: ranks 25-36 are
shown as "in the elimination zone". Knocked-out teams and their
players are excluded from the stat checker, watch list and
projections.
"""

import re

from .models import canonical_id, fixture_key

LEAGUE_PHASE_MATCHES = 8
LEAGUE_PHASE_TEAMS = 36
UCL = "uefa.champions"


def _number(value, low=0, high=None):
    """A whole count in range from a standings field, or None.
    Rank 0 and rank -3 read as the round-of-16 zone, rank 24.5
    as the play-off zone, and played=99 completed the league
    phase: a fractional or out-of-range count is corrupt data,
    not a standing."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip()
        # Same corrupt-count shapes as fantasy._count:
        # "²" isdigit() but not int()-able, and a huge
        # digit string crashes int() on its limit. ASCII
        # only: an Arabic-digit rank read as first place.
        if not value.isascii() \
                or not value.lstrip("-").isdecimal() \
                or len(value) > 19:
            return None
        value = int(value)
    if isinstance(value, float):
        if not value.is_integer():
            return None
        value = int(value)
    if not isinstance(value, int):
        return None
    if value < low or (high is not None and value > high):
        return None
    return value


def _rows(store):
    # One row per team, first wins — as everywhere else a
    # duplicated cache row is de-duplicated. Keeping every row
    # let a contradictory duplicate (played 0 after played 8)
    # block league-phase completion for all 36 teams, while
    # team_status read the last duplicate and disagreed.
    rows = []
    seen = set()
    for row in store.standings(UCL) or []:
        if not isinstance(row, dict):
            continue
        key = canonical_id(row.get("espn_id"))
        if key is None:
            continue
        if key in seen:
            continue
        seen.add(key)
        rows.append(row)
    return rows


def _valid_points(row):
    """Points a team can actually hold, or None. Twenty-four
    points from six played (maximum 18) inflated a team's
    ceiling so mathematical elimination never fired, and the
    same impossible total on other rows eliminated teams
    behind it."""
    points = _number(row.get("points"), 0, 3 * LEAGUE_PHASE_MATCHES)
    played = _number(row.get("played"), 0, LEAGUE_PHASE_MATCHES)
    if points is None or played is None or points > 3 * played:
        return None
    return points


def league_phase_complete(store):
    rows = _rows(store)
    # A partial table is not a finished league phase: 25 rows
    # all on 8 played (11 teams missing from the cache)
    # eliminated the team ranked 25th on a feed gap.
    if len(rows) != LEAGUE_PHASE_TEAMS:
        return False
    # Ranks are a permutation of 1-36 in a real table: two
    # teams ranked 25th both read as eliminated on a feed
    # glitch. A table that cannot be the league phase does
    # not finish it.
    if {_number(row.get("rank"), 1, LEAGUE_PHASE_TEAMS)
            for row in rows} != set(range(1, LEAGUE_PHASE_TEAMS + 1)):
        return False
    return all(
        _number(row.get("played"), 0, LEAGUE_PHASE_MATCHES)
        == LEAGUE_PHASE_MATCHES
        for row in rows)


_ROUND_ALIASES = {
    "league stage": "league phase",
    "play offs": "play-offs",
    "playoffs": "play-offs",
    "play off": "play-offs",
    "playoff": "play-offs",
    "knockout play offs": "play-offs",
    "knockout playoffs": "play-offs",
    "knockout round play offs": "play-offs",
    "knockout round playoffs": "play-offs",
    "quarter finals": "quarter-final",
    "quarterfinals": "quarter-final",
    "quarter final": "quarter-final",
    "semi finals": "semi-final",
    "semifinals": "semi-final",
    "semi final": "semi-final",
    "last 16": "round of 16",
    # "Play-off Round" on one leg and "Play-offs" on the
    # other split the tie the same way, and a "Finals" /
    # "Grand Final" loser stayed active because only the
    # exact word "final" counted as one match.
    "play off round": "play-offs",
    "playoffs round": "play-offs",
    "knockout play off round": "play-offs",
    "knockout playoffs round": "play-offs",
    "round of 16 play offs": "play-offs",
    "finals": "final",
    "grand final": "final",
    # One-word and short spellings split a tie the same
    # way, and a league meeting under ESPN's own
    # "Regular Season" name eliminated the loser.
    "quarterfinal": "quarter-final",
    "semifinal": "semi-final",
    "r16": "round of 16",
    "round of sixteen": "round of 16",
    "regular season": "league phase",
    "league": "league phase",
    # Abbreviated and fraction spellings split a tie from
    # its other leg exactly as the long names did.
    "qf": "quarter-final",
    "sf": "semi-final",
    "last 8": "quarter-final",
    "last 4": "semi-final",
    "1/8 finals": "round of 16",
    "1/8 final": "round of 16",
    "eighth finals": "round of 16",
    "eighth final": "round of 16",
    "1/4 finals": "quarter-final",
    "1/4 final": "quarter-final",
    "1/2 finals": "semi-final",
    "1/2 final": "semi-final",
    "playoff round": "play-offs",
    # The singular knockout spelling split a tie from its
    # plural other leg ("Knockout play-offs" / "Knockout
    # play-off"), and RO16 from "Round of 16".
    "knockout play off": "play-offs",
    "knockout playoff": "play-offs",
    "knockout playoff round": "play-offs",
    "round of 16 play off": "play-offs",
    "ro16": "round of 16",
    "knockout stage play offs": "play-offs",
    "knockout stage play off": "play-offs",
    # "Round 16" beside "Round of 16" split a tie the
    # same way.
    "round 16": "round of 16",
    # The spelled-out last sixteen split from "Round of
    # 16", "Group Phase" counted as a knockout round so
    # two league meetings eliminated the loser, and a
    # "Final Match" read as two-legged beside "Final".
    "last sixteen": "round of 16",
    "group phase": "group stage",
    # A bare "Group" (or "Group tie") counted as a
    # knockout round, so two group meetings eliminated
    # the loser beside the "Group stage" spelling.
    "group": "group stage",
    "final match": "final",
    "grand final match": "final",
    # UEFA's own name for the round is the knockout
    # phase play-offs: one leg under that name and the
    # other as plain play-offs split the tie, so the
    # loser stayed active.
    "knockout phase play offs": "play-offs",
    "knockout phase play off": "play-offs",
    "knockout phase playoffs": "play-offs",
    "knockout phase playoff": "play-offs",
}


def _round_name(value):
    # The two legs arrive with feed naming per leg: "Knockout
    # play-offs" and "Play-offs" grouped as two one-leg ties,
    # so the loser was never eliminated. Hyphen-versus-space
    # ("Quarter Finals" / "Quarter-finals") split a tie the
    # same way, a "Champions League Final" was read as a
    # two-legged round so its loser stayed active, and UEFA's
    # own "League Stage" counted as a knockout round.
    # Punctuation is spelling too: "Quarter-final, 1st leg",
    # "Quarter-final (1st leg)" and an en-dash leg separator
    # each split the tie from its second leg, and "League
    # Phase, Matchday 1" counted as a knockout round.
    # Sentence punctuation is spelling too: "Final." read
    # as a two-legged round and its loser stayed active.
    # A venue suffix is not a second leg either: "Final -
    # Wembley", "Final (Budapest)", "Final: Wembley
    # Stadium", "Final 2027 - Budapest" and "Grand Final
    # at Wembley" all read as two-legged rounds, so the
    # final loser stayed active. The separator (or the
    # at/in) is what marks the venue, so it is read before
    # punctuation is stripped below; a replay/leg/match
    # tail is not a venue and keeps its own name, and a
    # quarter/semi-final venue is left alone.
    raw = str(value).strip()
    # The venue suffix was only read after the final:
    # "Quarter-final - Emirates" beside "Quarter-final"
    # split the tie so the loser stayed active, and
    # "League Phase - Wembley" counted as a knockout
    # round that eliminated the loser of a league game.
    # The slash/pipe/at/bullet separators ("Final /
    # Wembley") and a year after the bracket ("Final
    # (Wembley) 2027") hid the final the same way. A
    # replay or third-place tail is not a venue, and a
    # final tail after another round ("Play-offs -
    # Final") is that round's own final, not a venue.
    _head = (
        r"(?:quarter[ -]?finals?|semi[ -]?finals?"
        r"|round\s+of\s+(?:16|sixteen)|last\s+(?:16|sixteen)"
        r"|r16|ro16|qf|sf|last\s+[48]"
        r"|(?:knockout\s+(?:phase\s+|stage\s+|round\s+)?)?"
        r"play[ -]?offs?(?:\s+round)?"
        r"|league\s+(?:phase|stage)|regular\s+season"
        r"|group\s+(?:stage|phase))")
    _final_head = (
        r"(?<!quarter[ -])(?<!semi[ -])"
        r"(?:grand\s+)?finals?(?:\s+match)?")
    venue = re.search(
        r"(?i)\b(" + _head
        + r"(?:\s+(?:1st|2nd|first|second|return|home"
        r"|away)\s+(?:leg|match|game|fixture))?"
        r"(?:\s+\d{4})?)"
        r"\s*(?:[-–—:,(\[/|@•·]|\bat\b|\bin\b)\s*"
        r"(?!\s*(?:replay|third|bronze|consolation"
        r"|grand\s+final|final)\b)"
        r"[^)\]]*[A-Za-zÀ-ÿ][^)\]]*[)\]]?"
        r"(?:\s+\d{4})?\s*$", raw)
    if not venue:
        venue = re.search(
            r"(?i)\b(" + _final_head + r"(?:\s+\d{4})?)"
            r"\s*(?:[-–—:,(\[/|@•·]|\bat\b|\bin\b)\s*"
            r"(?!\s*(?:replay|third|bronze|consolation|leg"
            r"|match|game|tie|round|stage|group|league"
            r"|play)\b)"
            r"[^)\]]*[A-Za-zÀ-ÿ][^)\]]*[)\]]?"
            r"(?:\s+\d{4})?\s*$", raw)
    if not venue:
        # The bare stadium spelling is the same suffix
        # with no separator: "Final Wembley Stadium" and
        # "Champions League Final Puskas Arena" read as
        # two-legged rounds beside the separated forms,
        # and "Quarter-final Emirates Stadium" split
        # its tie from the plain other leg.
        venue = re.search(
            r"(?i)\b((?:" + _head + r"|" + _final_head
            + r")(?:\s+\d{4})?)"
            r"\s+(?:[A-Za-zÀ-ÿ'’.-]+\s+){0,3}"
            r"(?:stadium|arena|park|dome|ground|centre|"
            r"center)\s*$", raw)
    if venue:
        raw = raw[:venue.start()] + venue.group(1)
    name = " ".join(
        re.sub(r"[,()\[\]:.!?]", " ",
               raw.replace("-", " ")
               .replace("\u2013", " ").replace("\u2014", " "))
        .split()).casefold()
    # The article is not part of the round: "The Final"
    # read as a two-legged round beside "Final".
    name = re.sub(r"^the\s+", "", name)
    # A season written with a slash ("2026/27 Final",
    # "Play-offs 2026/27") is the dated round the year
    # rules below already strip with a dash or space; the
    # slash form split the tie and hid the final. Only a
    # four-digit year before the slash, so "1/8 finals"
    # keeps its fraction spelling.
    name = re.sub(r"\b(\d{4})/(\d{2,4})\b", r"\1 \2", name)
    # A year written first is the dated round the rules
    # below strip when it trails: only the final read
    # "2027 Final", so "2027 Quarter-final" split its tie
    # from the undated leg and "2027 League Phase" /
    # "2027 Group Stage" counted as knockout rounds that
    # eliminated the loser of a league or group game.
    # Only before a known round name, so a replay or cup
    # tail keeps its own name.
    name = re.sub(
        r"^(?:\d{4}\s+\d{2,4}|\d{4}|\d{2}/\d{2})\s+"
        r"(?=(?:quarter|semi|round|last|play|knockout"
        r"|league|group|regular|final|grand|r16|ro16"
        r"|qf|sf|eighth)\b)", "", name)
    # A matchday suffix is not a round: "League Phase
    # Matchday 1" counted as a knockout tie, and two such
    # meetings eliminated the loser of a league game. The
    # old group stage is not a knockout round either.
    # The matchday number spelled out is the same
    # matchday: "League phase matchday one" counted as
    # a knockout round beside its digit twin.
    _matchday = (r"(?:matchday|md)\s*(?:\d+|one|two|three"
                 r"|four|five|six|seven|eight|nine|ten)")
    name = re.sub(r"\s+" + _matchday + r"$", "", name)
    # The same matchday written first ("Matchday 8 -
    # League Phase") counted as a knockout round, so two
    # league meetings eliminated the loser.
    name = re.sub(r"^" + _matchday + r"\s+", "", name)
    # A leg suffix is not a round either: "Semi-final
    # 1st Leg" and "Semi-final Second Leg" grouped as
    # two one-leg ties, so the loser stayed active.
    # The leg number spelled out ("Quarter-final leg
    # two", "Leg one Quarter-final") split the tie
    # beside its digit twin.
    # "Leg 1 of 2" and the "return leg" are the same leg
    # suffix again: each split the tie from its other
    # leg and the loser stayed active. The tie word and
    # the match/game spellings of a leg ("Quarter-final
    # tie", "first match", "match 2") split it the same
    # way, and a "Group stage tie" counted as knockout.
    # The home/away and opening/closing legs, the
    # fixture spellings ("second fixture", "fixture 2")
    # and a numbered tie ("Quarter-final tie 1", "Tie 2
    # Quarter-final") split it the same way again.
    name = re.sub(r"\s+ties?(?:\s*[12])?$", "", name)
    name = re.sub(
        r"\s+(?:(?:1st|2nd|first|second|return|home|away"
        r"|opening|closing)"
        r"\s+(?:leg|match|game|fixture)"
        r"|(?:leg|match|game|fixture)\s*(?:[12]|one|two))"
        r"(?:\s+of\s+(?:2|two))?$",
        "", name)
    name = re.sub(r"\s+ties?(?:\s*[12])?$", "", name)
    # The same leg written first ("1st Leg Quarter-final",
    # "Leg 1: Quarter-final") split the tie from its other
    # leg, and a dated final ("Final 2027") read as a
    # two-legged round whose loser stayed active.
    name = re.sub(
        r"^(?:(?:1st|2nd|first|second|return|home|away"
        r"|opening|closing)"
        r"\s+(?:leg|match|game|fixture)"
        r"|(?:leg|match|game|fixture)\s*(?:[12]|one|two))"
        r"(?:\s+of\s+(?:2|two))?"
        r"\s*[:\-]?\s+", "", name)
    name = re.sub(
        r"^tie\s*[12]\s+"
        r"|^tie\s+(?=(?:quarter|semi|round|play|knockout"
        r"|final|group|league|last|r16|qf|sf)\b)",
        "", name)
    # A trailing round/stage word is not a round either:
    # "Quarter-final round" and "Quarter-final stage"
    # split the tie, "Final round" read as two-legged,
    # and "League phase round" / "Group stage round"
    # counted as knockout rounds that eliminated the
    # loser of a league or group game. "Group stage"
    # itself lands on the group alias below.
    while re.search(r"\s+(?:round|stage)$", name):
        name = re.sub(r"\s+(?:round|stage)$", "", name)
    # A group letter is not a knockout round: "Group A"
    # and "Group stage B" counted as knockout rounds, so
    # two group meetings eliminated the loser beside the
    # "Group stage" spelling.
    name = re.sub(r"^group(?: stage| phase)? [a-z]$",
                  "group stage", name)
    # A bare leg number or tie letter is the same leg
    # suffix without the word: "Quarter-final 1" and
    # "Quarter-final 2" (and "Semi-final A" beside
    # "Semi-final B") grouped as separate one-leg ties,
    # so the loser stayed active.
    name = re.sub(
        r"^(quarter final|semi final|play offs|play off"
        r"|round of 16|final) [a-z]$", r"\1", name)
    if re.search(r"^(?:quarter final|semi final|play offs"
                 r"|play off|round of 16|final|league phase"
                 r"|group stage) [12]$", name):
        name = re.sub(r"\s+[12]$", "", name)
    if re.fullmatch(_matchday, name):
        name = "league phase"
    # A year before the competition name ("2027 UEFA
    # Champions League Final") hid the prefix below, so the
    # final read as a two-legged round and its loser stayed
    # active beside "UEFA Champions League Final 2027".
    name = re.sub(
        r"^\d{4}\s+(?=(?:uefa|champions|european|ucl)\b)",
        "", name)
    for prefix in ("uefa champions league ",
                   "champions league ", "european cup ",
                   "ucl ", "uefa "):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    # The prefix strip must come first: "Champions League
    # Final 2027" and "2027 Final" read as two-legged
    # rounds, so the final loser stayed active.
    name = re.sub(
        r"^(?:\d{4}\s+)?(?:final|grand final|finals)"
        r"(?:\s+match)?(?:\s+\d{4})?$", "final", name)
    # A dated knockout round is the same round: "Play-offs
    # 2027" beside "Play-offs" split the tie into two
    # one-leg ties and the loser stayed active, and a
    # season range after the competition name ("UEFA
    # Champions League 2026-27 Final") hid the final the
    # same way.
    name = re.sub(r"\s+\d{4}(?:\s+\d{2,4})?$", "", name)
    name = re.sub(r"^\d{4}\s+\d{2,4}\s+", "", name)
    if name in ("final", "grand final", "finals"):
        name = "final"
    return _ROUND_ALIASES.get(name, name)


def _knockout_ties(store, team_id):
    """Completed knockout ties involving the team, grouped by round
    and opponent. Each tie is a list of finished matches."""
    matches = [
        m for m in store.matches_for_team(
            team_id, league=UCL, since=store.season_start(UCL))
        if isinstance(m, dict)
        and isinstance(m.get("round"), str)
        # Round names arrive with feed casing/spacing: a
        # lowercase "league phase" counted as a knockout tie
        # and eliminated the loser of a league match.
        and _round_name(m["round"]) not in (
            "", "league phase", "group stage")
        and isinstance(m.get("state"), str)
        and m["state"].strip().lower() == "post"
        and m.get("home_id") is not None
        and m.get("away_id") is not None
        and canonical_id(m["home_id"]) != canonical_id(m["away_id"])
        and canonical_id(team_id) in (canonical_id(m["home_id"]), canonical_id(m["away_id"]))
    ]
    # One row per leg: a duplicated first leg read as a
    # completed two-legged tie and eliminated the loser of a
    # single match on aggregate.
    seen = set()
    unique = []
    for match in matches:
        identity = fixture_key(match)
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(match)
    matches = unique
    ties = {}
    for match in matches:
        pair = tuple(sorted([canonical_id(match["home_id"]), canonical_id(match["away_id"])]))
        # Round names arrive with feed casing/spacing per leg:
        # "Round of 16" and "round  of 16" grouped as two
        # one-leg ties, so the loser was never eliminated.
        round_name = _round_name(match["round"])
        key = (round_name, pair)
        ties.setdefault(key, []).append(match)
    return ties


def _tie_loser(tie_matches, team_id):
    """If the tie is decided, return (loser_id, detail). A tie on
    aggregate is left undecided (penalties/extra time are not in
    the data), so the team stays active."""
    team_goals = 0
    opp_goals = 0
    opponent_id = None
    for match in tie_matches:
        if not isinstance(match, dict):
            return None, None
        # Fifteen is the implausible-scoreline line the
        # projection model already draws: a 99-0 feed glitch
        # decided a tie here while every other surface called
        # it missing data.
        home_score = _number(match.get("home_score"), 0, 15)
        away_score = _number(match.get("away_score"), 0, 15)
        if home_score is None or away_score is None:
            # A finished match with no score recorded is missing
            # data, not a 0-0: counting it as one decided ties
            # (and eliminated teams) on a feed gap. A string
            # score crashed the aggregate; True, 1.5, -5 and
            # infinity all summed into a verdict.
            return None, None
        if canonical_id(match.get("home_id")) is not None and canonical_id(match.get("home_id")) == canonical_id(team_id):
            team_goals += home_score
            opp_goals += away_score
            opponent_id = match.get("away_id")
        elif canonical_id(match.get("away_id")) is not None and canonical_id(match.get("away_id")) == canonical_id(team_id):
            team_goals += away_score
            opp_goals += home_score
            opponent_id = match.get("home_id")
        else:
            # Not this team's match at all: the old else branch
            # handed them the away side's goals.
            return None, None
    if team_goals < opp_goals:
        return canonical_id(team_id), f"lost the tie ({team_goals}-{opp_goals} on aggregate)"
    return None, None


def team_status(store, team_id):
    """Returns (status, detail) where status is 'active' or
    'eliminated'."""
    # A decided knockout tie is elimination on its own
    # evidence: it was only checked once the league table
    # read complete, so one corrupt rank (a duplicated
    # 1st, a missing 36th) kept a round-of-16 loser
    # "active" in the play-off zone, and a loser whose
    # standings row was missing read as no data at all.
    for (round_name, _pair), tie_matches in \
            _knockout_ties(store, team_id).items():
        # The final is one match; every earlier round is
        # two legs. "final" as a substring made a one-leg
        # semi-final (and quarter-final) a decided tie, and
        # a third row for a two-legged tie summed into the
        # aggregate as a phantom leg.
        legs = 1 if round_name.strip().lower() == "final" else 2
        if len(tie_matches) != legs:
            continue
        loser, detail = _tie_loser(tie_matches, team_id)
        if loser is not None and loser == canonical_id(team_id):
            return "eliminated", f"{detail} in the {round_name}"
    rows = {canonical_id(r["espn_id"]): r for r in _rows(store)}
    row = rows.get(canonical_id(team_id))
    if row is None:
        return "active", "no standings data"
    rank = _number(row.get("rank"), 1, LEAGUE_PHASE_TEAMS)
    if not league_phase_complete(store):
        # Mathematically eliminated: even winning every remaining
        # game cannot lift the team into the top 24, because at
        # least 24 teams already hold more points than this team
        # can reach. (Slovan, 0 pts with 2 games left and 28 teams
        # on 7+, is the live example.)
        played = _number(row.get("played"), 0, LEAGUE_PHASE_MATCHES)
        points = _valid_points(row)
        # Nobody is mathematically out on corrupt counts: a
        # fractional played count invented a max of 1.5 points.
        max_points = None
        ahead = 0
        if played is not None and points is not None:
            max_points = points + 3 * (LEAGUE_PHASE_MATCHES - played)
            ahead = sum(
                1 for r in rows.values()
                if canonical_id(r["espn_id"]) != canonical_id(team_id)
                and (_valid_points(r) or 0) > max_points
            )
        if ahead >= 24:
            return "eliminated", (
                f"cannot reach the top 24 (max {max_points} pts)"
            )
        if rank is not None and rank >= 25:
            return "active", "in the elimination zone"
        if rank is not None and rank <= 8:
            return "active", "round of 16 zone"
        if rank is not None:
            return "active", "knockout play-off zone"
        return "active", "no valid rank"
    if rank is not None and rank >= 25:
        return "eliminated", f"finished #{rank} in the league phase"
    return "active", "still in the competition"


def eliminated_teams(store):
    """Set of espn_ids of eliminated teams."""
    # Standings rows are not the only clubs there are: a
    # knockout loser whose standings row was missing read as
    # eliminated from team_status but was absent here, so
    # projections kept pricing his players. The team list
    # names every club the cache knows; standings rows cover
    # a store that carries no team list.
    ids = {canonical_id(row["espn_id"]) for row in _rows(store)}
    teams = getattr(store, "teams", None)
    if callable(teams):
        for row in teams(UCL) or []:
            if isinstance(row, dict):
                team_id = canonical_id(row.get("espn_id"))
                if team_id is not None:
                    ids.add(team_id)
    return {
        team_id for team_id in ids
        if team_id is not None
        and team_status(store, team_id)[0] == "eliminated"
    }


def zone_label(store, team_id):
    """Short label for the table: R16, PO, ZONE, OUT or ''."""
    status, detail = team_status(store, team_id)
    if status == "eliminated":
        return "OUT"
    if "elimination zone" in detail:
        return "ZONE"
    if "round of 16" in detail:
        return "R16"
    if "play-off" in detail:
        return "PO"
    return ""
