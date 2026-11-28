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
Points computed here are therefore a lower bound on the official total.

Approximations, documented because they matter:
- 60+ minute matches: ESPN gives season totals, not per-match minutes,
  so starts are used as the proxy (a starter almost always reaches 60').
- Clean sheets only count with 60+ minutes, so the clean-sheet total is
  scaled by starts/appearances.
"""

GOAL_POINTS = {"F": 4, "M": 5, "D": 6, "G": 6}
CLEAN_SHEET_POINTS = {"G": 4, "D": 4, "M": 1, "F": 0}


def _int(stats, key):
    try:
        return int(stats.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def fantasy_points(stats, position):
    """Compute UCL Fantasy points from a stat dict (season totals or a
    single match) and a position ('G', 'D', 'M' or 'F').

    Returns (total, breakdown) where breakdown maps each scoring
    action to its points, so the numbers can be checked.
    """
    pos = (position or "").upper()
    apps = _int(stats, "appearances")
    starts = _int(stats, "starts")

    breakdown = {}
    breakdown["appearances"] = apps * 1
    breakdown["60+ minutes"] = starts * 1
    breakdown["goals"] = _int(stats, "goals") * GOAL_POINTS.get(pos, 4)
    breakdown["assists"] = _int(stats, "assists") * 3

    clean_sheets = float(stats.get("clean_sheets") or 0)
    if apps:
        clean_sheets = clean_sheets * starts / apps
    breakdown["clean sheets"] = (
        int(round(clean_sheets)) * CLEAN_SHEET_POINTS.get(pos, 0)
    )

    breakdown["saves"] = _int(stats, "saves") // 3
    breakdown["penalties saved"] = _int(stats, "penalties_saved") * 5
    breakdown["recoveries"] = _int(stats, "recoveries") // 3

    if pos in ("G", "D"):
        breakdown["goals conceded"] = -(_int(stats, "goals_conceded") // 2)
    breakdown["yellow cards"] = -_int(stats, "yellow_cards")
    breakdown["red cards"] = -_int(stats, "red_cards") * 3
    breakdown["own goals"] = -_int(stats, "own_goals") * 2
    breakdown["penalties missed"] = -_int(stats, "penalties_missed") * 2

    total = sum(breakdown.values())
    return total, {k: v for k, v in breakdown.items() if v != 0}
