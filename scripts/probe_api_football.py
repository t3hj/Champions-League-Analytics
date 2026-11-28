#!/usr/bin/env python3
"""Probe whether an API-Football key can see the current season.

Usage:
    API_FOOTBALL_KEY=<key> python scripts/probe_api_football.py

Calls /status (free, does not count against the daily quota) and
then /injuries?league=2&season=2026, and prints what happened.

Run this on a machine that can reach v3.football.api-sports.io
(the dev VM's egress proxy blocks it, so it cannot run there).
A free key is expected to answer with the plan error "Free plans
do not have access to this season" — that is a useful answer too:
it confirms the key works but cannot see season 2026, so the app
falls back to FPL data for Premier League clubs.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.api_football import (
    ApiFootballClient,
    ApiFootballPlanError,
    ApiFootballError,
)


def main():
    key = os.environ.get("API_FOOTBALL_KEY")
    if not key:
        print("No key: set API_FOOTBALL_KEY first.")
        return 2
    client = ApiFootballClient(api_key=key)
    try:
        status = client.status()
        account = (status.get("response") or {}).get("account") or {}
        print(
            "Account: plan=%s, requests today %s/%s"
            % (
                account.get("plan"),
                (status.get("response") or {}).get("requests", {}).get("current"),
                (status.get("response") or {}).get("requests", {}).get("limit_day"),
            )
        )
    except Exception as exc:
        print(f"/status failed: {exc}")
    try:
        injuries = client.league_injuries()
        print(
            f"Injuries for UCL season 2026: {len(injuries)} players"
        )
        for injury in injuries[:10]:
            print(
                f"  {injury['name']} ({injury.get('team_name')}) — "
                f"{injury.get('type')}: {injury.get('injury_type')}"
            )
        return 0
    except ApiFootballPlanError as exc:
        print(f"Plan error (key works, season not covered): {exc}")
        return 1
    except ApiFootballError as exc:
        print(f"API error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
