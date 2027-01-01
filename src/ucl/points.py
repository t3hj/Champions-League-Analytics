"""UCL Fantasy points engine.

Scoring follows the official UEFA Champions League Fantasy rules
(2025-26 and 2026-27, verified 28 Nov 2026):

    Appearance                          1 (all players)
    Playing 60+ minutes                +1 (all players)
    Goal — forward                      4
    Goal — midfielder                   5
    Goal — defender / goalkeeper        6
    Goal from outside the box          +1 (all players)
    Assist                              3 (all players)
    Clean sheet (60+ mins) — GK / DEF   4
    Clean sheet (60+ mins) — MID        1
    Every 3 saves — GK                  1
    Saving a penalty — GK               5
    Every 3 ball recoveries             1 (all players)
    Player of the Match                 3 (all players)
    Winning a penalty                   2 (all players)
    Every 2 goals conceded — GK / DEF  -1
    Conceding a penalty                -1
    Missing a penalty                  -2
    Own goal                           -2
    Yellow card                        -1
    Red card                           -3

What ESPN's data cannot tell us (so these are NOT included):
outside-the-box goals, Player of the Match, penalties won/conceded.

This is an ESTIMATE, not a lower bound, and it used to claim
otherwise while flooring season totals: 12 recoveries over five
games scored 4 points here (12 // 3) when the real per-match
floor could be anything from 0 to 4. ESPN gives season totals,
not per-match lines, so the floored terms (saves, recoveries,
goals conceded) are estimated as appearances x
E[floor(Poisson(total / appearances) / k)] — the same Poisson
floor the projection model uses — and clean sheets are scaled
by starts/appearances without rounding the count first (rounding
1.6 clean sheets to 2 invented 1.6 points for a defender).

Approximations, documented because they matter:
- 60+ minute matches: starts are the proxy (a starter almost
  always reaches 60').
- Clean sheets only count with 60+ minutes, so the clean-sheet
  total is scaled by starts/appearances.
"""

import math
import re

from .models import plain_number

GOAL_POINTS = {"F": 4, "M": 5, "D": 6, "G": 6}
CLEAN_SHEET_POINTS = {"G": 4, "D": 4, "M": 1, "F": 0}

# One alias map for every surface that prices or picks a
# player. Three hand-copied maps drifted: sided and full
# spellings (LCB, Left-Back, Holding Midfielder, Inside
# Forward) priced as no position everywhere, and each
# round's fix had to land three times. Winger/LW/RW stay
# unknown: UEFA classifies wingers either way per player.
POSITION_ALIASES = {
    "G": "G", "GK": "G", "GOALKEEPER": "G",
    "GOAL KEEPER": "G", "GOAL-KEEPER": "G", "KEEPER": "G",
    "D": "D", "DEF": "D", "DF": "D", "DEFENDER": "D",
    "CB": "D", "LCB": "D", "RCB": "D", "LB": "D", "RB": "D",
    "LWB": "D", "RWB": "D", "CENTRE-BACK": "D",
    "CENTRE BACK": "D", "CENTER-BACK": "D",
    "CENTER BACK": "D", "CENTREBACK": "D",
    "CENTERBACK": "D", "FULL-BACK": "D", "FULL BACK": "D",
    "FULLBACK": "D", "WING-BACK": "D", "WING BACK": "D",
    "WINGBACK": "D", "LEFT-BACK": "D", "LEFT BACK": "D",
    "RIGHT-BACK": "D", "RIGHT BACK": "D",
    "LEFT WING-BACK": "D", "RIGHT WING-BACK": "D",
    "SWEEPER": "D", "LIBERO": "D",
    "M": "M", "MID": "M", "MF": "M", "MIDFIELDER": "M",
    "MIDFIELD": "M", "CDM": "M", "DM": "M", "DMF": "M",
    "CM": "M", "CMF": "M", "CAM": "M", "AM": "M",
    "AMF": "M", "LM": "M", "RM": "M", "LDM": "M",
    "RDM": "M", "LCM": "M", "RCM": "M", "LAM": "M",
    "RAM": "M", "DEFENSIVE MIDFIELDER": "M",
    "DEFENSIVE MIDFIELD": "M", "ATTACKING MIDFIELDER": "M",
    "ATTACKING MIDFIELD": "M", "CENTRAL MIDFIELDER": "M",
    "CENTRAL MIDFIELD": "M", "CENTRE MIDFIELDER": "M",
    "CENTER MIDFIELDER": "M", "LEFT MIDFIELDER": "M",
    "RIGHT MIDFIELDER": "M", "WIDE MIDFIELDER": "M",
    "HOLDING MIDFIELDER": "M",
    "BOX-TO-BOX MIDFIELDER": "M",
    "F": "F", "FWD": "F", "FW": "F", "FORWARD": "F",
    "ST": "F", "CF": "F", "SS": "F", "LST": "F", "RST": "F",
    "STRIKER": "F", "CENTRE FORWARD": "F",
    "CENTRE-FORWARD": "F", "CENTER FORWARD": "F",
    "SECOND STRIKER": "F", "INSIDE FORWARD": "F",
    "LEFT FORWARD": "F", "RIGHT FORWARD": "F",
    "TARGET FORWARD": "F", "FALSE NINE": "F",
    # The spellings feeds and managers actually write beside
    # the map above: a Goalie, a Sweeper Keeper, a Centre-Half,
    # sided wing/full/centre-backs, sided/holding/wide
    # midfield, a Deep-Lying Forward and a Target Man all
    # priced as no position.
    "GOALIE": "G", "SWEEPER KEEPER": "G",
    "CENTRE HALF": "D", "CENTER HALF": "D",
    "LEFT WING BACK": "D", "RIGHT WING BACK": "D",
    "LEFT CENTRE BACK": "D", "RIGHT CENTRE BACK": "D",
    "LEFT CENTER BACK": "D", "RIGHT CENTER BACK": "D",
    "LEFT FULL BACK": "D", "RIGHT FULL BACK": "D",
    "LEFT MIDFIELD": "M", "RIGHT MIDFIELD": "M",
    "HOLDING MIDFIELD": "M", "WIDE MIDFIELD": "M",
    "CENTRE MIDFIELD": "M", "CENTER MIDFIELD": "M",
    "BOX TO BOX": "M",
    "DEEP LYING FORWARD": "F", "WITHDRAWN STRIKER": "F",
    "LEFT STRIKER": "F", "RIGHT STRIKER": "F",
    "CENTRE STRIKER": "F", "CENTER STRIKER": "F",
    "TARGET MAN": "F",
    # One-word sided backs and qualified midfielders:
    # "Left Fullback", "Right Wingback", "Central
    # Attacking Midfielder" and "Left Defensive
    # Midfielder" priced as no position beside their
    # spaced/unqualified twins.
    "LEFT FULLBACK": "D", "RIGHT FULLBACK": "D",
    "LEFT WINGBACK": "D", "RIGHT WINGBACK": "D",
    "CENTRAL ATTACKING MIDFIELDER": "M",
    "CENTRAL DEFENSIVE MIDFIELDER": "M",
    "LEFT ATTACKING MIDFIELDER": "M",
    "RIGHT ATTACKING MIDFIELDER": "M",
    "LEFT DEFENSIVE MIDFIELDER": "M",
    "RIGHT DEFENSIVE MIDFIELDER": "M",
    "WIDE ATTACKING MIDFIELDER": "M",
    # The short "mid" forms beside the midfielder twins:
    # "Defensive Mid", "Attacking Mid" and "Left Mid"
    # priced as no position beside "Defensive Midfielder".
    "DEFENSIVE MID": "M", "ATTACKING MID": "M",
    "CENTRAL MID": "M", "CENTRE MID": "M",
    "CENTER MID": "M", "LEFT MID": "M", "RIGHT MID": "M",
    "HOLDING MID": "M", "WIDE MID": "M",
    # The short codes feeds use beside GK/LWB/RWB: a
    # "GKP" keeper and a "WB" wing-back priced as no
    # position beside their long twins.
    "GKP": "G", "WB": "D",
    # Role spellings beside those: a Central Defender, an
    # Inverted Full Back, a Deep-Lying Playmaker, a
    # Ball-Winning Midfielder, a Shadow Striker and a
    # Wide Forward all priced as no position beside their
    # Centre-Back/Full-Back/Holding-Midfielder/Striker
    # twins. Winger stays unknown, as above.
    "SHOT STOPPER": "G", "CENTRAL DEFENDER": "D", "CENTRE DEFENDER": "D",
    "CENTER DEFENDER": "D", "LEFT DEFENDER": "D", "RIGHT DEFENDER": "D",
    "WIDE DEFENDER": "D", "CENTRAL BACK": "D", "CCB": "D",
    "INVERTED FULL BACK": "D", "INVERTED FULLBACK": "D", "ATTACKING FULL BACK": "D",
    "ATTACKING FULLBACK": "D", "DEEP LYING PLAYMAKER": "M", "ADVANCED PLAYMAKER": "M",
    "BALL WINNING MIDFIELDER": "M", "BOX TO BOX MIDFIELD": "M", "LEFT CENTRAL MIDFIELDER": "M",
    "RIGHT CENTRAL MIDFIELDER": "M", "LEFT DEFENSIVE MIDFIELD": "M", "RIGHT DEFENSIVE MIDFIELD": "M",
    "LEFT ATTACKING MIDFIELD": "M", "RIGHT ATTACKING MIDFIELD": "M", "SHADOW STRIKER": "F",
    "FALSE 9": "F", "WIDE FORWARD": "F", "WIDE STRIKER": "F",
    "SECOND FORWARD": "F", "SUPPORT STRIKER": "F", "WITHDRAWN FORWARD": "F",
    "DEEP FORWARD": "F", "ADVANCED FORWARD": "F", "COMPLETE FORWARD": "F",
    "PRESSING FORWARD": "F", "TARGET STRIKER": "F", "LONE STRIKER": "F",
    # Half-backs, number roles, the named midfield roles
    # (regista/mezzala/trequartista), an outside back, a
    # ball-playing defender, a front man/poacher, the
    # WhoScored/J-League codes (DC/DMC/AMC/OMF/SB) and
    # the plural spellings priced as no position beside
    # their singular twins. Winger stays unknown.
    "NETMINDER": "G", "GOALKEEPERS": "G", "OUTSIDE BACK": "D",
    "BALL PLAYING DEFENDER": "D", "BALL PLAYING CENTRE BACK": "D", "BALL PLAYING CENTER BACK": "D",
    "STOPPER": "D", "CENTRE HALF BACK": "D", "INVERTED WING BACK": "D",
    "ATTACKING WING BACK": "D", "DEFENSIVE WING BACK": "D", "OVERLAPPING FULL BACK": "D",
    "DC": "D", "DL": "D", "DR": "D",
    "WBL": "D", "WBR": "D", "SB": "D",
    "DEFENDERS": "D", "CENTRE BACKS": "D", "CENTER BACKS": "D",
    "FULL BACKS": "D", "WING BACKS": "D", "ATTACKING CENTRAL MIDFIELDER": "M",
    "DEFENSIVE CENTRAL MIDFIELDER": "M", "LEFT CENTRAL MIDFIELD": "M", "RIGHT CENTRAL MIDFIELD": "M",
    "DEEP MIDFIELDER": "M", "DEEP MIDFIELD": "M", "ADVANCED MIDFIELDER": "M",
    "REGISTA": "M", "MEZZALA": "M", "TREQUARTISTA": "M",
    "ENGANCHE": "M", "VOLANTE": "M", "ANCHOR MAN": "M",
    "ANCHORMAN": "M", "NUMBER 6": "M", "NO 6": "M",
    "NUMBER 8": "M", "NO 8": "M", "NUMBER 10": "M",
    "NO 10": "M", "HALF BACK": "M", "WING HALF": "M",
    "DMC": "M", "MC": "M", "AMC": "M",
    "ML": "M", "MR": "M", "DML": "M",
    "DMR": "M", "AML": "M", "AMR": "M",
    "OMF": "M", "SMF": "M", "OH": "M",
    "DH": "M", "MIDFIELDERS": "M", "MIDFIELD PLAYER": "M",
    "SHUTTLER": "M", "CARRILERO": "M", "MEDIAPUNTA": "M",
    "CENTRAL PLAYMAKER": "M", "INSIDE LEFT": "F", "INSIDE RIGHT": "F",
    "LEFT INSIDE FORWARD": "F", "RIGHT INSIDE FORWARD": "F", "NUMBER 9": "F",
    "NO 9": "F", "FRONT MAN": "F", "FRONTMAN": "F",
    "MAIN STRIKER": "F", "OUT AND OUT STRIKER": "F", "PENALTY BOX STRIKER": "F",
    "FALSE STRIKER": "F", "ROAMING FORWARD": "F", "AUXILIARY STRIKER": "F",
    "POACHER": "F", "GOAL POACHER": "F", "FORWARDS": "F",
    "STRIKERS": "F",
    # Number roles for the back line and keeper, a
    # custodian/shotstopper, qualified sided backs, a
    # deep-lying/anchor midfielder, a pivot, a cover
    # defender and the F9/B2B codes priced as no position
    # beside their Number 6/9, full-back and striker twins.
    "NUMBER 1": "G", "NO 1": "G", "CUSTODIAN": "G",
    "SHOTSTOPPER": "G", "NUMBER 2": "D", "NO 2": "D",
    "NUMBER 3": "D", "NO 3": "D", "NUMBER 5": "D",
    "NO 5": "D", "INVERTED LEFT BACK": "D",
    "INVERTED RIGHT BACK": "D", "ATTACKING LEFT BACK": "D",
    "ATTACKING RIGHT BACK": "D", "DEFENSIVE LEFT BACK": "D",
    "DEFENSIVE RIGHT BACK": "D", "OVERLAPPING LEFT BACK": "D",
    "OVERLAPPING RIGHT BACK": "D", "UNDERLAPPING FULL BACK": "D",
    "COVER DEFENDER": "D", "COVER CENTRE BACK": "D",
    "COVER CENTER BACK": "D", "DEEP LYING MIDFIELDER": "M",
    "ANCHOR MIDFIELDER": "M", "MIDFIELD ANCHOR": "M",
    "PIVOT": "M", "SINGLE PIVOT": "M", "DOUBLE PIVOT": "M",
    "B2B": "M", "F9": "F", "LINK UP STRIKER": "F",
    "PRESSING STRIKER": "F", "MOBILE STRIKER": "F",
    # A wide/overlapping centre-back, a modern fullback,
    # a bare anchor/DLP/deep playmaker, a creative
    # midfielder, a ball winner, the historical left/
    # right half and the unspaced number forms priced as
    # no position beside their twins. Winger stays
    # unknown.
    "WIDE CENTRE BACK": "D", "WIDE CENTER BACK": "D",
    "OVERLAPPING CENTRE BACK": "D",
    "OVERLAPPING CENTER BACK": "D",
    "MODERN FULLBACK": "D", "MODERN FULL BACK": "D",
    "ANCHOR": "M", "DLP": "M", "DEEP PLAYMAKER": "M",
    "CREATIVE MIDFIELDER": "M", "BALL WINNER": "M",
    "LEFT HALF": "M", "RIGHT HALF": "M",
    "NO10": "M", "NO9": "F", "NO6": "M", "NO8": "M",
    "NO1": "G", "NO2": "D", "NO3": "D", "NO5": "D",
    "#10": "M", "#9": "F", "#6": "M", "#8": "M",
    "#1": "G",
}


def _position_key(value):
    # Hyphen/space/double-space/dots are spelling, not a
    # different position: "Centre  Back", "Inside-Forward",
    # "Defensive-Midfielder", "G.K." and "(ST)" priced as no
    # position beside "Centre Back"/"GK"/"ST".
    text = value.strip().upper().strip("()[]{}:!?\"'")
    text = re.sub(r"[-_\u2010-\u2014]+", " ", text)
    text = text.replace(".", "")
    # "Right-sided Centre Back" is a Right Centre Back:
    # sided is spelling, not a different position.
    return " ".join(word for word in text.split()
                    if word != "SIDED")


_POSITION_LOOKUP = {
    _position_key(name): pos
    for name, pos in POSITION_ALIASES.items()}


def canonical_position(value):
    """A position spelling as G/D/M/F, or None when unknown.

    A combined label ("LB/LWB", "LB & LWB", "LB or LWB") is
    that position only when every named position agrees;
    "DM/CB" spans two lines and stays unknown rather than
    guessing the one UEFA picked. A parenthetical spelling
    ("GK (Goalkeeper)", "Striker (FWD)") is the same
    combined label and read as no position beside its bare
    twin."""
    if not isinstance(value, str):
        return None
    # The whole label first: "Out and Out Striker" is one
    # alias, not two labels joined by "and".
    whole = _POSITION_LOOKUP.get(_position_key(value))
    if whole:
        return whole
    # An annotation with no brackets is the same
    # annotation: "CB captain", "loan striker", "GK
    # vice-captain" and "injured midfielder" priced as no
    # position beside "CB (captain)". A label prefix
    # ("position: CB") and braces/quotes around the
    # annotation are spelling too.
    key = _position_key(value)
    unannotated = " ".join(
        word for word in key.split()
        if word not in (
            "CAPTAIN", "VICE", "LOAN", "INJURED", "DOUBTFUL",
            "SUSPENDED", "BANNED", "UNAVAILABLE", "FIT",
            "AVAILABLE", "STARTER", "SUBSTITUTE", "BENCH",
            "RESERVE", "POSITION", "POS"))
    found_whole = _POSITION_LOOKUP.get(unannotated)
    if found_whole:
        return found_whole
    parts = [part for part in re.split(
        r"[/,()\[\]{}&|;+:]|\b(?:or|and)\b", value, flags=re.I)
        if part.strip()]
    if not parts:
        return None
    # An annotation is not a second position: "CB
    # (captain)", "Striker (loan)" and "GK (vice-captain)"
    # priced as no position because the bracketed word is
    # not a position at all. Only a part that names a
    # different known position conflicts ("GK (ST)" and
    # "DM/CB" stay unknown, as does a label with no known
    # position in it).
    found = {_POSITION_LOOKUP.get(_position_key(part))
             for part in parts} - {None}
    return found.pop() if len(found) == 1 else None


def expected_floor_points(mean_count, per_point):
    """E[floor(X / per_point)] for X ~ Poisson(mean_count).

    Recoveries and saves score 1 per 3, goals conceded cost 1
    per 2 — all floored per match in the real game. Dividing the
    mean by 3 (or 2) overstates every one of those terms: a
    player averaging exactly 3 recoveries does not score a
    recovery point every game, he scores one in about 58% of
    games and two in about 8%. E[floor(X/k)] is the sum over
    points of P(X >= k), P(X >= 2k), ... ."""
    if isinstance(mean_count, bool) or isinstance(per_point, bool):
        return 0.0
    lam = plain_number(mean_count)
    if lam is None:
        return 0.0
    try:
        if int(per_point) != per_point:
            return 0.0
        per_point = int(per_point)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(lam) or lam <= 0 or per_point <= 0:
        return 0.0
    if lam > 500:
        # E[floor(X/k)] = (lam - E[X mod k]) / k, and at this
        # mean the remainder is uniform to far below the 2dp
        # any caller rounds to. Building the pmf out to a mean
        # of 100,000 took seconds (and a corrupt 1e9 would hang
        # the export); the exact recurrence below is for the
        # means a footballer can actually produce.
        return (lam - (per_point - 1) / 2.0) / per_point
    # Poisson pmf by recurrence out from the mode. Starting at
    # zero underflows for a large mean (exp(-300) is 0 in float
    # terms long before the mass at 300), which used to return
    # 0 points for a mean of 300 recoveries a game.
    mode = int(lam)
    pmf = {mode: math.exp(
        -lam + mode * math.log(lam) - math.lgamma(mode + 1))}
    value, k = pmf[mode], mode
    while k > 0:
        value = value * k / lam
        k -= 1
        pmf[k] = value
        if value < 1e-15 and k < lam - 40 * math.sqrt(lam + 1):
            break
    value, k = pmf[mode], mode
    while value > 1e-15 or k <= lam:
        value = value * lam / (k + 1)
        k += 1
        pmf[k] = value
    total = 0.0
    threshold = per_point
    while threshold <= max(pmf):
        tail = sum(prob for count, prob in pmf.items()
                   if count >= threshold)
        if tail < 1e-12:
            break
        total += tail
        threshold += per_point
    return total


def _int(stats, key):
    """A season count: missing, unparsable, non-finite or negative
    values are no count at all, never a negative score. A feed
    glitch that sent -2 appearances used to subtract points."""
    # Plain decimals only: float() read "1_0" goals as ten
    # and priced 32 points for goals nobody scored.
    value = plain_number(stats.get(key))
    if value is None or value <= 0:
        return 0
    # 2.9 goals truncated to 2 plausible ones; a fractional
    # season count is corrupt, not a rounded-down total.
    return int(value) if value.is_integer() else 0


def fantasy_points(stats, position):
    """Estimate UCL Fantasy points from a stat dict (season totals)
    and a position ('G', 'D', 'M' or 'F').

    Returns (total, breakdown) where breakdown maps each scoring
    action to its points, so the numbers can be checked.
    """
    # Full position names are the same position: a
    # "Goalkeeper" scored no clean-sheet or goal points here
    # while the projection and squad rules priced him as a G,
    # and an "ST" forward likewise scored as no position.
    # Detailed spellings price as their position too: a
    # "CB" scored no clean-sheet points and a "Striker"
    # no goal points beside their D/F twins. Winger
    # stays unknown (UEFA classifies wingers either way).
    pos = canonical_position(position) or ""
    if not isinstance(stats, dict):
        stats = {}
    # A UCL season is at most 17 matches; a corrupt
    # appearances count scaled every bounded term with it
    # (a billion appearances scored six billion points).
    # Cap well above any real season, like the per-match
    # bounds below.
    apps = min(_int(stats, "appearances"), 25)
    if not apps:
        # No appearances, no points of any kind: goals, assists
        # and cards recorded against zero appearances are a feed
        # glitch, and scoring them invented 10 points for a
        # player who never played (starts/clean sheets were
        # already gated; the rest were not).
        return 0, {}
    starts = _int(stats, "starts")
    # Starts cannot exceed appearances; a feed that says
    # otherwise would scale clean sheets past the recorded
    # total and invent 60+ minute points. Zero appearances
    # included: 3 starts and 2 clean sheets with no appearances
    # scored 11 points for a player who never played.
    starts = min(starts, apps)

    def _bounded(key, per_appearance):
        # Every count is bounded by appearances, as cards
        # already were: 99 goals in one appearance scored
        # 396 points, 99 penalty saves 495, and 9,999
        # recoveries over three thousand. The caps are far
        # above anything a footballer has done in a match
        # (five goals is the UCL record), so real totals are
        # untouched and only feed glitches are trimmed.
        return min(_int(stats, key), per_appearance * apps)

    breakdown = {}
    breakdown["appearances"] = apps * 1
    breakdown["60+ minutes"] = starts * 1
    # An unknown position is not a forward: defaulting to 4
    # priced a positionless player's goals at the forward rate
    # while his clean sheets scored as no position at all.
    breakdown["goals"] = _bounded("goals", 8) * GOAL_POINTS.get(pos, 0)
    breakdown["assists"] = _bounded("assists", 8) * 3

    # A fractional clean-sheet count is corrupt like every
    # other fractional season count here: 1.5 clean sheets in
    # 2 games scored 6.0 defender points.
    clean_sheets = float(_int(stats, "clean_sheets"))
    if apps:
        # More clean sheets than appearances is a feed glitch,
        # not a 99-clean-sheet defender: cap at appearances
        # before scaling by starts.
        clean_sheets = min(clean_sheets, apps) * starts / apps
    else:
        clean_sheets = 0.0
    breakdown["clean sheets"] = round(
        clean_sheets * CLEAN_SHEET_POINTS.get(pos, 0), 1)

    def floored_total(key, per_point, per_appearance):
        """Estimated season points from a per-match floored term,
        given only the season total (see module docstring)."""
        total_count = _bounded(key, per_appearance)
        if not apps or not total_count:
            return 0.0
        return round(
            apps * expected_floor_points(total_count / apps, per_point), 1)

    # Saves and penalty saves are goalkeeper points in the rules
    # above; a forward with a stray saves count scored them too.
    if pos == "G":
        breakdown["saves"] = floored_total("saves", 3, 30)
        breakdown["penalties saved"] = _bounded("penalties_saved", 4) * 5
    breakdown["recoveries"] = floored_total("recoveries", 3, 60)

    if pos in ("G", "D"):
        breakdown["goals conceded"] = -floored_total(
            "goals_conceded", 2, 20)
    # Cards are bounded by appearances: at most two yellows
    # (the second is the red) and one red per match. A feed
    # glitch recording 99 of each in one appearance scored
    # -396 card points and buried the player.
    breakdown["yellow cards"] = -min(
        _int(stats, "yellow_cards"), 2 * apps)
    breakdown["red cards"] = -min(
        _int(stats, "red_cards"), apps) * 3
    breakdown["own goals"] = -_bounded("own_goals", 4) * 2
    breakdown["penalties missed"] = -_bounded("penalties_missed", 4) * 2

    total = round(sum(breakdown.values()), 1)
    return total, {k: v for k, v in breakdown.items() if v != 0}
