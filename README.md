# Champions League Analytics

An evolving football analytics platform that builds data-driven Champions League squads, analyses player attacking output and evaluates upcoming opponents throughout the competition.

**Status:** Currently building.

## What it does

- Builds data-driven Champions League squads
- Analyses player attacking output
- Evaluates upcoming opponents throughout the competition

## Tech stack

Python · Data Analysis · APIs · JavaScript · Football Analytics

## Planned

- Squad builder
- Player attacking output analysis
- Opponent evaluation

## Usage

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

Team report — UCL form, domestic league form, recent results and fixtures:

```text
$ python run.py team "Real Madrid"
Real Madrid (RMA)
Status: active — round of 16 zone
UCL league phase: #1 — 15 pts (5W 0D 0L, GD +10)
UCL form (last 5): WWWWW
La Liga: #2 — 33 pts (11W 0D 2L), form WWWWW

Recent results:
  Tue 24 Nov 2026  Real Madrid 5-1 PSV Eindhoven
  Wed 04 Nov 2026  AEK Athens 2-3 Real Madrid

Upcoming fixtures:
  Wed 09 Dec 2026  Arsenal vs Real Madrid
  Tue 19 Jan 2027  Real Madrid vs LASK Linz
```

Player report — season stats, per-90 rates and UCL Fantasy points:

```text
$ python run.py player "Kylian Mbappe"
Kylian Mbappé — Forward · Real Madrid · age 27 · #10

UCL this season: 5 apps (5 starts), 447 mins
Attacking: 6 goals, 2 assists, 28 shots (16 on target), 4 big chances created
Other: 12 recoveries, 0 yellow, 0 red
Per 90: 1.21 goals, 0.40 assists, 5.64 shots, 3.22 on target
Fantasy points (UCL, this season): 44 (+5 appearances, +5 60+ minutes, +24 goals, +6 assists, +4 recoveries)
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

`python run.py export` writes the latest table, projections and watch list to
`docs/data.json`; `docs/index.html` renders it as a static page (no backend,
no build step). It is published with GitHub Pages: repo Settings → Pages →
Build and deployment → Source: Deploy from a branch → Branch: main,
Folder: `/docs`.

## How it works

- **Data source:** the ESPN public API (no key needed). `src/ucl/espn.py` is
  the only module that talks to ESPN, so the source can be swapped later
  (API-Football is the documented fallback, no signup done yet).
- **Cache:** a local SQLite database (`data/ucl.db`) holds teams, standings,
  matches, players, season stats and per-match goal/assist/card events.
- **Fantasy points:** the official UCL Fantasy scoring rules (2025-26 and
  2026-27 are the same): appearance 1, 60+ minutes 1, goal 4 (forward) /
  5 (midfielder) / 6 (defender) / 10 (goalkeeper), assist 3, clean sheet
  4 (goalkeeper/defender) / 1 (midfielder), save 1 per 3, goal conceded
  −1 per 2 (goalkeeper/defender), penalty missed −2, yellow −1, red −3,
  own goal −2, every 3 recoveries 1.
- **Projections:** per-90 rates adjusted for opponent leakiness (goals
  conceded per game vs the league average) and home/away, multiplied by
  appearance probability from starts/appearances.
- **Elimination:** ranks 1–8 go straight to the round of 16, 9–24 to the
  knockout play-offs, 25–36 are out after Matchday 8 (no Europa League
  drop-down); play-off, round-of-16, quarter-final and semi-final losers
  are out at each step. Before Matchday 8 completes, ranks 25–36 are shown
  as "in the elimination zone" and nobody is out yet. Knocked-out teams and
  their players are excluded from projections, the watch list and the stat
  checker.

## Limitations

- Points are a lower bound on official UCL Fantasy points: outside-the-box
  goals, Player of the Match and penalties won/conceded are not in the
  ESPN data.
- 60+ minute matches are proxied by starts; clean sheets are scaled by
  starts/appearances.
- A player scoring twice in one match shows one goal entry in recent
  involvement (events are keyed by player, match and event type); season
  totals are the source of truth.
- No xG (ESPN has none).
- Domestic league form is unavailable for LASK Linz, Sabah FK, Shakhtar
  Donetsk, Slavia Prague and Slovan Bratislava (their leagues have no
  working ESPN slug).
- Projections cover the next round of fixtures — there is no `--matchday`
  filter (ESPN data carries no matchday number).

## Project structure

```text
run.py                  Entry point: python run.py <command>
requirements.txt        requests (only dependency)
src/ucl/
  espn.py               The only module that talks to ESPN
  store.py              SQLite cache
  models.py             Dataclasses
  form.py               Form strings (WWDLW)
  points.py             UCL Fantasy points engine
  project.py            Expected-points projection model
  picks.py              Weekly watch list
  elimination.py        Qualification / elimination tracking
  export.py             Dashboard JSON export
  cli.py                Commands
tests/                  Unit tests (offline, seeded cache)
docs/                   Static dashboard (index.html + data.json)
```
