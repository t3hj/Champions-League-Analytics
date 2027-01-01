# Champions League Analytics

An evolving football analytics platform that builds data-driven Champions League squads, analyses player attacking output and evaluates upcoming opponents throughout the competition.

In plain terms: it picks a best projected XI for UCL Fantasy, ranks players by expected points for the next matchday, and shows the league table and fixture difficulty. Projections are estimates to compare players, not guarantees — team news can change them.

**Live dashboard:** https://t3hj.github.io/Champions-League-Analytics/ — no sign-up needed.

**Status:** Live, with honest staleness labels. Data refreshes automatically after matchdays (full refresh Wednesdays and Sundays, injury refresh on other days) when the scheduled run succeeds; if a refresh is missed or a source goes stale, the dashboard shows a stale-data banner with the age of each source instead of presenting old data as current. Premier League injury data comes via FPL; non-Premier-League injury records can be weeks old or missing entirely (FotMob's terms ban automated retrieval, so it is off by default — see "Licence and data") and are labelled stale or missing on the dashboard — check team news before a deadline, and never read a missing injury badge as "fit": it means no source has reported.

## What it does

- Builds data-driven Champions League squads — a best XI in every legal formation, for this gameweek and the next three, with a captain pick
- Analyses player attacking output across the Champions League, domestic leagues and domestic cups
- Evaluates upcoming opponents throughout the competition, with fixture difficulty and clean-sheet probability
- Projects UCL Fantasy points for the next gameweek and explains each pick

## Tech stack

Python · Data Analysis · APIs · JavaScript · Football Analytics


## Usage

The command output below is a snapshot from December 2026 (Matchday 6 era), kept to show the shape of each report — it is not current data. The live dashboard carries its own as-of date and stale-data banner.

### Setup

```bash
pip install -r requirements.txt
python run.py refresh --full   # first run: all 36 teams, 2,731 players, match events
python run.py refresh          # later runs: teams, standings and fixtures only
```

Data is cached locally in `data/ucl.db`, so commands work offline after a refresh.

### Commands

League table, with form and qualification status:

```text
$ python run.py table
 #  Team                    P  W  D  L  GF  GA  GD Pts  Form   Status
 1  Real Madrid             5  5  0  0  18   8 +10  15  WWWWW  R16
 2  Paris Saint-Germain     5  4  1  0  22   7 +15  13  WWWWD  R16
 3  Como                    5  4  0  1  20   6 +14  12  WLWWW  R16
```

Team report — UCL form, domestic league and cup form, recent results and fixtures:

```text
$ python run.py team "Real Madrid"
Real Madrid (RMA)
Status: active — round of 16 zone
UCL league phase: #1 — 15 pts (5W 0D 0L, GD +10)
UCL form (last 5): WWWWW
La Liga: #2 — 33 pts (11W 0D 2L), form WWWWW
All competitions form (last 5): WWWWW

Recent results:
  Tue 24 Nov 2026  Real Madrid 5-1 PSV Eindhoven
  Wed 04 Nov 2026  AEK Athens 2-3 Real Madrid

Upcoming fixtures:
  Wed 09 Dec 2026  Arsenal vs Real Madrid
  Tue 19 Jan 2027  Real Madrid vs LASK Linz

Next 3 UCL fixtures: away at Arsenal (Hard), home to LASK Linz (Easy), away at Shakhtar Donetsk (Easy)
```

Player report — season stats, per-90 rates, UCL Fantasy points and the scout view (all competitions, rotation risk, discipline, availability, fixture difficulty):

```text
$ python run.py player "Kylian Mbappe"
Kylian Mbappé — Forward · Real Madrid · age 27 · #10

UCL this season: 5 apps (5 starts), 447 mins
Attacking: 6 goals, 2 assists, 28 shots (16 on target), 4 big chances created
Other: 12 recoveries, 0 yellow, 0 red
Per 90: 1.21 goals, 0.40 assists, 5.64 shots, 3.22 on target
Fantasy points (UCL, this season): 44 (+5 appearances, +5 60+ minutes, +24 goals, +6 assists, +4 recoveries)

Scout — all competitions:
  Champions League: 5 apps (5 starts), 447 mins, 6 goals, 2 assists
  La Liga: 13 apps (13 starts), 1164 mins, 13 goals, 3 assists
  All competitions: 18 apps (18 starts), 1611 mins, 19 goals, 5 assists
Rotation risk: LOW — started 2 of last 2 UCL games; starts 5 of 5 UCL games overall
Discipline: 0 yellow, 0 red — no yellows yet
Availability: AVAILABLE — no injury or suspension recorded
Next 3 fixtures: away at Arsenal (Hard), home to LASK Linz (Easy), away at Shakhtar Donetsk (Easy)
Value: fantasy price not available — UEFA does not publish fantasy prices through an API, so points per cost cannot be shown
```

Scout view on its own, for a player or a team:

```text
$ python run.py scout "Kylian Mbappe"
$ python run.py scout "Real Madrid"
```

Best XI — the highest projected XI for a gameweek, in any legal formation (4-3-3, 4-4-2, 3-5-2, 4-2-3-1, 3-4-3, 5-3-2, 5-4-1, 5-2-3), within the per-club cap for the stage (3 in the league phase, rising to 8 for the final), with a captain pick (double points):

```text
$ python run.py xi
Best XI — Matchday 6 (Tue 08 Dec 2026) — 4-3-3
Projected 98.59 pts (88.42 pts before the captain's double)
Captain: Harry Kane (C)

GK: Stas Pokatilov (Sabah FK) — 5.17 pts — away at Villarreal; fixture Medium
DEF: Kasper Jørgensen (LASK Linz) — 7.86 pts — 2 goals in 5 games; 2 shots on target; home to Fenerbahce; fixture Easy
...
FWD: Harry Kane (C) (Bayern Munich) — 10.17 pts — 4 goals in 4 UCL games; 3 assists; 7 shots on target; home to Slavia Prague; fixture Easy

$ python run.py xi --formation 3-5-2 --matchday 7
$ python run.py xi --upcoming   # best XI for each of the next 3 gameweeks
```

Head to head, from both teams' schedules (multi-season):

```text
$ python run.py h2h "Real Madrid" "Manchester City"
Real Madrid vs Manchester City — head to head
5 meetings: Real Madrid 4W, 0D, Manchester City 1W (goals 12-6)

  Tue 17 Mar 2026  Manchester City 1-2 Real Madrid
  Wed 11 Mar 2026  Real Madrid 3-0 Manchester City
```

Projected points for the next gameweek, and players to watch:

```text
$ python run.py project --limit 5
Projected points — next UCL gameweek (from Tue 08 Dec 2026)
 #  Player                 Pos  Team               Fixture                       xPts
 1  Harry Kane               F  Bayern Munich      vs Slavia Prague (H)         10.17
 2  Ousmane Dembélé          F  Paris Saint-Germain at Aston Villa (A)            8.73
 3  Cucho Hernández          F  Real Betis         vs Como (H)                   8.63

$ python run.py watch
Players to watch this week
 1. Harry Kane (Bayern Munich) — 10.17 pts projected — 4 goals in 4 UCL games; 3 assists; 7 shots on target; home to Slavia Prague
 2. Ousmane Dembélé (Paris Saint-Germain) — 8.73 pts projected — 4 goals in 4 UCL games; 3 assists; 7 shots on target; away at Aston Villa
```

Elimination status, and upcoming fixtures:

```text
$ python run.py status
League phase in progress — nobody is out yet

Round Of 16 (8):
  # 1  Real Madrid — 15 pts
  ...
Knockout Play-Offs (16):
  # 9  Sporting CP — 10 pts
  ...
Elimination Zone (12):
  #25  AS Roma — 5 pts
  ...

$ python run.py fixtures --team "Arsenal" --limit 3
Upcoming fixtures — Arsenal
  Wed 09 Dec 2026  Arsenal vs Real Madrid
  Wed 20 Jan 2027  Real Betis vs Arsenal
  Wed 27 Jan 2027  Arsenal vs Sabah FK
```

### Dashboard

`python run.py export` writes the latest table, projections, watch list and best XIs to
`docs/data.json`; `docs/index.html` renders it as a static page (no backend,
no build step). The dashboard has a Best XI section: a pitch view with a
formation picker (every legal formation, including 5-4-1 and 5-2-3), tabs for this
gameweek and the next three, and click-a-player swapping (respecting the
per-club cap for the stage). It is published with GitHub Pages: repo Settings → Pages →
Build and deployment → Source: Deploy from a branch → Branch: main,
Folder: `/docs`.

### My UCL Fantasy team

The dashboard has a "My UCL Fantasy team" section: pick a 15-player squad
from the projected player pool (search + position filter), then record each
matchday's starting XI, Tuesday and Wednesday captains, transfers and chips.
It tracks the squad's projected points, the captain's double, transfer
costs and transfer suggestions measured against your own XI — without
going through the assistant. Your squad and matchday choices are stored
in the browser (localStorage, key `uclFantasy.v1`), keyed per matchday,
and never leave your device. "Copy my team JSON" exports the whole state
as one versioned JSON object.

Rules (verified against UEFA's official Fantasy rules page):

- Squad: 15 players — 2 goalkeepers, 5 defenders, 5 midfielders,
  3 forwards. Budget €100m (rising to €105m from Matchday 9).
- Players per club by stage: 3 in the league phase, 4 in the
  play-offs and round of 16, 5 in the quarter-finals, 6 in the
  semi-finals and 8 in the final.
- Starting XI: 11 players in a valid formation — 1 goalkeeper, at
  least 3 defenders, at least 2 midfielders, at least 1 forward.
- Free transfers by matchday: unlimited before Matchdays 1, 9
  and 11; 2 per league-phase matchday with at most 1 unused
  rolling over; then 2, 3, 5, 3, 5, 3 and 5 across the
  knockout matchdays with no rollover. Each extra transfer
  costs 4 points.
- The captain's points are doubled. The captain can be switched
  between the Tuesday and Wednesday games of a matchday — only the
  player holding the armband at the end of the matchday scores double.
- Chips, each usable once per season and never on Matchday 1,
  9 or 11: Wildcard (unlimited transfers for one matchday,
  budget still applies) and Limitless (unlimited transfers for
  one matchday, no budget limit).
- Manual substitutions within a matchday (up to 4 players swapped
  between the Tuesday and Wednesday nights) are a real rule but are
  not modelled yet — the section tracks the XI, captains, transfers
  and chips only.

**Prices — honest limitation:** UEFA publishes no Fantasy prices
through any API, and no free-key service checked includes them, so
the export carries no prices (`prices_available: false`) and the
squad builder enforces positions and the stage per-club cap only — no
budget is shown or enforced, and prices are never invented. That also
means the Limitless chip's "no budget limit" benefit changes nothing
in this tool; the section says so where chips are shown.

**State shape (version 1, localStorage now, repo file later):**

```json
{
  "version": 1,
  "squad": [{"name": "...", "position": "G", "team": "..."}],
  "chipsUsed": {"wildcard": 6, "limitless": null},
  "matchdays": {
    "6": {
      "formation": "4-3-3", "xi": ["..."],
      "captainTue": "...", "captainWed": "...",
      "transfers": [{"out": "...", "in": "..."}],
      "chip": null, "freeAvailable": 2, "rolledIn": 0
    }
  }
}
```

The rules live in `src/ucl/fantasy.py` (the source of truth, covered
by `tests/test_fantasy.py`); the dashboard JavaScript mirrors them
exactly. `src/ucl/export.py` adds the `players` pool (top 500 by
expected points for the current matchday's fixtures) and the current
`matchday` number to `docs/data.json`.

**Sync plan (not built yet):** the state above already maps 1:1 onto
a future repo file, `docs/ucl-fantasy-team.json`. The recommended path
is two steps. First, manual: "Copy my team JSON" on the page, paste it
into `docs/ucl-fantasy-team.json` in the repo (already implemented —
the page reads that file on load when it exists and uses it as the
starting state if the browser has nothing saved). Second, one-click:
a small "Save to repo" button that commits the same JSON through the
GitHub API with a fine-grained personal access token the user pastes
once (stored only in their browser) — no server, no cost. The daily
refresh workflow never touches the file, so it cannot be overwritten
by a scheduled run. The same shape and plan are used by the FPL Scout
dashboard, so the two stay consistent.

## How it works

- **Data source:** the ESPN public API (no key needed). `src/ucl/espn.py` is
  the only module that talks to ESPN, so the source can be swapped later.
  Injuries for Premier League clubs come from the Fantasy
  Premier League bootstrap data (`src/ucl/fpl.py`) — it has
  exact return dates and chance-of-playing percentages.
  FotMob (`src/ucl/fotmob.py`, keyless) would cover all 36
  clubs but is off by default (see below). API-Football
  (`src/ucl/api_football.py`, key from the `API_FOOTBALL_KEY`
  environment variable or the repo secret of the same name) is tried
  first via a date-only probe (`/injuries?date=`); if that returns
  real current-season injuries it becomes the primary source, because
  it is the only one of the three with terms that allow this use.
  FotMob is unofficial and its terms ban automated retrieval, so
  it is **off by default**: the refresh only calls it when
  `UCL_ENABLE_FOTMOB=1` is set by someone who has permission.
  Respecting its bot block was never the same as having
  permission to scrape it. Without it (and without a working
  API-Football key) non-Premier-League players show "No injury
  data available" rather than AVAILABLE — unknown, honestly
  labelled, instead of scraped.
- **Cache:** a local SQLite database (`data/ucl.db`) holds teams, standings,
  matches, players, season stats and per-match goal/assist/card events.
- **Injuries and doubts:** players recorded OUT are excluded from the best
  XI and from projections entirely. DOUBT players stay eligible at a
  discounted projection (marked down by a flat 0.8, whatever the detail
  says — the sources do not publish a reliable chance percentage for
  non-Premier-League clubs), flagged DOUBT in the XI reason, the
  alternates, projections and the watch list. The flag is information,
  not a second veto on top of the discount. The scout view only says
  AVAILABLE when a real injury source has reported for the player's league or team and
  the player is absent from it; with no injury data at all it says
  "No injury data available" — never AVAILABLE. Return dates from FotMob
  are fuzzy text ("Late January 2027", "About 1-2 weeks"), stored and
  shown verbatim with the day FotMob last updated them — an early
  estimate can be optimistic. The fuzzy text is parsed only to decide
  when a record has gone stale (its return window has passed), never
  shown as an exact return date. A SUSPENDED or DOUBT record untouched
  for over two weeks is labelled stale, and a stale suspension
  downgrades to DOUBT rather than vetoing the player forever. Free
  API-Football keys do not cover the current season (the API answers
  with a plan error), so the date probe is expected to fail until the
  key can see season 2026; the app records the probe outcome in the
  store (`injuries_api_football_date_probe`) so the scheduled run's
  logs show which source was used. Injuries refresh daily on their own
  (`ucl refresh-injuries`, Mon/Tue/Thu/Fri/Sat in the scheduled
  workflow) as well as in the full refresh on Wednesdays and Sundays.
- **Fantasy points:** the official UCL Fantasy scoring rules (2025-26 and
  2026-27 are the same): appearance 1, 60+ minutes 1, goal 4 (forward) /
  5 (midfielder) / 6 (defender or goalkeeper), goal from outside the box
  +1, assist 3, clean sheet 4 (goalkeeper/defender) / 1 (midfielder),
  save 1 per 3, penalty save 5, goal conceded −1 per 2
  (goalkeeper/defender), conceding a penalty −1, penalty missed −2,
  yellow −1, red −3, own goal −2, every 3 recoveries 1, Player of the
  Match 3, winning a penalty 2.
- **Projections:** per-90 rates (goals, assists, recoveries, yellow and
  red cards, saves) shrunk towards positional priors, adjusted for
  opponent leakiness (goals conceded per game vs the league average)
  and home/away, scaled by expected minutes; a goalkeeper's saves
  rate scales with the opponent's scoring rate instead from starts, appearances
  and recent team sheets. Goalkeepers and defenders also carry an
  expected goals-conceded deduction. The floored terms
  (recoveries and saves per 3, conceded per 2) use the Poisson
  expectation of the floor, not the mean divided by 3 or 2,
  and clean-sheet probability is exp(-expected concessions)
  from the same team/opponent mean as the conceded deduction
  (the deduction additionally scales by expected minutes on
  the pitch; the clean-sheet term weights by the chance of
  reaching 60 minutes). Recoveries matter: a typical
  midfielder makes 4–5 a game, worth about 1.5 points. There is no
  bookmaker-odds input and no xG (ESPN publishes neither for this
  competition), so the opponent adjustment is the team's own record,
  shrunk towards the league average — a guide, not a market price.
- **Elimination:** ranks 1–8 go straight to the round of 16, 9–24 to the
  knockout play-offs, 25–36 are out after Matchday 8 (no Europa League
  drop-down); play-off, round-of-16, quarter-final and semi-final losers
  are out at each step. Before Matchday 8 completes, ranks 25–36 are shown
  as "in the elimination zone" and nobody is out yet. Knocked-out teams and
  their players are excluded from projections, the watch list and the stat
  checker.

## Limitations

- Season fantasy points are an estimate, not a lower bound:
  outside-the-box goals, Player of the Match and penalties
  won/conceded are not in the ESPN data, and the per-match floored
  terms (saves, recoveries, goals conceded) are estimated from
  season totals with a Poisson floor rather than flooring the
  total, which overstates them.
- In the season-points estimate only, 60+ minute matches are
  proxied by starts and clean sheets are scaled by
  starts/appearances. Projections use the participation
  profile (last-three team sheets, expected minutes) instead.
- A player scoring twice in one match shows one goal entry in recent
  involvement (events are keyed by player, match and event type); season
  totals are the source of truth.
- No xG (ESPN has none).
- Domestic league form is unavailable for LASK Linz, Sabah FK, Shakhtar
  Donetsk, Slavia Prague and Slovan Bratislava (their leagues have no
  working ESPN slug).
- Cup coverage: ESPN serves cup fixtures and results for the FA Cup,
  Carabao Cup, Copa del Rey, DFB-Pokal, Coppa Italia, Coupe de France
  and KNVB Cup, but per-player cup season stats are only available where
  ESPN serves them (currently the DFB-Pokal) — other cups show fixtures
  and form, not player stats. No cup competition is covered by ESPN for
  the Portuguese, Belgian, Turkish, Swiss, Scottish, Danish, Czech,
  Greek, Norwegian or Cypriot leagues.
- Injuries: ESPN's injury lists are empty even for teams with known
  injuries, so ESPN data never counts as injury coverage — availability
  shows "No injury data available" unless FotMob, FPL or API-Football
  has reported for the player's league or team. API-Football's free tier
  does not cover the current season; see "Injuries and doubts" above.
  Run `API_FOOTBALL_KEY=... python scripts/probe_api_football.py` to
  check whether a key can see season 2026 (run it on a machine that can
  reach v3.football.api-sports.io).
- Fantasy prices: UEFA does not publish fantasy prices through any API
  (and no free-key service checked includes them), so there is no value
  (points per cost) column. Prices are never invented.
- Projections and the best XI cover the next gameweek by default; use
  `ucl xi --matchday N` or `--upcoming` for later gameweeks.
- Players with no UCL appearances this season are not projected and do
  not appear in the dashboard player pool, so a January signing or a
  long-term absentee returning to fitness cannot be picked in the
  squad builder until he has played. That is a gap, stated plainly
  rather than filled with an invented projection.

## Project structure

```text
run.py                  Entry point: python run.py <command>
requirements.txt        requests (only dependency)
scripts/
  probe_api_football.py Check whether an API-Football key can see the
                        current season (needs API_FOOTBALL_KEY)
src/ucl/
  espn.py               The only module that talks to ESPN
  api_football.py       API-Football injuries client (keyed)
  fotmob.py             FotMob injuries client (keyless, all 36 clubs;
                        unofficial — see "How it works")
  fpl.py                Fantasy Premier League injuries (keyless,
                        Premier League clubs only)
  injuries.py           Maps injury records onto cached players
  store.py              SQLite cache
  models.py             Dataclasses
  form.py               Form strings (WWDLW)
  points.py             UCL Fantasy points engine
  fantasy.py            UCL Fantasy team rules (squad, transfers,
                        captain switch, chips) — source of truth
                        for the dashboard's "My UCL Fantasy team"
  project.py            Expected-points projection model
  picks.py              Weekly watch list
  elimination.py        Qualification / elimination tracking
  scout.py              All-competition stats, rotation, discipline,
                        availability, fixture difficulty
  xi.py                 Starting XI builder (formations, gameweeks,
                        captain pick, club cap)
  export.py             Dashboard JSON export
  cli.py                Commands
tests/                  Unit tests (offline, seeded cache)
docs/                   Static dashboard (index.html + data.json)
```

## Injury data (self-sufficient, free only)

Sources in order: API-Football date probe (only if a key is set),
FotMob (unofficial, terms ban automated retrieval — off unless
`UCL_ENABLE_FOTMOB=1`; if bot-blocked the pipeline respects the
block and cools down 72h, never bypasses it), and
the official FPL API for Premier League clubs. ESPN injury lists
are empty and are not trusted. Stale records downgrade OUT to
DOUBT when their return window passes, and clear after a player
starts twice since the record landed. Per-source health and alerts
are exported in `docs/data.json` (`injury_health`) and printed as
GitHub Actions warnings, so stale non-PL data cannot hide behind a
fresh FPL timestamp.

API-Football's free plan does not include the current season, so
its date probe is refused and it contributes no injury data for
now; the pipeline detects that and says so instead of asking for
a key again. A paid plan is not used. Until a free league-wide
source exists, non-Premier-League availability is labelled stale
rather than presented as fit.

## Licence and data

The code is MIT — see [LICENSE](LICENSE). That licence covers
this project's code only, not the data it displays:
`docs/data.json`, player and club names, and the injury records
remain subject to their providers' terms (ESPN, FotMob, the
Premier League/FPL and API-Football), and nothing here grants
any right to reuse them. FotMob's terms ban automated
retrieval, which is why that source is off by default
(`UCL_ENABLE_FOTMOB=1` is an explicit opt-in for someone with
permission). This is an unofficial fan tool, not affiliated
with or endorsed by UEFA, ESPN, FotMob or the Premier League;
"Champions League" and club names are used descriptively.
