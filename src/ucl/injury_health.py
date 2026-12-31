"""Self-sufficiency for the injury pipeline.

No free source covers all 36 UCL clubs cleanly today (API-Football's
free plan excludes the current season, ESPN's injury lists are
empty, FotMob is unofficial and currently bot-blocked, FPL covers
the Premier League clubs only). So the pipeline must degrade
honestly and heal itself without a human:

- A blocked source (401/403/Turnstile) is respected, not hammered:
  a 72h circuit-breaker cooldown is recorded and the source is
  skipped until it expires, then retried automatically.
- Coverage health is computed per source and exported, so stale
  non-PL data can never hide behind a fresh FPL timestamp.
- Alerts are GitHub Actions ``::warning::`` annotations (visible
  on the run) plus dashboard/export fields — no paid service.
"""

import re
from datetime import datetime, timedelta, timezone

FOTMOB_COOLDOWN_HOURS = 72
STALE_HOURS = 72
CRITICAL_HOURS = 24 * 7


def _parse(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def is_block_error(exc):
    text = str(exc).lower()
    # Negated markers are not a block: "not forbidden" and
    # "no bot challenge encountered" put FotMob in a 72h
    # cooldown for a successful fetch.
    text = re.sub(
        r"\b(not|no|never|without)\b[^.]{0,30}?"
        r"(401|403|turnstile|forbidden|bot challenge|"
        r"verify you are human)",
        "", text)
    # Status codes as standalone numbers: "1403 players fetched"
    # is not a 403, and a Challenge Cup failure is not a bot
    # challenge — substring matching put FotMob in a 72h
    # cooldown for either.
    if re.search(r"(?<![0-9])(401|403)(?![0-9])", text):
        return True
    return any(
        marker in text
        for marker in ("turnstile", "forbidden", "bot challenge",
                       "verify you are human")
    )


def fotmob_cooldown_until(store, now=None):
    """Datetime until which FotMob must be skipped, or None."""
    until = _parse(store.get_meta("fotmob_blocked_until"))
    now = now or datetime.now(timezone.utc)
    return until if until and until > now else None


def record_fotmob_block(store, exc, now=None):
    now = now or datetime.now(timezone.utc)
    until = now + timedelta(hours=FOTMOB_COOLDOWN_HOURS)
    store.set_meta("fotmob_blocked_until", until.isoformat())
    store.set_meta("fotmob_blocked_reason", str(exc)[:300])
    return until


def clear_fotmob_block(store):
    store.set_meta("fotmob_blocked_until", "")
    store.set_meta("fotmob_blocked_reason", "")


def injury_health(store, now=None):
    """Per-source coverage age + alert list, for export/dashboard.

    Status: ok (<=72h), stale (<=7d), critical (>7d or missing
    league-wide coverage). FPL team scopes collapse to one entry.
    """
    now = now or datetime.now(timezone.utc)
    coverage = store.injury_coverage()
    if not isinstance(coverage, dict):
        coverage = {}
    sources = {}
    for scope, cov in coverage.items():
        if not isinstance(cov, dict):
            cov = {}
        source = cov.get("source")
        source = source if isinstance(source, str) and source else "unknown"
        updated = _parse(cov.get("updated"))
        # Only FPL per-club scopes collapse to one entry (the
        # documented rule). Collapsing every source hid a
        # 30-day-stale scope behind a fresh one from the same
        # source and reported overall ok.
        key = (source if isinstance(scope, str)
               and scope.startswith("team:") else (source, scope))
        current = sources.get(key)
        if current is None or (updated and (
                current["updated_dt"] is None
                or updated > current["updated_dt"])):
            sources[key] = {
                "source": source,
                "scope": scope,
                "updated": cov.get("updated"),
                "updated_dt": updated,
            }
    alerts = []
    out = []
    for entry in sorted(sources.values(), key=lambda e: e["source"]):
        updated = entry.pop("updated_dt")
        age_hours = (
            round((now - updated).total_seconds() / 3600, 1)
            if updated else None
        )
        if age_hours is None or age_hours < -1 or age_hours > CRITICAL_HOURS:
            # A timestamp in the future is corrupt, not fresh:
            # it read as ok with a negative age of years.
            status = "critical"
        elif age_hours > STALE_HOURS:
            status = "stale"
        else:
            status = "ok"
        entry["age_hours"] = age_hours
        entry["status"] = status
        out.append(entry)
        if status != "ok":
            alerts.append(
                f"Injury source {entry['source']} is {status} "
                f"(last landed {entry['updated'] or 'never'}); "
                "affected players are downgraded, not trusted as fit."
            )
    league = coverage.get("league:uefa.champions")
    if not isinstance(league, dict):
        league = {}
    league_alert = False
    league_updated = _parse(league.get("updated"))
    if (not league_updated
            or league_updated - now > timedelta(hours=1)
            or now - league_updated > timedelta(hours=CRITICAL_HOURS)):
        probe = store.get_meta("injuries_api_football_date_probe")
        if probe == "plan_error":
            unlock = (
                "API-Football key is set but its free plan refused "
                "current-season injuries (date probe plan_error); "
                "a paid plan or another league-wide source is needed."
            )
        elif probe:
            unlock = f"API-Football date probe last returned: {probe}."
        else:
            unlock = (
                "Unlock: add a free API-Football key as the "
                "API_FOOTBALL_KEY repo secret to test its date probe."
            )
        league_alert = True
        alerts.append(
            "No fresh league-wide injury source: non-Premier-League "
            "clubs rely on stale records (downgraded to DOUBT once "
            "their return window passes or they play again). " + unlock
        )
    cooldown = fotmob_cooldown_until(store, now)
    if cooldown:
        alerts.append(
            f"FotMob is bot-blocked; respecting the block and "
            f"retrying automatically after {cooldown.isoformat()}."
        )
    # A merely stale source is stale, not critical: the old
    # any-alert rule made the three-level status two-level.
    if any(e["status"] == "critical" for e in out) or league_alert:
        overall = "critical"
    elif alerts or any(e["status"] == "stale" for e in out):
        overall = "stale"
    else:
        overall = "ok"
    return {"status": overall, "sources": out, "alerts": alerts}
