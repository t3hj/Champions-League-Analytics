"""Tests for the starting XI builder (offline, seeded cache)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.store import Store
from ucl.xi import (
    FORMATIONS, _best_pick_with_captain, _captains_by_day,
    _exact_pick, _pick_reason,
    alternates, best_xi, canonical_formation, formation_counts,
    gameweek_clusters,
)


def _player(pid, name, pos, team, goals=0, assists=0, saves=0, clean=0):
    return {
        "espn_id": pid, "name": name, "position": pos,
        "position_name": {"G": "Goalkeeper", "D": "Defender",
                          "M": "Midfielder", "F": "Forward"}[pos],
        "team_id": team, "jersey": 1, "age": 25,
    }, {
        "goals": goals, "assists": assists, "shots": goals * 4 + 5,
        "shots_on_target": goals * 2 + 2, "appearances": 5, "minutes": 450,
        "starts": 5, "recoveries": 10, "clean_sheets": clean,
        "saves": saves, "yellow_cards": 0, "red_cards": 0,
    }


def _seed(store):
    store.upsert_teams(
        [
            {"espn_id": "86", "name": "Real Madrid", "abbreviation": "RMA"},
            {"espn_id": "83", "name": "Barcelona", "abbreviation": "BAR"},
            {"espn_id": "148", "name": "PSV Eindhoven", "abbreviation": "PSV"},
            {"espn_id": "359", "name": "Arsenal", "abbreviation": "ARS"},
        ],
        "uefa.champions",
    )
    store.upsert_standings(
        [
            {"espn_id": "86", "rank": 1, "played": 5, "wins": 5, "draws": 0,
             "losses": 0, "goals_for": 18, "goals_against": 8,
             "goal_difference": 10, "points": 15},
            {"espn_id": "359", "rank": 2, "played": 5, "wins": 4, "draws": 1,
             "losses": 0, "goals_for": 12, "goals_against": 3,
             "goal_difference": 9, "points": 13},
            {"espn_id": "83", "rank": 4, "played": 5, "wins": 4, "draws": 0,
             "losses": 1, "goals_for": 18, "goals_against": 7,
             "goal_difference": 11, "points": 12},
            {"espn_id": "148", "rank": 30, "played": 5, "wins": 1, "draws": 1,
             "losses": 3, "goals_for": 4, "goals_against": 9,
             "goal_difference": -5, "points": 4},
        ],
        "uefa.champions",
    )
    store.upsert_matches(
        [
            # Finished games (defence/attack rates).
            {"espn_id": "f1", "league": "uefa.champions", "date": "2026-11-24T20:00Z",
             "home_id": "86", "home_name": "Real Madrid", "home_score": 5,
             "away_id": "148", "away_name": "PSV Eindhoven", "away_score": 1,
             "state": "post", "round": "League Phase"},
            {"espn_id": "f2", "league": "uefa.champions", "date": "2026-11-24T20:00Z",
             "home_id": "83", "home_name": "Barcelona", "home_score": 3,
             "away_id": "359", "away_name": "Arsenal", "away_score": 1,
             "state": "post", "round": "League Phase"},
            # Matchday 6 (Tue/Wed 8-9 Dec 2026).
            {"espn_id": "g1", "league": "uefa.champions", "date": "2026-12-08T20:00Z",
             "home_id": "83", "home_name": "Barcelona", "home_score": None,
             "away_id": "148", "away_name": "PSV Eindhoven", "away_score": None,
             "state": "pre", "round": "League Phase"},
            {"espn_id": "g2", "league": "uefa.champions", "date": "2026-12-09T20:00Z",
             "home_id": "359", "home_name": "Arsenal", "home_score": None,
             "away_id": "86", "away_name": "Real Madrid", "away_score": None,
             "state": "pre", "round": "League Phase"},
            # Matchday 7 (Tue/Wed 19-20 Jan 2027).
            {"espn_id": "g3", "league": "uefa.champions", "date": "2027-01-19T20:00Z",
             "home_id": "86", "home_name": "Real Madrid", "home_score": None,
             "away_id": "83", "away_name": "Barcelona", "away_score": None,
             "state": "pre", "round": "League Phase"},
            {"espn_id": "g4", "league": "uefa.champions", "date": "2027-01-20T20:00Z",
             "home_id": "148", "home_name": "PSV Eindhoven", "home_score": None,
             "away_id": "359", "away_name": "Arsenal", "away_score": None,
             "state": "pre", "round": "League Phase"},
        ]
    )
    players = [
        _player("g1", "Courtois", "G", "86", saves=18, clean=3),
        _player("d1", "Carvajal", "D", "86", goals=2, clean=3),
        _player("d2", "Militão", "D", "86", goals=1, clean=3),
        _player("m1", "Valverde", "M", "86", goals=3, assists=2),
        _player("m2", "Bellingham", "M", "86", goals=4, assists=1),
        _player("f1", "Mbappé", "F", "86", goals=6, assists=2),
        _player("f2", "Vinícius", "F", "86", goals=5, assists=3),
        _player("g2", "ter Stegen", "G", "83", saves=12, clean=2),
        _player("d3", "Koundé", "D", "83", goals=1, assists=1, clean=2),
        _player("d4", "Araújo", "D", "83", goals=1, clean=2),
        _player("m3", "Pedri", "M", "83", goals=1, assists=4),
        _player("m4", "de Jong", "M", "83", goals=0, assists=3),
        _player("f3", "Yamal", "F", "83", goals=4, assists=3),
        _player("f4", "Lewandowski", "F", "83", goals=5, assists=1),
        _player("g3", "Benítez", "G", "148", saves=20, clean=0),
        _player("d5", "Dest", "D", "148", goals=0, assists=2),
        _player("d6", "Boscagli", "D", "148", goals=1),
        _player("m5", "Veerman", "M", "148", goals=1, assists=2),
        _player("m6", "Til", "M", "148", goals=2, assists=0),
        _player("f5", "Luuk de Jong", "F", "148", goals=3, assists=0),
        _player("f6", "Perišić", "F", "148", goals=1, assists=2),
        _player("g4", "Raya", "G", "359", saves=10, clean=3),
        _player("d7", "Saliba", "D", "359", goals=1, clean=3),
        _player("d8", "Gabriel", "D", "359", goals=1, assists=1, clean=3),
        _player("m7", "Rice", "M", "359", goals=2, assists=2),
        _player("m8", "Ødegaard", "M", "359", goals=1, assists=3),
        _player("f7", "Saka", "F", "359", goals=3, assists=3),
        _player("f8", "Gyökeres", "F", "359", goals=4, assists=1),
    ]
    for player, stats in players:
        store.upsert_players([player])
        store.upsert_player_stats(player["espn_id"], stats)
    store.commit()


class TestFormations(unittest.TestCase):
    def test_all_formations_are_eleven_with_one_keeper(self):
        for name, spec in FORMATIONS.items():
            total = sum(spec[pos] for pos in ("G", "D", "M", "F"))
            self.assertEqual(total, 11, name)
            self.assertEqual(spec["G"], 1, name)
            self.assertEqual(len(spec["slots"]), 11, name)


    def test_every_legal_formation_is_offered(self):
        # Rules: at least 3 DEF, 2 MID, 1 FWD, 10 outfielders.
        legal = {
            f"{d}-{m}-{f}"
            for d in range(3, 6) for m in range(2, 6) for f in range(1, 4)
            if d + m + f == 10
        }
        # 4-2-3-1 is the 4-5-1 shape under its usual name.
        offered = {
            ("4-5-1" if name == "4-2-3-1" else name)
            for name in FORMATIONS
        }
        self.assertEqual(offered, legal)


class TestGameweeks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_pick_reason_one_goal_singular(self):
        player = {"espn_id": "231388", "team_id": "86"}
        entry = {
            "player": player,
            "stats": {"goals": 1, "assists": 0, "appearances": 6,
                      "shots_on_target": 1},
            "fixture": None,
        }
        self.assertIn("1 goal in 6 games", _pick_reason(self.store, entry))
        self.assertIn("1 shot on target", _pick_reason(self.store, entry))

    def test_clusters_group_tue_wed(self):
        clusters = gameweek_clusters(self.store)
        self.assertEqual(len(clusters), 2)
        self.assertEqual(clusters[0]["label"], "Matchday 6 (Tue 08 Dec 2026)")
        self.assertEqual(clusters[1]["label"], "Matchday 7 (Tue 19 Jan 2027)")
        self.assertEqual(len(clusters[0]["fixtures"]), 2)
        self.assertEqual(len(clusters[1]["fixtures"]), 2)

    def test_clusters_include_thursday_of_opening_matchday(self):
        # Matchday 1 runs Tue-Thu; the Thursday fixtures formed
        # a phantom matchday and pushed every later label out.
        class FakeStore:
            def upcoming_fixtures(self, league=None, limit=20):
                return [
                    {"date": d, "home_id": str(i),
                     "away_id": str(i + 10)}
                    for i, d in enumerate([
                        "2026-09-15", "2026-09-16", "2026-09-17",
                        "2026-09-29", "2026-09-30"])
                ]

            def standings(self, league):
                return [{"played": 0}]

        clusters = gameweek_clusters(FakeStore(), count=3)
        self.assertEqual(len(clusters), 2)
        self.assertEqual(len(clusters[0]["fixtures"]), 3)
        self.assertEqual(clusters[1]["matchday"], 2)
        # int(inf) raises OverflowError, which the corrupt-count
        # guard missed.
        self.assertEqual(
            gameweek_clusters(FakeStore(), count=float("inf")), [])

    def test_best_xi_shape_and_club_cap(self):
        xi = best_xi(self.store, formation="4-3-3", gameweek=0)
        self.assertFalse(xi["short"])
        self.assertEqual(len(xi["players"]), 11)
        counts = {}
        for slot in xi["players"]:
            counts[slot["position"]] = counts.get(slot["position"], 0) + 1
        self.assertEqual(counts, {"G": 1, "D": 4, "M": 3, "F": 3})
        clubs = {}
        for slot in xi["players"]:
            clubs[slot["team_name"]] = clubs.get(slot["team_name"], 0) + 1
        self.assertLessEqual(max(clubs.values()), 3)
        # Captain is the highest projected scorer, and the total
        # doubles their points.
        top = max(xi["players"], key=lambda s: s["expected_points"])
        self.assertTrue(top["captain"])
        self.assertEqual(xi["captain"], top["player"]["name"])
        self.assertAlmostEqual(
            xi["total_points"],
            xi["total_points_no_captain"] + top["expected_points"],
            places=2,
        )
        # Every slot has coordinates and a reason.
        for slot in xi["players"]:
            self.assertIn("x", slot)
            self.assertIn("y", slot)
            self.assertTrue(slot["reason"])

    def test_best_xi_tue_wed_captains(self):
        # Matchday 6 is split Tue 8 Dec (Barcelona v PSV) and Wed
        # 9 Dec (Arsenal v Real Madrid); each day's captain must be
        # the highest-projected XI player playing that day.
        xi = best_xi(self.store, formation="4-3-3", gameweek=0)
        caps = xi["captains"]
        self.assertIsNotNone(caps["tue"])
        self.assertIsNotNone(caps["wed"])
        names = [s["player"]["name"] for s in xi["players"]]
        self.assertIn(caps["tue"]["player"], names)
        self.assertIn(caps["wed"]["player"], names)
        by_name = {s["player"]["name"]: s for s in xi["players"]}
        tue_teams = {"Barcelona", "PSV Eindhoven"}
        wed_teams = {"Arsenal", "Real Madrid"}
        self.assertIn(
            by_name[caps["tue"]["player"]]["team_name"], tue_teams
        )
        self.assertIn(
            by_name[caps["wed"]["player"]]["team_name"], wed_teams
        )
        for day, teams in (("tue", tue_teams), ("wed", wed_teams)):
            day_players = [
                s for s in xi["players"] if s["team_name"] in teams
            ]
            top = max(day_players, key=lambda s: s["expected_points"])
            self.assertEqual(caps[day]["player"], top["player"]["name"])
            self.assertAlmostEqual(
                caps[day]["expected_points"],
                top["expected_points"],
                places=2,
            )

    def test_best_xi_other_formations(self):
        for formation in ("4-4-2", "3-5-2", "4-2-3-1", "3-4-3", "5-3-2",
                          "5-4-1", "5-2-3"):
            xi = best_xi(self.store, formation=formation, gameweek=0)
            self.assertFalse(xi["short"], formation)
            self.assertEqual(len(xi["players"]), 11, formation)

    def test_best_xi_second_gameweek(self):
        xi = best_xi(self.store, formation="4-3-3", gameweek=1)
        self.assertEqual(xi["label"], "Matchday 7 (Tue 19 Jan 2027)")
        self.assertEqual(len(xi["players"]), 11)

    def test_best_xi_reuses_a_supplied_ranking(self):
        # An empty supplied ranking means no XI, proving the
        # export's shared ranking is used instead of re-ranking.
        xi = best_xi(self.store, formation="4-3-3", gameweek=0,
                     ranked=[])
        self.assertTrue(xi["short"])
        self.assertEqual(
            alternates(self.store, gameweek=0, ranked=[]),
            {"G": [], "D": [], "M": [], "F": []})

    def test_best_xi_fourth_gameweek(self):
        # The export asks for four clusters; best_xi used to
        # re-derive only three, so gameweek 3 came back None and
        # the fourth matchday vanished from the dashboard.
        for week, date in ((2, "2027-02-16"), (3, "2027-03-09")):
            self.store.upsert_matches([
                {"espn_id": f"h{week}a", "league": "uefa.champions",
                 "date": f"{date}T20:00Z", "home_id": "86",
                 "home_name": "Real Madrid", "home_score": None,
                 "away_id": "148", "away_name": "PSV Eindhoven",
                 "away_score": None, "state": "pre",
                 "round": "League Phase"},
                {"espn_id": f"h{week}b", "league": "uefa.champions",
                 "date": f"{date}T20:00Z", "home_id": "83",
                 "home_name": "Barcelona", "home_score": None,
                 "away_id": "359", "away_name": "Arsenal",
                 "away_score": None, "state": "pre",
                 "round": "League Phase"},
            ])
        self.store.commit()
        xi = best_xi(self.store, formation="4-3-3", gameweek=3)
        self.assertIsNotNone(xi)
        self.assertEqual(len(xi["players"]), 11)
        alts = alternates(self.store, gameweek=3, per_position=2)
        self.assertGreater(len(alts["F"]), 0)

    def test_best_xi_out_of_range(self):
        self.assertIsNone(best_xi(self.store, gameweek=5))

    def test_unknown_formation(self):
        with self.assertRaises(ValueError):
            best_xi(self.store, formation="2-3-5")

    def test_alternates(self):
        alts = alternates(self.store, gameweek=0, per_position=3)
        self.assertEqual(set(alts), {"G", "D", "M", "F"})
        self.assertLessEqual(len(alts["F"]), 3)
        self.assertGreater(len(alts["F"]), 0)
        self.assertGreater(
            alts["F"][0]["expected_points"], alts["F"][-1]["expected_points"]
        )

    def test_alternates_skip_out_players_in_a_handed_in_ranking(self):
        def entry(name, status):
            return {
                "player": {"name": name, "espn_id": name,
                           "position": "F", "team_id": "1"},
                "team_name": "Inter", "expected_points": 9.0,
                "stats": {}, "fixture": None,
                "injury_status": status, "injury_detail": "Ankle",
            }
        ranked = [entry("Out Star", "OUT"), entry("Fit Star", None)]
        alts = alternates(self.store, gameweek=0, ranked=ranked)
        self.assertEqual([a["player"] for a in alts["F"]], ["Fit Star"])
        later = alternates(self.store, gameweek=1, ranked=ranked)
        self.assertEqual(len(later["F"]), 2)

    def test_out_player_excluded_from_xi(self):
        # Mbappé is the top forward in this seed; mark him OUT and
        # the XI must pick someone else (and a new captain).
        self.store.upsert_injuries(
            [{"athlete_id": "f1", "status": "OUT",
              "detail": "Ankle injury", "injury_type": "Ankle injury"}],
            "uefa.champions",
            source="api-football",
        )
        xi = best_xi(self.store, formation="4-3-3", gameweek=0)
        self.assertFalse(xi["short"])
        names = [s["player"]["name"] for s in xi["players"]]
        self.assertNotIn("Mbappé", names)
        self.assertNotEqual(xi["captain"], "Mbappé")

    def test_doubt_player_stays_eligible_at_discounted_projection(self):
        # A doubt is discounted in the projection, not vetoed.
        # With the other leading forwards OUT, discounted Mbappé
        # still tops the remaining forwards, so he is picked and
        # flagged, not benched for a fringe certain starter.
        self.store.upsert_injuries(
            [{"athlete_id": "f1", "status": "DOUBT",
              "detail": "Foot injury", "injury_type": "Foot injury"}]
            + [{"athlete_id": pid, "status": "OUT", "detail": "Out"}
               for pid in ("f2", "f4", "f7", "f8")],
            "uefa.champions",
            source="api-football",
        )
        xi = best_xi(self.store, formation="4-3-3", gameweek=0)
        names = [s["player"]["name"] for s in xi["players"]]
        self.assertIn("Mbappé", names)
        mbappe_xi = [s for s in xi["players"]
                     if s["player"]["name"] == "Mbappé"][0]
        self.assertIn("doubtful", mbappe_xi["reason"])
        alts = alternates(self.store, gameweek=0, per_position=5)
        mbappe = [a for a in alts["F"] if a["player"] == "Mbappé"]
        self.assertEqual(len(mbappe), 1)
        self.assertEqual(mbappe[0]["injury_status"], "DOUBT")
        self.assertIn("doubtful", mbappe[0]["reason"])


    def test_current_out_does_not_veto_a_later_matchday(self):
        # OUT today is not OUT forever: the next matchday excludes
        # him, a later one keeps him eligible and says the status
        # is current, not applied.
        self.store.upsert_injuries(
            [{"athlete_id": "f1", "status": "OUT",
              "detail": "Ankle injury", "injury_type": "Ankle injury"}],
            "uefa.champions",
            source="api-football",
        )
        now = best_xi(self.store, formation="4-3-3", gameweek=0)
        self.assertNotIn(
            "Mbappé", [s["player"]["name"] for s in now["players"]])
        later = best_xi(self.store, formation="4-3-3", gameweek=1)
        names = [s["player"]["name"] for s in later["players"]]
        self.assertIn("Mbappé", names)
        slot = [s for s in later["players"]
                if s["player"]["name"] == "Mbappé"][0]
        self.assertEqual(slot["injury_status"], "OUT")
        self.assertIn("currently out", slot["reason"])
        self.assertIn("not applied", slot["reason"])


class TestExactPick(unittest.TestCase):
    def test_matches_brute_force_under_club_cap(self):
        # The old greedy filled positions in five orders; when a
        # club's three slots are contested across positions that
        # is not the best legal XI. Compare the flow pick with
        # exhaustive search on seeded random pools.
        import itertools
        import random

        rng = random.Random(20261231)
        counts = {"G": 1, "D": 2, "M": 2, "F": 1}
        for trial in range(40):
            by_position = {}
            for pos, n in (("G", 3), ("D", 6), ("M", 6), ("F", 4)):
                by_position[pos] = [
                    {"team_name": f"Club {rng.randrange(4)}",
                     "expected_points": round(rng.uniform(0, 9), 2),
                     "player": {"name": f"{pos}{i}"}}
                    for i in range(n)
                ]
            picked = _exact_pick(by_position, counts)
            best = None
            for combo in itertools.product(*(
                itertools.combinations(by_position[pos], counts[pos])
                for pos in ("G", "D", "M", "F")
            )):
                flat = [e for group in combo for e in group]
                clubs = {}
                for e in flat:
                    clubs[e["team_name"]] = clubs.get(e["team_name"], 0) + 1
                if max(clubs.values()) > 3:
                    continue
                total = sum(e["expected_points"] for e in flat)
                if best is None or total > best:
                    best = total
            if best is None:
                self.assertIsNone(picked, trial)
            else:
                self.assertIsNotNone(picked, trial)
                self.assertAlmostEqual(
                    sum(c["expected_points"] for c in picked), best,
                    places=6, msg=str(trial))

    def test_captain_copy_is_in_the_optimised_total(self):
        # The scored total is XI sum + captain's copy. Optimising
        # the sum alone can leave out a star whose double would
        # more than pay for the weaker team-mate his club slot
        # forces in. Compare against exhaustive search on the
        # scored total, not the sum.
        import itertools
        import random

        rng = random.Random(20261230)
        counts = {"G": 1, "D": 2, "M": 2, "F": 1}
        for trial in range(40):
            by_position = {}
            for pos, n in (("G", 3), ("D", 6), ("M", 6), ("F", 4)):
                by_position[pos] = [
                    {"team_name": f"Club {rng.randrange(4)}",
                     "expected_points": round(rng.uniform(0, 12), 2),
                     "player": {"name": f"{pos}{i}"}}
                    for i in range(n)
                ]
            picked = _best_pick_with_captain(by_position, counts)
            best = None
            for combo in itertools.product(*(
                itertools.combinations(by_position[pos], counts[pos])
                for pos in ("G", "D", "M", "F")
            )):
                flat = [e for group in combo for e in group]
                clubs = {}
                for e in flat:
                    clubs[e["team_name"]] = clubs.get(e["team_name"], 0) + 1
                if max(clubs.values()) > 3:
                    continue
                total = (sum(e["expected_points"] for e in flat)
                         + max(e["expected_points"] for e in flat))
                if best is None or total > best:
                    best = total
            if best is None:
                self.assertIsNone(picked, trial)
            else:
                self.assertIsNotNone(picked, trial)
                scored = (sum(c["expected_points"] for c in picked)
                          + max(c["expected_points"] for c in picked))
                self.assertAlmostEqual(scored, best, places=6,
                                       msg=str(trial))


class TestExactPickDuplicates(unittest.TestCase):
    def test_same_player_cannot_fill_two_slots(self):
        def entry(name, team, points):
            return {"player": {"name": name, "espn_id": name},
                    "team_name": team, "expected_points": points}

        star = entry("Star", "A", 10.0)
        by_position = {
            "G": [entry("gk", "B", 1.0)],
            "D": [star, dict(star), entry("d2", "C", 1.0),
                  entry("d3", "D", 1.0), entry("d4", "E", 1.0),
                  entry("nan", "F", float("nan"))],
            "M": [entry("m%d" % i, "T%d" % i, 1.0)
                  for i in range(3)],
            "F": [entry("f%d" % i, "U%d" % i, 1.0)
                  for i in range(3)],
        }
        picked = _exact_pick(
            by_position, {"G": 1, "D": 4, "M": 3, "F": 3})
        names = [c["entry"]["player"]["name"] for c in picked]
        self.assertEqual(names.count("Star"), 1)
        self.assertNotIn("nan", names)
        self.assertEqual(len(names), 11)

    def test_infinite_projection_is_not_forced_in_as_captain(self):
        # _exact_pick drops non-finite projections, but the
        # captain-forcing loop read the raw pool: an infinite
        # projection was forced in and won on an infinite total.
        def entry(name, team, points):
            return {"player": {"name": name, "espn_id": name},
                    "team_name": team, "expected_points": points}

        by_position = {
            "G": [entry("gk", "B", 1.0)],
            "D": [entry("d%d" % i, "T%d" % i, 5.0) for i in range(4)],
            "M": [entry("m%d" % i, "U%d" % i, 5.0) for i in range(3)]
            + [entry("inf", "Z", float("inf"))],
            "F": [entry("f%d" % i, "V%d" % i, 5.0) for i in range(3)],
        }
        picked = _best_pick_with_captain(
            by_position, {"G": 1, "D": 4, "M": 3, "F": 3})
        names = [c["entry"]["player"]["name"] for c in picked]
        self.assertNotIn("inf", names)
        self.assertEqual(len(names), 11)


    def test_unknown_clubs_are_not_one_club_under_the_cap(self):
        # Four defenders whose clubs are unknown ("?") but whose
        # team ids differ: keying the cap by team_name merged
        # them into one club and no legal pick existed.
        def entry(name, team_id, points):
            return {"player": {"name": name, "espn_id": name,
                               "team_id": team_id},
                    "team_name": "?", "expected_points": points}

        by_position = {
            "G": [], "M": [], "F": [],
            "D": [entry("d%d" % i, str(i), 10.0 - i)
                  for i in range(4)],
        }
        picked = _exact_pick(
            by_position, {"G": 0, "D": 4, "M": 0, "F": 0})
        self.assertIsNotNone(picked)
        self.assertEqual(len(picked), 4)
        # Same club id still caps at three, whatever the name.
        by_position["D"] = [
            entry("d%d" % i, "7", 10.0 - i) for i in range(4)]
        self.assertIsNone(_exact_pick(
            by_position, {"G": 0, "D": 4, "M": 0, "F": 0}))


    def test_player_listed_at_two_clubs_keeps_both_rows(self):
        # One footballer, two club rows (a stale pre-transfer row
        # beside the current one). Keeping only his best row
        # threw away the row whose club still had a cap slot:
        # club A's three slots go to the keeper, defender and
        # star, so the second midfield slot is his club-B row at
        # 9.9, not the 1.0 stand-in. He still fills one slot.
        def entry(name, team_id, points, espn_id=None):
            return {"player": {"name": name,
                               "espn_id": espn_id or name,
                               "team_id": team_id},
                    "team_name": "Club %s" % team_id,
                    "expected_points": points}

        by_position = {
            "G": [entry("gk", "1", 5.0)],
            "D": [entry("def", "1", 5.0)],
            "M": [entry("star", "1", 11.0),
                  entry("moved", "1", 10.0, espn_id="moved"),
                  entry("moved", "2", 9.9, espn_id="moved"),
                  entry("weak", "3", 1.0)],
            "F": [entry("fwd", "9", 5.0)],
        }
        picked = _exact_pick(
            by_position, {"G": 1, "D": 1, "M": 2, "F": 1})
        names = [c["entry"]["player"]["name"] for c in picked]
        self.assertEqual(names.count("moved"), 1)
        self.assertNotIn("weak", names)
        self.assertAlmostEqual(
            sum(c["expected_points"] for c in picked), 35.9)

    def test_string_and_boolean_points_are_no_projection(self):
        def entry(name, team, points):
            return {"player": {"name": name, "espn_id": name},
                    "team_name": team, "expected_points": points}

        by_position = {
            "G": [entry("gk", "B", "9"), entry("gk2", "C", 1.0)],
            "D": [entry("d%d" % i, "T%d" % i, 5.0) for i in range(4)],
            "M": [entry("m%d" % i, "U%d" % i, 5.0) for i in range(3)]
            + [entry("bool", "Z", True)],
            "F": [entry("f%d" % i, "V%d" % i, 5.0) for i in range(3)],
        }
        picked = _best_pick_with_captain(
            by_position, {"G": 1, "D": 4, "M": 3, "F": 3})
        names = [c["entry"]["player"]["name"] for c in picked]
        self.assertIn("gk2", names)
        self.assertNotIn("gk", names)
        self.assertNotIn("bool", names)


    def test_wednesday_only_captain_is_not_tuesday(self):
        # 2027-01-20 is a Wednesday, 2027-01-21 a Thursday.
        for date in ("2027-01-20", "2027-01-21"):
            chosen = [{"entry": {
                "player": {"name": "Star", "espn_id": "1"},
                "fixture": {"date": date}}, "expected_points": 5.0}]
            caps = _captains_by_day({"fixtures": [{"date": date}]}, chosen)
            self.assertIsNone(caps["tue"], date)
            self.assertEqual(caps["wed"]["player"], "Star", date)

class TestHandedInRankedList(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(f"{self.tmp.name}/ucl.db")
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _entry(self, pid, pos, status=None):
        return {
            "player": {"espn_id": pid, "name": pid, "position": pos,
                       "team_id": "86"},
            "stats": {"appearances": 5, "goals": 1},
            "fixture": {"home_id": "86", "away_id": "83",
                        "home_name": "Real Madrid",
                        "away_name": "Barcelona",
                        "date": "2026-12-09T20:00Z"},
            "team_name": "Real Madrid", "expected_points": 5.0,
            "injury_status": status, "injury_detail": None,
            "discipline": None,
        }

    def test_alternates_alias_dedupe_and_lowercase_out(self):
        ranked = [self._entry("g1", "GK"), self._entry("g1", "GK"),
                  self._entry("d1", "DEF", status="out"),
                  self._entry("d2", "DEF")]
        out = alternates(self.store, ranked=ranked)
        self.assertEqual([r["player_id"] for r in out["G"]], ["g1"])
        self.assertEqual([r["player_id"] for r in out["D"]], ["d2"])

    def test_alternates_are_top_by_projection_not_input_order(self):
        low = self._entry(0, "MID")
        low["expected_points"] = 1.0
        high = self._entry("m9", "MID")
        high["expected_points"] = 9.0
        mid = self._entry("m5", "MID")
        mid["expected_points"] = 5.0
        out = alternates(
            self.store, per_position=2,
            ranked=[low, dict(low), high, mid])
        self.assertEqual(
            [r["player_id"] for r in out["M"]], ["m9", "m5"])

    def test_alternates_drop_corrupt_projections(self):
        bad = self._entry("g9", "GK")
        bad["expected_points"] = float("inf")
        text = self._entry("g8", "GK")
        text["expected_points"] = "9"
        out = alternates(
            self.store, ranked=[bad, text, self._entry("g1", "GK")])
        self.assertEqual([r["player_id"] for r in out["G"]], ["g1"])

    def test_fractional_gameweek_is_no_gameweek(self):
        self.assertIsNone(best_xi(self.store, gameweek=0.5))
        self.assertEqual(alternates(self.store, gameweek=True), {})

    def test_pick_reason_neither_side_and_season_shots(self):
        entry = self._entry("x1", "M")
        entry["fixture"] = {"home_id": "83", "away_id": "148",
                            "home_name": "Barcelona",
                            "away_name": "PSV Eindhoven",
                            "date": "2026-12-08T20:00Z"}
        entry["stats"] = {"appearances": 5, "goals": 1,
                          "shots_on_target": 7}
        reason = _pick_reason(self.store, entry)
        self.assertNotIn("away at", reason)
        self.assertIn("7 shots on target this season", reason)



class TestExactPickPrecisionAndClusterDates(unittest.TestCase):
    def test_third_decimal_decides_the_exact_pick(self):
        def entry(pid, points):
            return {"player": {"espn_id": pid, "team_id": pid},
                    "team_name": str(pid), "expected_points": points}

        picked = _exact_pick(
            {"G": [entry(1, 5.001), entry(2, 5.004)],
             "D": [], "M": [], "F": []},
            {"G": 1, "D": 0, "M": 0, "F": 0})
        self.assertEqual(picked[0]["entry"]["player"]["espn_id"], 2)

    def test_unreadable_fixture_date_is_no_matchday(self):
        class FakeStore:
            def upcoming_fixtures(self, league=None, limit=200):
                return [
                    {"date": "2027-13-99T20:00Z", "home_id": "1",
                     "away_id": "2"},
                    {"date": "2027-01-19T20:00Z", "home_id": "1",
                     "away_id": "2"},
                    {"date": "2027-01-20T20:00Z", "home_id": "3",
                     "away_id": "4"},
                ]

            def standings(self, league):
                return [{"played": 6}]

        clusters = gameweek_clusters(FakeStore(), count=3)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["matchday"], 7)
        self.assertEqual(len(clusters[0]["fixtures"]), 2)

    def test_duplicated_fixture_row_is_one_match(self):
        class FakeStore:
            def upcoming_fixtures(self, league=None, limit=200):
                row = {"espn_id": "1", "date": "2027-01-19T20:00Z",
                       "home_id": "1", "away_id": "2"}
                return [row, dict(row),
                        {"espn_id": "2",
                         "date": "2027-01-20T20:00Z",
                         "home_id": "3", "away_id": "4"}]

            def standings(self, league):
                return [{"played": 6}]

        clusters = gameweek_clusters(FakeStore(), count=3)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            [f["espn_id"] for f in clusters[0]["fixtures"]],
            ["1", "2"])

    def test_offset_dates_cluster_by_utc_night(self):
        # Wed 00:30+02:00 is Tuesday 22:30 UTC: the local
        # date read it as the second night.
        class FakeStore:
            def upcoming_fixtures(self, league=None, limit=200):
                return [
                    {"espn_id": "1",
                     "date": "2026-11-25T00:30:00+02:00",
                     "home_id": "1", "away_id": "2"},
                    {"espn_id": "2", "date": "2026-12-08T20:00Z",
                     "home_id": "3", "away_id": "4"},
                ]

            def standings(self, league):
                return [{"played": 4}]

        clusters = gameweek_clusters(FakeStore(), count=3)
        self.assertEqual(clusters[0]["date"], "2026-11-24")
        self.assertIn("Tue 24 Nov", clusters[0]["label"])

    def test_knockout_played_counts_past_the_league_phase(self):
        # MD9+ are real UCL Fantasy matchdays; played=10
        # read as no games played and labelled Matchday 1.
        class FakeStore:
            def upcoming_fixtures(self, league=None, limit=200):
                return [{"espn_id": "1",
                         "date": "2027-02-16T20:00Z",
                         "home_id": "1", "away_id": "2"}]

            def standings(self, league):
                return [{"played": 10}]

        clusters = gameweek_clusters(FakeStore(), count=1)
        self.assertEqual(clusters[0]["matchday"], 11)

class TestExactPickRound23(unittest.TestCase):
    def _entry(self, pid, points, club, team_id=None):
        return {"player": {"espn_id": pid, "team_id": team_id},
                "team_name": club, "expected_points": points}

    def test_club_name_variants_do_not_dodge_the_cap(self):
        # No club ids in the pool: " Arsenal", "arsenal" and
        # "ARSENAL " are one club, so the fourth of them cannot
        # join the other three.
        by_position = {
            "G": [self._entry(1, 9, " Arsenal"),
                  self._entry(2, 1, "Chelsea")],
            "D": [self._entry(3, 9, "arsenal"),
                  self._entry(4, 9, "ARSENAL "),
                  self._entry(5, 9, "Arsenal"),
                  self._entry(6, 1, "Chelsea")],
            "M": [], "F": []}
        picked = _exact_pick(by_position,
                             {"G": 1, "D": 3, "M": 0, "F": 0})
        names = [c["entry"]["team_name"].strip().casefold()
                 for c in picked]
        self.assertLessEqual(names.count("arsenal"), 3)

    def test_duplicated_player_keeps_his_best_row(self):
        # Listed as a 1-point goalkeeper and a 9-point defender,
        # he is the defender; first-row-wins left no defender.
        by_position = {
            "G": [self._entry(1, 1, "A", team_id=1),
                  self._entry(2, 2, "B", team_id=2)],
            "D": [self._entry(1, 9, "A", team_id=1)],
            "M": [], "F": []}
        picked = _exact_pick(by_position,
                             {"G": 1, "D": 1, "M": 0, "F": 0})
        self.assertEqual(
            sorted((c["position"], c["expected_points"])
                   for c in picked),
            [("D", 9), ("G", 2)])

    def test_player_id_zero_is_an_id(self):
        by_position = {
            "G": [self._entry(0, 5, "A", team_id=1),
                  self._entry(0, 4, "B", team_id=2),
                  self._entry(3, 1, "C", team_id=3)],
            "D": [], "M": [], "F": []}
        picked = _exact_pick(by_position,
                             {"G": 2, "D": 0, "M": 0, "F": 0})
        self.assertEqual(
            sorted(c["entry"]["player"]["espn_id"] for c in picked),
            [0, 3])

    def test_idless_captain_does_not_bar_other_idless_players(self):
        # The star has no id and is squeezed out of the
        # sum-optimal XI by his club's cap. Forcing him in
        # excluded "None", which barred the other id-less
        # midfielders from the rest of the pick, so the
        # captain XI was never found at all.
        def entry(name, points, club, pid=None):
            return {"player": {"espn_id": pid, "name": name,
                               "team_id": club},
                    "team_name": club, "expected_points": points}

        by_position = {
            "G": [entry("g", 1, "c1", 1)],
            "D": [entry("d0", 9, "starclub", 10),
                  entry("d1", 9, "starclub", 11),
                  entry("d2", 9, "starclub", 12),
                  entry("d3", 5, "c5", 13),
                  entry("d4", 0, "c6", 14)],
            "M": [entry("star", 10, "starclub"),
                  entry("m2", 5, "c9"), entry("m3", 5, "c10"),
                  entry("m4", 1, "c11", 20)],
            "F": [entry("f0", 5, "cf0", 30),
                  entry("f1", 5, "cf1", 31),
                  entry("f2", 5, "cf2", 32)],
        }
        picked = _best_pick_with_captain(
            by_position, {"G": 1, "D": 4, "M": 3, "F": 3})
        names = [c["entry"]["player"]["name"] for c in picked]
        self.assertIn("star", names)
        self.assertIn("m2", names)
        self.assertIn("m3", names)

    def test_captain_pick_matches_brute_force_on_seeded_pools(self):
        # The forced-captain shortcut claims exactness; check it
        # against every legal XI on seeded small pools.
        import itertools
        import random
        from collections import Counter

        rng = random.Random(23)
        counts = {"G": 1, "D": 2, "M": 2, "F": 1}
        for _trial in range(200):
            by_position = {pos: [] for pos in "GDMF"}
            pid = 0
            for pos in "GDMF":
                for _i in range(rng.randint(3, 6)):
                    pid += 1
                    club = rng.randint(1, 5)
                    by_position[pos].append(self._entry(
                        pid, round(rng.uniform(0, 10), 3),
                        str(club), team_id=club))
            picked = _best_pick_with_captain(by_position, counts)
            scored = (sum(c["expected_points"] for c in picked)
                      + max(c["expected_points"] for c in picked))
            best = None
            for combo in itertools.product(*[
                    itertools.combinations(by_position[pos],
                                           counts[pos])
                    for pos in "GDMF"]):
                flat = [e for group in combo for e in group]
                if max(Counter(
                        e["player"]["team_id"]
                        for e in flat).values()) > 3:
                    continue
                total = (sum(e["expected_points"] for e in flat)
                         + max(e["expected_points"] for e in flat))
                best = total if best is None else max(best, total)
            self.assertAlmostEqual(scored, best, places=6)



class TestExactPickRound26(unittest.TestCase):
    def _entry(self, pid, points, club):
        return {"player": {"espn_id": pid, "team_id": club},
                "team_name": str(club), "expected_points": points}

    def test_duplicate_rows_at_two_positions_both_usable(self):
        # His best row is in goal (9) beside an 8.9 defender
        # row, and a 10-point keeper is also available.
        # Keeping only the best row per player threw the
        # defender slot away: the pick totalled 10 + 1, not
        # 10 + 8.9.
        by_position = {
            "G": [self._entry(1, 10, 1), self._entry(2, 9, 2)],
            "D": [self._entry(2, 8.9, 2), self._entry(3, 1, 3)],
            "M": [], "F": []}
        picked = _exact_pick(by_position,
                             {"G": 1, "D": 1, "M": 0, "F": 0})
        self.assertEqual(
            sorted((c["position"],
                    c["entry"]["player"]["espn_id"],
                    c["expected_points"]) for c in picked),
            [("D", 2, 8.9), ("G", 1, 10)])

    def test_a_row_cannot_fill_another_position(self):
        # Only a goalkeeper slot is wanted: his 9-point
        # defender row must not fill it.
        by_position = {
            "G": [self._entry(1, 8, 1), self._entry(2, 1, 2)],
            "D": [self._entry(2, 9, 2)],
            "M": [], "F": []}
        picked = _exact_pick(by_position,
                             {"G": 1, "D": 0, "M": 0, "F": 0})
        self.assertEqual(picked[0]["entry"]["player"]["espn_id"], 1)

    def test_fifth_decimal_decides_the_exact_pick(self):
        picked = _exact_pick(
            {"G": [self._entry(1, 5.00001, 1),
                   self._entry(2, 5.00004, 2)],
             "D": [], "M": [], "F": []},
            {"G": 1, "D": 0, "M": 0, "F": 0})
        self.assertEqual(picked[0]["entry"]["player"]["espn_id"], 2)

class TestRound30IdentitySpellings(unittest.TestCase):
    def test_accent_spellings_share_identity_and_club(self):
        from ucl.xi import _club_key, _player_identity

        a = {"player": {"name": "Pedrínho"},
             "team_name": "Atlético Madrid"}
        b = {"player": {"name": " pedrinho "},
             "team_name": "Atletico  Madrid"}
        self.assertEqual(_player_identity(a), _player_identity(b))
        self.assertEqual(_club_key(a), _club_key(b))

class TestRound30CaptainsAndAlternates(unittest.TestCase):
    def test_monday_fixture_is_not_a_matchday_night(self):
        chosen = [{
            "entry": {"fixture": {"date": "2027-01-04"},
                      "player": {"name": "A"}},
            "expected_points": 5.0,
        }]
        self.assertEqual(
            _captains_by_day({}, chosen),
            {"tue": None, "wed": None})

    def test_id_less_alternate_offered_once(self):
        import ucl.xi as xi_module

        def entry(name, points):
            return {
                "player": {"name": name, "position": "D"},
                "team_name": "T", "expected_points": points,
                "stats": {}, "fixture": None,
            }

        original = xi_module.gameweek_clusters
        xi_module.gameweek_clusters = lambda store, count=3: [
            {"label": "MD1", "date": "2027-01-05", "fixtures": []}]
        try:
            out = alternates(
                None, ranked=[entry("Dup", 9.0), entry("Dup", 8.0),
                              entry("Other", 7.0)])
        finally:
            xi_module.gameweek_clusters = original
        self.assertEqual(
            [(row["player"], row["player_id"]) for row in out["D"]],
            [("Dup", None), ("Other", None)])

class TestIdSpellings(unittest.TestCase):
    def _entry(self, name, pts, team_id, espn_id):
        return {"player": {"name": name, "team_id": team_id,
                           "espn_id": espn_id},
                "team_name": "Arsenal", "expected_points": pts}

    def test_club_cap_counts_id_spellings_as_one_club(self):
        # team_id 1, 1.0, "1" and "01" split the cap, so
        # four from one club filled the pick.
        by_pos = {"G": [], "M": [], "F": [], "D": [
            self._entry(f"D{i}", 10 - i, tid, 100 + i)
            for i, tid in enumerate((1, 1.0, "1", "01"))] + [
            self._entry("Other", 1, 2, 200)]}
        pick = _exact_pick(by_pos, {"G": 0, "D": 4, "M": 0, "F": 0})
        names = [c["entry"]["player"]["name"] for c in pick]
        self.assertIn("Other", names)
        self.assertEqual(len(names), 4)

    def test_player_id_spellings_fill_one_slot(self):
        by_pos = {"G": [], "M": [], "F": [], "D": [
            self._entry("Star", 9, 1, 7),
            self._entry("Star", 8, 2, "07"),
            self._entry("Other", 1, 3, 8)]}
        pick = _exact_pick(by_pos, {"G": 0, "D": 2, "M": 0, "F": 0})
        names = [c["entry"]["player"]["name"] for c in pick]
        self.assertEqual(sorted(names), ["Other", "Star"])


class TestPickRobustness(unittest.TestCase):
    def _entry(self, name, pts, team_id, pos, espn_id=None):
        return {"player": {"name": name, "team_id": team_id,
                           "espn_id": espn_id, "position": pos},
                "team_name": f"T{team_id}",
                "expected_points": pts}

    def test_id_less_forced_captain_fills_one_slot(self):
        by_pos = {"G": [], "F": [],
                  "D": [self._entry("Star", 9, 1, "D"),
                        self._entry("OtherD", 8.9, 2, "D")],
                  "M": [self._entry("Star", 5, 1, "M"),
                        self._entry("OtherM", 0, 3, "M")]}
        pick = _best_pick_with_captain(
            by_pos, {"G": 0, "D": 1, "M": 1, "F": 0})
        names = [c["entry"]["player"]["name"] for c in pick]
        self.assertEqual(names.count("Star"), 1)

    def test_huge_projection_is_left_out_not_a_crash(self):
        by_pos = {"G": [self._entry("Huge", 1e308, 1, "G", 1),
                        self._entry("Real", 5, 2, "G", 2)],
                  "D": [], "M": [], "F": []}
        pick = _exact_pick(by_pos, {"G": 1, "D": 0, "M": 0, "F": 0})
        self.assertEqual(
            [c["entry"]["player"]["name"] for c in pick], ["Real"])

    def test_alternate_valid_copy_survives_a_bad_first_copy(self):
        class Stub:
            def upcoming_fixtures(self, league=None, limit=200):
                return [{"espn_id": 1, "date": "2027-01-05",
                         "home_id": 1, "away_id": 2}]

            def standings(self, league):
                return [{"played": 1}]

            def player_stats(self, espn_id):
                return {}

        ranked = [
            self._entry("Star", 9, 1, "XX", 7),
            self._entry("Star", 8, 1, "D", 7),
            self._entry("Other", 7, 2, "D", 8)]
        out = alternates(Stub(), ranked=ranked)
        self.assertEqual([r["player"] for r in out["D"]],
                         ["Star", "Other"])


class TestFourFiveOne(unittest.TestCase):
    def test_451_is_a_legal_formation(self):
        self.assertIn("4-5-1", FORMATIONS)
        spec = FORMATIONS["4-5-1"]
        self.assertEqual(
            (spec["G"], spec["D"], spec["M"], spec["F"]),
            (1, 4, 5, 1))
        self.assertEqual(len(spec["slots"]), 11)


class TestFormationSpellings(unittest.TestCase):
    def test_copied_and_compact_formations_read(self):
        # En dashes, compact digits and slash/space forms
        # were unknown formations beside "4-3-3".
        for spelling, canonical in (
                ("4\u20133\u20133", "4-3-3"), ("433", "4-3-3"),
                ("4 3 3", "4-3-3"), ("4/3/3", "4-3-3"),
                (" 4-3-3 ", "4-3-3"), ("4231", "4-2-3-1"),
                ("451", "4-5-1"), ("4:3:3", "4-3-3"),
                ("4,3,3", "4-3-3"), ("4_3_3", "4-3-3"),
                ("(4-3-3)", "4-3-3"), ("[4-4-2]", "4-4-2"),
                ("formation 4-3-3", "4-3-3"),
                ("4-3-3 formation", "4-3-3"),
                ("4-3-3 (diamond)", "4-3-3"),
                ("4-3-3 diamond", "4-3-3"),
                ("diamond 4-4-2", "4-4-2"),
                ("4-3-3 flat", "4-3-3"),
                ("3-5-2 (wingbacks)", "3-5-2"),
                ("Formation: 4-4-2", "4-4-2")):
            self.assertEqual(
                canonical_formation(spelling), canonical, spelling)
        self.assertIsNone(canonical_formation("4421"))
        self.assertIsNone(canonical_formation("4-3-4"))
        self.assertEqual(
            formation_counts("451"),
            {"G": 1, "D": 4, "M": 5, "F": 1})

    def test_unknown_formation_and_huge_counts_do_not_crash(self):
        # formation_counts raised KeyError(None) beside
        # formation_slots' ValueError, and a huge gameweek
        # or per-position count crashed float() conversion.
        from ucl.xi import _whole_gameweek

        with self.assertRaises(ValueError):
            formation_counts("9-9-9")
        self.assertIsNone(_whole_gameweek(10 ** 400))
        self.assertIsNone(_whole_gameweek(-(10 ** 400)))
        self.assertEqual(_whole_gameweek(2.0), 2)
        # isfinite(10**400) raised OverflowError in the
        # projection read and the payload number read.
        from ucl.payload_checks import number
        from ucl.xi import _points

        self.assertIsNone(_points({"expected_points": 10 ** 400}))
        self.assertIsNone(number(10 ** 400))
        self.assertEqual(number(5), 5.0)


class TestFixtureShape(unittest.TestCase):
    def test_text_fixture_is_no_fixture(self):
        # A fixture spelled as text in a handed-in ranked
        # list crashed the pick reason and the per-day
        # captain split on fixture.get.
        entry = {
            "player": {"espn_id": 1, "name": "A", "team_id": 1},
            "stats": {}, "fixture": "Tue vs B",
        }
        self.assertEqual(_pick_reason(None, entry),
                         "steady starter")
        self.assertEqual(
            _captains_by_day(
                {}, [{"entry": entry, "expected_points": 5}]),
            {"tue": None, "wed": None})


if __name__ == "__main__":
    unittest.main()
