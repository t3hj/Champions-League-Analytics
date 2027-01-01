"""Tests for the UCL Fantasy team rules (src/ucl/fantasy.py).

Rules verified against UEFA's official Fantasy pages and Fantasy
Football Scout's 2025/26 guide: 15-player squad (2G/5D/5M/3F),
max 3 per club, 2 free transfers per matchday with at most 1
rolled over, extra transfers −4 points, captain doubled with a
Tuesday/Wednesday switch, Wildcard and Limitless once each.
Budget is not enforced — there are no real Fantasy prices."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.fantasy import (
    apply_transfer,
    free_transfers,
    projected_total,
    suggest_transfers,
    transfer_cost,
    validate_squad,
    validate_xi,
)


def _player(name, position, team):
    return {"name": name, "position": position, "team": team}


def _valid_squad():
    # 2G, 5D, 5M, 3F across 6 clubs, max 3 per club.
    return [
        _player("GK One", "G", "Arsenal"),
        _player("GK Two", "G", "Real Madrid"),
        _player("DF One", "D", "Arsenal"),
        _player("DF Two", "D", "Arsenal"),
        _player("DF Three", "D", "Real Madrid"),
        _player("DF Four", "D", "Barcelona"),
        _player("DF Five", "D", "Liverpool"),
        _player("MF One", "M", "Real Madrid"),
        _player("MF Two", "M", "Barcelona"),
        _player("MF Three", "M", "Barcelona"),
        _player("MF Four", "M", "Liverpool"),
        _player("MF Five", "M", "Liverpool"),
        _player("FW One", "F", "Paris Saint-Germain"),
        _player("FW Two", "F", "Paris Saint-Germain"),
        _player("FW Three", "F", "Bayern Munich"),
    ]


class TestValidateSquad(unittest.TestCase):
    def test_valid_squad(self):
        self.assertEqual(validate_squad(_valid_squad()), [])

    def test_wrong_position_counts(self):
        squad = _valid_squad()
        squad[0] = _player("Extra Forward", "F", "Arsenal")
        errors = validate_squad(squad)
        self.assertTrue(any("goalkeeper" in e for e in errors))
        self.assertTrue(any("forward" in e for e in errors))

    def test_four_from_one_club(self):
        squad = _valid_squad()
        squad[14] = _player("FW Four", "F", "Arsenal")
        errors = validate_squad(squad)
        self.assertTrue(any("Arsenal" in e and "4 players" in e for e in errors))

    def test_club_name_variants_are_one_club(self):
        squad = _valid_squad()
        squad[2]["team"] = " Arsenal"
        squad[3]["team"] = "arsenal"
        squad[14] = _player("FW Four", "F", "Arsenal ")
        errors = validate_squad(squad)
        self.assertTrue(any("4 players" in e for e in errors), errors)

    def test_duplicate_player(self):
        squad = _valid_squad()
        squad[1] = _player("GK One", "G", "Real Madrid")
        self.assertTrue(any("twice" in e for e in validate_squad(squad)))

    def test_short_squad(self):
        errors = validate_squad(_valid_squad()[:14])
        self.assertTrue(any("14 players" in e for e in errors))


class TestValidateXi(unittest.TestCase):
    def test_valid_xi_433(self):
        squad = _valid_squad()
        xi = [p["name"] for p in squad[:1] + squad[2:6] + squad[7:10] + squad[12:15]]
        self.assertEqual(len(xi), 11)
        self.assertEqual(validate_xi(xi, squad, "4-3-3"), [])

    def test_wrong_formation_counts(self):
        squad = _valid_squad()
        xi = [p["name"] for p in squad[:1] + squad[2:6] + squad[7:10] + squad[12:15]]
        errors = validate_xi(xi, squad, "3-5-2")
        self.assertTrue(any("defender" in e for e in errors))

    def test_player_not_in_squad(self):
        squad = _valid_squad()
        xi = [p["name"] for p in squad[:11]]
        xi[0] = "Not In Squad"
        errors = validate_xi(xi, squad, "4-3-3")
        self.assertTrue(any("not in the squad" in e for e in errors))

    def test_unknown_formation(self):
        self.assertEqual(
            validate_xi(["A"] * 11, _valid_squad(), "2-2-6"),
            ["Unknown formation '2-2-6'."],
        )


class TestTransfers(unittest.TestCase):
    def test_first_matchday_two_free(self):
        self.assertEqual(free_transfers(None), 2)

    def test_unused_free_transfer_rolls_over(self):
        prev = {"transfers_used": 1, "free_available": 2, "chip": None}
        self.assertEqual(free_transfers(prev), 3)

    def test_no_rollover_when_all_free_used(self):
        prev = {"transfers_used": 2, "free_available": 2, "chip": None}
        self.assertEqual(free_transfers(prev), 2)

    def test_no_rollover_after_chip_matchday(self):
        prev = {"transfers_used": 8, "free_available": 2, "chip": "wildcard"}
        self.assertEqual(free_transfers(prev), 2)

    def test_rollover_caps_at_one(self):
        # Even with 3 free available and none used, only one rolls.
        prev = {"transfers_used": 0, "free_available": 3, "chip": None}
        self.assertEqual(free_transfers(prev), 3)

    def test_cost_within_free_allowance(self):
        self.assertEqual(transfer_cost(2, 2), 0)
        self.assertEqual(transfer_cost(1, 3), 0)

    def test_extra_transfers_cost_four_each(self):
        self.assertEqual(transfer_cost(3, 2), 4)
        self.assertEqual(transfer_cost(5, 2), 12)

    def test_chip_makes_all_transfers_free(self):
        self.assertEqual(transfer_cost(9, 2, chip="wildcard"), 0)
        self.assertEqual(transfer_cost(9, 2, chip="limitless"), 0)


class TestCaptainAndTotals(unittest.TestCase):
    def test_captain_doubles(self):
        self.assertEqual(projected_total(85.85, 8.73), 94.58)

    def test_exotic_number_spellings_are_not_points(self):
        # float() read "1_0" as a 10-point projection (and an
        # Arabic-digit string as 9); the dashboard reads both
        # as no number. A plain decimal string still parses.
        self.assertEqual(projected_total("1_0", 5), 0.0)
        self.assertEqual(projected_total("80.5", 5), 85.5)
        # An Arabic-digit transfer count spent ten transfers
        # for a 32-point hit; a plain count still costs.
        self.assertEqual(transfer_cost("١٠", 2), 0)
        self.assertEqual(transfer_cost("10", 2), 32)
        squad = [{"name": "A", "position": "F", "team": "X"}]
        for spelling in ("1_0", "0x9", "٩", "9e0"):
            pool = [
                {"player": "A", "position": "F", "team": "X",
                 "expected_points": 2.0},
                {"player": "Star", "position": "F", "team": "Y",
                 "expected_points": spelling},
            ]
            self.assertEqual(
                suggest_transfers(squad, pool, ["A"]), [],
                spelling)

    def test_apply_transfer_like_for_like(self):
        squad = _valid_squad()
        new = apply_transfer(
            squad, "FW Three", _player("FW New", "F", "Inter")
        )
        self.assertEqual(len(new), 15)
        self.assertIn("FW New", [p["name"] for p in new])
        self.assertNotIn("FW Three", [p["name"] for p in new])
        # Original list untouched.
        self.assertIn("FW Three", [p["name"] for p in squad])

    def test_apply_transfer_wrong_position(self):
        squad = _valid_squad()
        with self.assertRaises(ValueError):
            apply_transfer(squad, "FW Three", _player("DF New", "D", "Inter"))

    def test_apply_transfer_already_in_squad(self):
        squad = _valid_squad()
        with self.assertRaises(ValueError):
            apply_transfer(squad, "FW Three", _player("FW One", "F", "Inter"))

    def test_apply_transfer_unknown_out(self):
        with self.assertRaises(ValueError):
            apply_transfer(
                _valid_squad(), "Nobody", _player("FW New", "F", "Inter")
            )


class TestSuggestions(unittest.TestCase):
    def _pool(self):
        return [
            {"player": "GK One", "position": "G", "team": "Arsenal",
             "expected_points": 5.0},
            {"player": "GK Star", "position": "G", "team": "Inter",
             "expected_points": 7.5},
            {"player": "FW One", "position": "F", "team": "Paris Saint-Germain",
             "expected_points": 8.0},
            {"player": "FW Star", "position": "F", "team": "Inter",
             "expected_points": 9.0, "injury_status": "DOUBT"},
            {"player": "FW Worse", "position": "F", "team": "Inter",
             "expected_points": 6.0},
        ]

    def test_suggests_better_player_not_in_squad(self):
        squad = _valid_squad()
        xi = ["GK One", "FW One"]
        out = suggest_transfers(squad, self._pool(), xi)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["out"], "GK One")
        self.assertEqual(out[0]["in"], "GK Star")
        self.assertEqual(out[0]["gain"], 2.5)
        self.assertFalse(out[0]["in_doubt"])

    def test_doubt_flag_carried(self):
        squad = _valid_squad()
        out = suggest_transfers(squad, self._pool(), ["FW One"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["in"], "FW Star")
        self.assertTrue(out[0]["in_doubt"])

    def test_ruled_out_spellings_never_suggested(self):
        # "injured"/"banned"/"unavailable" and friends were
        # suggested as the upgrade beside OUT/SUSPENDED;
        # recovered spellings stay suggestible and a
        # questionable signing is flagged as a doubt.
        squad = [{"name": "FW One", "position": "F",
                  "team": "Arsenal"}]
        base = [{"player": "FW One", "position": "F",
                 "team": "Arsenal", "expected_points": 2.0}]
        for status in ("injured", "Out injured",
                       "Suspended (1 match)", "banned",
                       "unavailable", "not in squad",
                       "ruled out", "OUT - hamstring",
                       "suspension", "red card",
                       "ineligible", "on loan",
                       "still injured", "not recovered",
                       "setback", "hamstring tear",
                       "torn hamstring", "limped off",
                       "weeks away", "personal reasons",
                       "afcon", "retired", "sent off",
                       "one match ban", "illness", "surgery",
                       "season over", "failed fitness test",
                       # A confirmed absence, a departure and
                       # a return still unknown were suggested
                       # as the upgrade, unflagged.
                       "will not feature", "absence confirmed",
                       "personal leave of absence",
                       "departed for Chelsea",
                       "joined Chelsea on loan",
                       "return date unknown", "back next week",
                       # No-part/sidelines/absence spellings,
                       # a failed medical, a cancelled
                       # contract and any suspension were
                       # suggested beside "will not feature".
                       "won't play", "will not be available",
                       "on the sidelines",
                       "no timeline for return",
                       "return date tbc", "long-term absence",
                       "absence", "will sit out",
                       "not in travelling squad",
                       "deregistered", "contract cancelled",
                       "will play no part",
                       "medically ruled out",
                       "not cleared to play", "failed medical",
                       "two match suspension",
                       "yellow card suspension",
                       "suspension starts now"):
            pool = base + [{"player": "Star", "position": "F",
                            "team": "Chelsea",
                            "expected_points": 9.0,
                            "injury_status": status}]
            self.assertEqual(
                suggest_transfers(squad, pool, ["FW One"]),
                [], status)
        for disc in ({"suspended": "true"}, {"banned": True},
                     {"suspended": "1"},
                     {"suspended_matches": 2},
                     {"red_card": True},
                     {"unavailable": True}):
            pool = base + [{"player": "Star", "position": "F",
                            "team": "Chelsea",
                            "expected_points": 9.0,
                            "discipline": disc}]
            self.assertEqual(
                suggest_transfers(squad, pool, ["FW One"]),
                [], disc)
        for status, doubt in (("recovered from injury", False),
                              ("not injured", False),
                              ("not ruled out", False),
                              ("no longer banned", False),
                              # A ban risk is not a ban: the BAN
                              # suffix vetoed a fit player.
                              ("one yellow from ban", False),
                              ("close to a ban", False),
                              # Just back / cleared / return
                              # from suspension were vetoed by
                              # the INJURY/SUSPENSION suffix;
                              # fit despite a knock was a
                              # doubt beside available.
                              ("cleared of injury", False),
                              ("return from suspension", False),
                              ("fit despite knock", False),
                              ("available despite knock", False),
                              ("just back from injury", True),
                              ("game-time decision", True),
                              ("will be assessed", True),
                              ("late decision", True),
                              ("first game back", True),
                              ("questionable", True),
                              ("limited minutes", True),
                              ("rotation risk", True),
                              ("not expected to feature", True),
                              ("fitness test", True),
                              ("hamstring strain", True),
                              ("injury scare", True),
                              ("out of favour", True),
                              ("limited training", True)):
            pool = base + [{"player": "Star", "position": "F",
                            "team": "Chelsea",
                            "expected_points": 9.0,
                            "injury_status": status}]
            out = suggest_transfers(squad, pool, ["FW One"])
            self.assertEqual(len(out), 1, status)
            self.assertEqual(out[0]["in_doubt"], doubt, status)

    def test_no_suggestion_when_nothing_better(self):
        squad = _valid_squad()
        pool = [
            {"player": "FW One", "position": "F",
             "team": "Paris Saint-Germain", "expected_points": 8.0},
            {"player": "FW Worse", "position": "F", "team": "Inter",
             "expected_points": 6.0},
        ]
        self.assertEqual(suggest_transfers(squad, pool, ["FW One"]), [])

    def test_suggestion_never_breaks_club_cap(self):
        # Three Arsenal players already in the squad; the best
        # forward in the pool is a fourth Arsenal player, so the
        # suggestion must fall through to the next-best club.
        squad = _valid_squad()
        pool = [
            {"player": "FW One", "position": "F",
             "team": "Paris Saint-Germain", "expected_points": 8.0},
            {"player": "FW Gunner", "position": "F", "team": "Arsenal",
             "expected_points": 9.5},
            {"player": "FW Other", "position": "F", "team": "Inter",
             "expected_points": 8.5},
        ]
        out = suggest_transfers(squad, pool, ["FW One"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["in"], "FW Other")

    def test_gain_measured_against_bench_cover(self):
        # Bench forward FW Three projects 8.6, starter FW One
        # 8.0, target 9.0: starting the bench man is free, so
        # the transfer gains 0.4 over him, not 1.0 over the
        # starter — plus 0.4 of captain copy, the handed-in
        # XI's only starter holding the armband either way.
        squad = _valid_squad()
        pool = self._pool() + [
            {"player": "FW Three", "position": "F",
             "team": "Bayern Munich", "expected_points": 8.6},
        ]
        out = suggest_transfers(squad, pool, ["FW One"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["gain"], 0.8)
        self.assertEqual(out[0]["bench_alternative"], "FW Three")
        self.assertEqual(out[0]["baseline_points"], 8.6)

    def test_cross_position_bench_cover_is_the_baseline(self):
        # 4-3-3 with a 2-point forward and a 7-point bench
        # midfielder: starting the midfielder (4-4-2) is free
        # and takes the armband. Same-position-only cover
        # claimed +5.0 for a 6-point signing; the bench-cover
        # formula claimed nothing, which is also wrong —
        # starting both the signing and the bench man,
        # dropping a 5-point midfielder, gains exactly 1.
        # The exact re-optimised gain is the one shown.
        squad, pool, xi = [], [], []

        def add(name, pos, team, pts, starter):
            squad.append(_player(name, pos, team))
            pool.append({"player": name, "position": pos,
                         "team": team, "expected_points": pts})
            if starter:
                xi.append(name)

        add("GK One", "G", "A", 5.0, True)
        add("GK Two", "G", "B", 4.0, False)
        for i in range(4):
            add(f"DF {i}", "D", chr(67 + i), 5.0, True)
        add("DF Bench", "D", "G", 4.0, False)
        for i in range(3):
            add(f"MF {i}", "M", chr(72 + i), 5.0, True)
        add("MF Bench", "M", "K", 7.0, False)
        add("MF Spare", "M", "L", 3.0, False)
        add("FW One", "F", "M", 5.0, True)
        add("FW Two", "F", "N", 5.0, True)
        add("FW Weak", "F", "O", 2.0, True)
        pool.append({"player": "FW Signing", "position": "F",
                     "team": "P", "expected_points": 6.0})
        out = suggest_transfers(squad, pool, xi)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["out"], "FW Weak")
        self.assertEqual(out[0]["gain"], 1.0)
        # An 8-point signing: the re-optimised XI gains 4
        # (he starts, takes the armband off the bench man,
        # and the formation reshapes around both), not the
        # 2.0 the
        # bench-cover formula priced. Baseline is still the
        # bench man's 7.0, shown for context.
        pool[-1]["expected_points"] = 8.0
        out = suggest_transfers(squad, pool, xi)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["out"], "FW Weak")
        self.assertEqual(out[0]["gain"], 4.0)
        self.assertEqual(out[0]["bench_alternative"], "MF Bench")
        self.assertEqual(out[0]["baseline_points"], 7.0)

    def test_bench_cover_uses_the_squad_position(self):
        # A bench defender whose pool row says forward was
        # priced as forward cover: his 7.0 baseline hid the
        # 6-point signing for a 2-point forward entirely.
        # The squad slot is the position he can actually
        # cover, as the dashboard mirror already read it.
        squad = [_player("Weak Fwd", "F", "AAA"),
                 _player("Bench Def", "D", "BBB")]
        pool = [
            {"player": "Weak Fwd", "position": "F",
             "team": "AAA", "expected_points": 2.0},
            {"player": "Bench Def", "position": "F",
             "team": "BBB", "expected_points": 7.0},
            {"player": "Star Fwd", "position": "F",
             "team": "CCC", "expected_points": 6.0},
        ]
        out = suggest_transfers(squad, pool, ["Weak Fwd"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["in"], "Star Fwd")
        self.assertIsNone(out[0]["bench_alternative"])
        self.assertEqual(out[0]["baseline_points"], 2.0)

    def test_duplicate_pool_rows_do_not_crowd_out_signings(self):
        # Twenty duplicated rows of the star filled the
        # exact mode's twenty candidate slots: when the
        # weaker starter took him, the other starter's
        # distinct next-best signing had been sliced out
        # behind the copies and was never considered.
        squad, pool, xi = [], [], []
        number = 0
        for pos, count in (("G", 2), ("D", 5), ("M", 5),
                           ("F", 3)):
            for _ in range(count):
                number += 1
                squad.append({
                    "name": f"P{number}", "position": pos,
                    "team": f"T{number}",
                    "player_id": number})
                pool.append({
                    "player": f"P{number}", "position": pos,
                    "team": f"T{number}",
                    "player_id": number,
                    "expected_points": 5.0})
        pool[12]["expected_points"] = 2.0
        pool[13]["expected_points"] = 1.0
        xi = [squad[i]["name"] for i in
              (0, 2, 3, 4, 5, 7, 8, 9, 12, 13, 14)]
        for _ in range(20):
            pool.append({"player": "Star", "position": "F",
                         "team": "ZZZ", "player_id": 99,
                         "expected_points": 9.0})
        pool.append({"player": "Distinct", "position": "F",
                     "team": "YYY", "player_id": 100,
                     "expected_points": 8.0})
        out = suggest_transfers(squad, pool, xi)
        self.assertEqual(
            [(s["out"], s["in"]) for s in out],
            [("P14", "Star"), ("P13", "Distinct")])

    def test_out_player_never_suggested(self):
        squad = _valid_squad()
        pool = self._pool() + [
            {"player": "FW Out", "position": "F", "team": "Inter",
             "expected_points": 12.0, "injury_status": "OUT"},
        ]
        out = suggest_transfers(squad, pool, ["FW One"])
        self.assertEqual(out[0]["in"], "FW Star")

    def test_player_missing_from_pool_skipped(self):
        squad = _valid_squad()
        self.assertEqual(suggest_transfers(squad, self._pool(), ["Ghost"]), [])

    def test_starter_missing_from_pool_still_gets_a_suggestion(self):
        # The export pool excludes OUT players, so the injured
        # starter is the one with no pool entry — and he was the
        # one starter who never got a transfer suggestion.
        squad = _valid_squad()
        pool = [
            {"player": "FW Star", "position": "F", "team": "Inter",
             "expected_points": 9.0},
        ]
        out = suggest_transfers(squad, pool, ["FW One"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["in"], "FW Star")
        self.assertEqual(out[0]["out_points"], 0.0)
        self.assertEqual(out[0]["gain"], 18.0)  # + captain copy

    def test_ruled_out_bench_cover_is_not_the_baseline(self):
        # Bench FW Three projects 8.6 but is OUT: starting him is
        # not free cover, so the gain is measured against the
        # starter's 8.0, not the ruled-out man's 8.6.
        squad = _valid_squad()
        pool = self._pool() + [
            {"player": "FW Three", "position": "F",
             "team": "Bayern Munich", "expected_points": 8.6,
             "injury_status": "OUT"},
        ]
        out = suggest_transfers(squad, pool, ["FW One"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["gain"], 2.0)  # + captain copy
        self.assertIsNone(out[0]["bench_alternative"])


class TestIdentityCollisions(unittest.TestCase):
    def test_same_name_different_clubs_are_two_players(self):
        squad = [
            {"name": "Pedrinho", "position": "M", "team": "A",
             "player_id": "1"},
            {"name": "Pedrinho", "position": "M", "team": "B",
             "player_id": "2"},
        ]
        errors = validate_squad(squad)
        self.assertFalse(any("twice" in e for e in errors))
        replaced = apply_transfer(
            squad, "Pedrinho",
            {"name": "New", "position": "M", "team": "C"})
        self.assertEqual(
            [p["name"] for p in replaced], ["New", "Pedrinho"])


    def test_suggestions_tell_same_name_players_apart(self):
        # The starter Pedrinho (A, 3.0) was priced as his
        # namesake (C, 9.0) by the name-keyed pool, and the
        # namesake could never be suggested: no suggestion at
        # all came out of a 6-point upgrade.
        squad = [
            {"name": "Pedrinho", "position": "M", "team": "A",
             "player_id": "1"},
            {"name": "Bench Mid", "position": "M", "team": "B",
             "player_id": "2"},
        ]
        pool = [
            {"player": "Pedrinho", "player_id": "1", "position": "M",
             "team": "A", "expected_points": 3.0},
            {"player": "Pedrinho", "player_id": "9", "position": "M",
             "team": "C", "expected_points": 9.0},
            {"player": "Bench Mid", "player_id": "2", "position": "M",
             "team": "B", "expected_points": 2.0},
        ]
        out = suggest_transfers(squad, pool, ["Pedrinho"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["in_id"], "9")
        self.assertEqual(out[0]["in_team"], "C")
        self.assertEqual(out[0]["gain"], 12.0)  # + captain copy

    def test_both_starting_namesakes_get_suggestions(self):
        # Two Pedrinhos starting together collapsed into one
        # XI slot by name: the defender never got a suggestion
        # and his 10 points vanished from the captain
        # baseline, doubling the forward move's gain.
        squad = [
            {"name": "Pedrinho", "position": "F", "team": "A",
             "player_id": 1},
            {"name": "Pedrinho", "position": "D", "team": "B",
             "player_id": 2},
        ]
        pool = [
            {"player": "Pedrinho", "player_id": 1, "position": "F",
             "team": "A", "expected_points": 2.0},
            {"player": "Pedrinho", "player_id": 2, "position": "D",
             "team": "B", "expected_points": 10.0},
            {"player": "StarF", "player_id": 3, "position": "F",
             "team": "C", "expected_points": 9.0},
            {"player": "StarD", "player_id": 4, "position": "D",
             "team": "D", "expected_points": 12.0},
        ]
        out = suggest_transfers(
            squad, pool, ["Pedrinho", "Pedrinho"])
        self.assertEqual(
            [(s["out_id"], s["in"], s["gain"]) for s in out],
            [("1", "StarF", 7.0), ("2", "StarD", 4.0)])

    def test_unknown_club_is_not_one_big_club(self):
        squad = [
            {"name": "P%d" % i, "position": pos, "team": None}
            for i, pos in enumerate(
                ["G", "G"] + ["D"] * 5 + ["M"] * 5 + ["F"] * 3)
        ]
        self.assertEqual(validate_squad(squad), [])


    def test_question_mark_club_is_not_one_big_club(self):
        # The export writes "?" for an unknown club; four of
        # them merged into one club over the cap.
        squad = _valid_squad()
        for player in squad[:4]:
            player["team"] = "?"
        self.assertEqual(validate_squad(squad), [])

    def test_same_name_different_id_can_transfer_in(self):
        squad = [
            {"name": "Pedrinho", "position": "M", "team": "A",
             "player_id": 1},
            {"name": "Y", "position": "M", "team": "B",
             "player_id": 9},
        ]
        replaced = apply_transfer(
            squad, "Y",
            {"name": "Pedrinho", "position": "M", "team": "C",
             "player_id": 2})
        self.assertEqual(
            [p["player_id"] for p in replaced], [1, 2])

    def test_corrupt_position_and_counts_do_not_crash(self):
        squad = _valid_squad()
        squad[0]["position"] = 5
        self.assertTrue(validate_squad(squad))
        self.assertEqual(
            free_transfers({"transfers_used": float("inf")}), 2)
        self.assertEqual(transfer_cost(float("inf"), 2), 0)
        # "²" isdigit() but int() rejects it; a 5000-digit
        # count crashes int() on the conversion limit.
        self.assertEqual(transfer_cost("²", 2), 0)
        self.assertEqual(transfer_cost("9" * 5000, 2), 0)
        self.assertEqual(free_transfers(
            {"transfers_used": "²", "free_available": 2}), 2)
        self.assertEqual(suggest_transfers([], [], [], "²"), [])

    def test_suggestion_for_unknown_club_and_string_points(self):
        squad = [
            {"name": "S%d" % i, "position": "M", "team": "?",
             "player_id": i} for i in range(3)
        ] + [{"name": "Starter", "position": "M", "team": "A",
              "player_id": 9}]
        pool = [
            {"player": "Starter", "position": "M", "team": "A",
             "expected_points": 2.0, "player_id": 9},
            {"player": "Upgrade", "position": "M", "team": "?",
             "expected_points": "9.0", "player_id": 10},
        ]
        out = suggest_transfers(squad, pool, ["Starter"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["gain"], 14.0)  # + captain copy


    def test_gk_alias_and_zero_free_available(self):
        # "GK" was unknown here while other models priced it
        # as a goalkeeper; free_available=0 became 2 via `or`
        # and banked an unearned third free transfer.
        squad = [_player("A", "GK", "X")]
        self.assertFalse(any("unknown position" in e
                             for e in validate_squad(squad)))
        self.assertEqual(free_transfers(
            {"transfers_used": 0, "free_available": 0}), 2)
        self.assertEqual(transfer_cost(5, 0, chip="Wildcard"), 0)
        self.assertEqual(transfer_cost(2.9, 0), 0)

    def test_apply_transfer_enforces_club_cap(self):
        squad = [_player("P%d" % i, "M",
                         "Same" if i < 3 else "T%d" % i)
                 for i in range(15)]
        with self.assertRaises(ValueError):
            apply_transfer(squad, "P5", _player("New", "M", "Same"))

    def test_corrupt_rows_do_not_crash_validation(self):
        self.assertTrue(validate_squad(["junk"]))
        self.assertTrue(validate_xi([["A"]], [], "4-3-3"))
        self.assertTrue(validate_xi([], [], ["4-3-3"]))



class TestExactGainBruteForce(unittest.TestCase):
    def test_gain_matches_brute_force_on_seeded_squads(self):
        import itertools
        import random

        from ucl.xi import FORMATIONS

        rng = random.Random(26)
        for _trial in range(60):
            squad, pool, spec = [], [], []
            idx = 0
            for pos, count in (("G", 2), ("D", 5), ("M", 5),
                               ("F", 3)):
                for _i in range(count):
                    idx += 1
                    pts = round(rng.uniform(0, 9), 1)
                    name = "%s%d" % (pos, idx)
                    squad.append(_player(name, pos, "C%d" % idx))
                    pool.append({"player": name, "position": pos,
                                 "team": "C%d" % idx,
                                 "expected_points": pts})
                    spec.append((name, pos, pts))
            candidates = []
            for pos in "GDMF":
                for j in range(3):
                    pts = round(rng.uniform(0, 10), 1)
                    name = "New%s%d" % (pos, j)
                    candidates.append((name, pos, pts))
                    pool.append({"player": name, "position": pos,
                                 "team": "N%s%d" % (pos, j),
                                 "expected_points": pts})

            def best_total(entries):
                best = None
                for formation in FORMATIONS.values():
                    pools = [
                        itertools.combinations(
                            [e for e in entries if e[1] == pos],
                            formation[pos])
                        for pos in "GDMF"]
                    for combo in itertools.product(*pools):
                        flat = [e for group in combo for e in group]
                        total = (sum(e[2] for e in flat)
                                 + max(e[2] for e in flat))
                        best = total if best is None else max(
                            best, total)
                return best

            base = best_total(spec)
            # Handed-in XI: the first legal 4-3-3 by squad order.
            xi = ([s["name"] for s in squad
                   if s["position"] == "G"][:1]
                  + [s["name"] for s in squad
                     if s["position"] == "D"][:4]
                  + [s["name"] for s in squad
                     if s["position"] == "M"][:3]
                  + [s["name"] for s in squad
                     if s["position"] == "F"][:3])
            suggestions = suggest_transfers(
                squad, pool, xi, limit=50)
            by_name = {s["out"] + ">" + s["in"]: s["gain"]
                       for s in suggestions}
            for out_name in xi:
                out_pos = [e[1] for e in spec
                           if e[0] == out_name][0]
                for cand_name, cand_pos, cand_pts in candidates:
                    if cand_pos != out_pos:
                        continue
                    after = best_total([
                        (cand_name, cand_pos, cand_pts)
                        if e[0] == out_name else e for e in spec])
                    true_gain = round(after - base, 2)
                    shown = by_name.get(out_name + ">" + cand_name)
                    if shown is not None:
                        self.assertAlmostEqual(
                            shown, true_gain, places=6)
                    elif true_gain > 0:
                        # Only dedupe may hide it: a shown move
                        # with the same signing or the same
                        # outgoing player at least as good.
                        self.assertTrue(any(
                            s["gain"] >= true_gain - 1e-9
                            and (s["in"] == cand_name
                                 or s["out"] == out_name)
                            for s in suggestions),
                            (out_name, cand_name, true_gain,
                             suggestions))

class TestRound30ClubSpellings(unittest.TestCase):
    def test_accent_and_spacing_spellings_are_one_club(self):
        squad = _valid_squad()
        for player, team in zip(squad[:4], [
                "Atlético Madrid", "Atletico Madrid",
                "Atlético  Madrid", "ATLETICO MADRID"]):
            player["team"] = team
        errors = validate_squad(squad)
        self.assertTrue(
            any("maximum 3 per club" in e for e in errors), errors)

class TestRound30SuggestionSpellings(unittest.TestCase):
    def test_xi_spelling_finds_the_starter(self):
        squad = [{"name": "Pedrinho", "position": "F", "team": "A"}]
        pool = [
            {"player": "Star", "position": "F", "team": "B",
             "expected_points": 9.0},
            {"player": "Pedrinho", "position": "F", "team": "A",
             "expected_points": 2.0},
        ]
        out = suggest_transfers(
            squad, pool, [" pedrínho ", "Pedrinho"])
        self.assertEqual(
            [(s["out"], s["in"]) for s in out],
            [("Pedrinho", "Star")])

class TestRound30NamelessPlayers(unittest.TestCase):
    def test_nameless_rows_are_not_players(self):
        squad = _valid_squad()
        squad[0] = {"position": "G", "team": "Arsenal"}
        self.assertTrue(
            any("no name" in e for e in validate_squad(squad)))
        xi = [""] + [p["name"] for p in _valid_squad()[1:11]]
        self.assertTrue(any(
            "not in the squad" in e
            for e in validate_xi(xi, squad, "4-3-3")))
        with self.assertRaises(ValueError):
            apply_transfer(
                _valid_squad(), "GK One",
                {"position": "G", "team": "Chelsea"})

class TestIdentitySpellings(unittest.TestCase):
    def test_id_type_variants_are_one_player(self):
        # Id 0 beside 0.0 validated as two squad players.
        squad = [{"name": f"P{i}", "position": pos,
                  "team": f"T{i}", "id": i}
                 for i, pos in enumerate(
                     ["G", "G"] + ["D"] * 5 + ["M"] * 5 + ["F"] * 3)]
        squad[1] = dict(squad[0], name="Other", team="Tx", id=0.0)
        self.assertIn("The squad has a player twice.",
                      validate_squad(squad))

    def test_chip_spellings_are_the_chip(self):
        self.assertEqual(transfer_cost(5, 2, "wild-card"), 0)
        self.assertEqual(transfer_cost(5, 2, "Wild Card"), 0)
        for spelling in ("Wildcard chip", "chip: wildcard",
                         "wildcard.", "WC", "Limitless chip",
                         "limitless!"):
            self.assertEqual(
                transfer_cost(5, 2, spelling), 0, spelling)
        for spelling in ("played wildcard", "wildcard used",
                         "wildcards", "wildcard (MD6)",
                         "limitless chip played",
                         "my wildcard", "wildcard week",
                         "limitless week",
                         "wildcard activated",
                         "activate wildcard", "on wildcard",
                         "wildcard: yes", "LL"):
            self.assertEqual(
                transfer_cost(5, 2, spelling), 0, spelling)
        self.assertEqual(
            transfer_cost(5, 2, "wildcard not used"), 12)
        self.assertEqual(transfer_cost(5, 2, "bench boost"), 12)
        self.assertEqual(free_transfers(
            {"chip": "wild_card", "transfers_used": 0,
             "free_available": 2}), 2)

    def test_name_folds_beyond_nfkd(self):
        squad = [{"name": "Sørloth", "position": "F",
                  "team": "Paris Saint-Germain"}]
        # The outgoing spelling finds him; a namesake spelling
        # of the incoming player is already in the squad.
        squad.append({"name": "Jean Pierre", "position": "F",
                      "team": "Y"})
        with self.assertRaises(ValueError):
            apply_transfer(squad, "Sorloth",
                           {"name": "Jean-Pierre",
                            "position": "F", "team": "Z"})

    def test_accented_greek_name_is_the_same_player(self):
        # Folding only before NFKD keyed the tonos spelling
        # apart from the bare one (ί decomposes to ι, which
        # the fold map knows), so the same man filled two
        # squad slots; a grapheme joiner did the same.
        from ucl.models import name_key

        self.assertEqual(name_key("Νίκος"), name_key("Νικος"))
        self.assertEqual(name_key("ΝΙΚΟΣ"), name_key("Νικοσ"))
        self.assertEqual(
            name_key("Pedrinho\u034f"), name_key("Pedrinho"))
        self.assertEqual(
            name_key("Salah\ufe0f"), name_key("Salah"))


class TestSuggestionRobustness(unittest.TestCase):
    def test_blank_name_and_huge_projection_not_suggested(self):
        squad = [{"name": "Starter", "position": "F",
                  "team": "Arsenal"}]
        pool = [
            {"player": " ", "position": "F", "team": "Chelsea",
             "expected_points": 9},
            {"player": "Huge", "position": "F", "team": "Chelsea",
             "expected_points": 1e308},
            {"player": "Star", "position": "F", "team": "Chelsea",
             "expected_points": 8}]
        out = suggest_transfers(squad, pool, ["Starter"])
        self.assertEqual([s["in"] for s in out], ["Star"])


class TestClubSpellings(unittest.TestCase):
    def test_four_spellings_of_one_club_break_the_cap(self):
        # Man City / Manchester City / Manchester City FC /
        # man city counted as four clubs, so the squad held
        # four from one club with no error.
        squad = _valid_squad()
        for index, team in enumerate(
                ("Man City", "Manchester City",
                 "Manchester City FC", "man city")):
            squad[index] = dict(squad[index], team=team)
        errors = validate_squad(squad)
        self.assertTrue(
            any("maximum 3 per club" in e for e in errors),
            errors)

    def test_distinct_reals_stay_distinct(self):
        squad = _valid_squad()
        squad[1] = dict(squad[1], team="Real Sociedad")
        squad[4] = dict(squad[4], team="Real Sociedad")
        squad[7] = dict(squad[7], team="Real Madrid")
        errors = validate_squad(squad)
        self.assertFalse(
            any("maximum 3 per club" in e for e in errors),
            errors)


class TestMoreClubSpellings(unittest.TestCase):
    def test_feed_spellings_are_one_club(self):
        # Inter Milan/Man Utd/Barca/Sporting Lisbon and the
        # generic-prefix forms counted apart from the full
        # name, so a fourth player from the club passed.
        from ucl.models import club_key

        for spellings in (
                ("Inter Milan", "Inter", "Internazionale"),
                ("Man Utd", "Manchester United"),
                ("Barca", "FC Barcelona"),
                ("Sporting Lisbon", "Sporting CP"),
                ("Ajax Amsterdam", "Ajax"),
                ("BSC Young Boys", "Young Boys"),
                ("FK Bodo/Glimt", "Bodo/Glimt"),
                ("Qarabag FK", "Qarabag"),
                ("GNK Dinamo Zagreb", "Dinamo Zagreb"),
                ("Red Star Belgrade", "Crvena Zvezda"),
                ("VfL Wolfsburg", "Wolfsburg"),
                ("1. FC Union Berlin", "Union Berlin"),
                ("SS Lazio", "Lazio"),
                ("OGC Nice", "Nice")):
            keys = {club_key(name) for name in spellings}
            self.assertEqual(len(keys), 1, spellings)


if __name__ == "__main__":
    unittest.main()


class TestRound20FantasyRules(unittest.TestCase):
    def test_same_signing_is_suggested_once_at_his_best_use(self):
        squad = [{"name": "S%d" % i, "position": "F",
                  "team": "T%d" % i} for i in range(3)]
        pool = [{"player": "Star", "position": "F", "team": "Z",
                 "expected_points": 9.0}] + [
            {"player": "S%d" % i, "position": "F",
             "team": "T%d" % i, "expected_points": 1.0 + i}
            for i in range(3)]
        suggestions = suggest_transfers(squad, pool, ["S0", "S1", "S2"])
        self.assertEqual(
            [(s["out"], s["in"]) for s in suggestions],
            [("S0", "Star")])

    def test_unknown_positions_do_not_transfer_like_for_like(self):
        with self.assertRaises(ValueError):
            apply_transfer(
                [{"name": "A", "position": "?", "team": "X"}],
                "A", {"name": "B", "position": "?", "team": "Y"})

    def test_corrupt_free_transfer_count_is_clamped(self):
        # Clamped to the largest stage allowance (5), not
        # the league 2+1: MD13 gives five free.
        self.assertEqual(transfer_cost(8, 99), 12)
        self.assertEqual(transfer_cost(5, 5), 0)


class TestDoubtFlag(unittest.TestCase):
    def test_lowercase_doubt_is_flagged(self):
        squad = [_player("Out", "F", "Arsenal")]
        pool = [
            {"player": "Out", "position": "F", "team": "Arsenal",
             "expected_points": 2.0},
            {"player": "In", "position": "F", "team": "Chelsea",
             "expected_points": 6.0, "injury_status": "doubt"},
        ]
        suggestions = suggest_transfers(squad, pool, ["Out"])
        self.assertEqual(len(suggestions), 1)
        self.assertTrue(suggestions[0]["in_doubt"])


class TestRound21CaptainGain(unittest.TestCase):
    def test_signing_who_takes_the_armband_gains_the_copy(self):
        # 9-point star for a 4-point forward, current captain
        # 8: the move is worth 5 + 1 captain copy, so it beats
        # a 7.5-for-2 defender swap worth 5.5. Captain-blind
        # gain ranked the defender first.
        squad = [
            {"name": "FW One", "position": "F", "team": "A"},
            {"name": "MID One", "position": "M", "team": "B"},
            {"name": "DEF One", "position": "D", "team": "C"},
        ]
        pool = [
            {"player": "FW One", "position": "F", "team": "A",
             "expected_points": 4.0},
            {"player": "MID One", "position": "M", "team": "B",
             "expected_points": 8.0},
            {"player": "DEF One", "position": "D", "team": "C",
             "expected_points": 2.0},
            {"player": "Star FW", "position": "F", "team": "D",
             "expected_points": 9.0},
            {"player": "Good DEF", "position": "D", "team": "E",
             "expected_points": 7.5},
        ]
        out = suggest_transfers(
            squad, pool, ["FW One", "MID One", "DEF One"])
        self.assertEqual(out[0]["in"], "Star FW")
        self.assertEqual(out[0]["gain"], 6.0)
        self.assertEqual(out[0]["captain_gain"], 1.0)
        self.assertEqual(out[1]["captain_gain"], 0.0)


class TestRound23SuggestionDedupe(unittest.TestCase):
    def test_second_starter_keeps_his_next_best_signing(self):
        # Both forwards want Star; deduping the same signing
        # used to drop the second forward entirely instead of
        # falling back to Next.
        squad = [
            {"name": "S1", "position": "F", "team": "A",
             "player_id": 1},
            {"name": "S2", "position": "F", "team": "B",
             "player_id": 2},
        ]
        pool = [
            {"player": "S1", "player_id": 1, "position": "F",
             "team": "A", "expected_points": 2.0},
            {"player": "S2", "player_id": 2, "position": "F",
             "team": "B", "expected_points": 3.0},
            {"player": "Star", "player_id": 9, "position": "F",
             "team": "C", "expected_points": 9.0},
            {"player": "Next", "player_id": 10, "position": "F",
             "team": "D", "expected_points": 8.0},
        ]
        out = suggest_transfers(squad, pool, ["S1", "S2"])
        self.assertEqual([(s["out"], s["in"]) for s in out],
                         [("S1", "Star"), ("S2", "Next")])


class TestDuplicatePoolRow(unittest.TestCase):
    def test_starter_priced_at_his_best_pool_row(self):
        # A stale 1-point copy of the starter ahead of his
        # real 8-point row invented a 12-point gain for a
        # 9-point signing (1 + captain copy over a 5-point
        # captain); the real gain is 1 + 1.
        squad = [
            {"name": "A", "position": "F", "team": "X",
             "player_id": 1},
            {"name": "B", "position": "M", "team": "Y",
             "player_id": 2},
        ]
        pool = [
            {"player": "A", "position": "F", "team": "X",
             "player_id": 1, "expected_points": 1.0},
            {"player": "A", "position": "F", "team": "X",
             "player_id": 1, "expected_points": 8.0},
            {"player": "C", "position": "F", "team": "Z",
             "player_id": 3, "expected_points": 9.0},
            {"player": "B", "position": "M", "team": "Y",
             "player_id": 2, "expected_points": 5.0},
        ]
        out = suggest_transfers(squad, pool, ["A", "B"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["out_points"], 8.0)
        self.assertEqual(out[0]["gain"], 2.0)


class TestNameIdentity(unittest.TestCase):
    def test_name_spellings_are_one_player(self):
        # " pedrinho" beside "Pedrinho" validated as two
        # squad players, and the outgoing lookup needed the
        # exact spelling.
        squad = (
            [{"name": "G1", "position": "G", "team": "T1"},
             {"name": "G2", "position": "G", "team": "T2"}]
            + [{"name": f"D{i}", "position": "D", "team": f"T{i+3}"}
               for i in range(5)]
            + [{"name": f"M{i}", "position": "M", "team": f"T{i+8}"}
               for i in range(5)]
            + [{"name": "Pedrinho", "position": "F", "team": "T13"},
               {"name": " pedrinho", "position": "F", "team": "T13"},
               {"name": "F3", "position": "F", "team": "T14"}])
        self.assertIn("The squad has a player twice.",
                      validate_squad(squad))
        replaced = apply_transfer(
            squad, "PEDRINHO",
            {"name": "New Forward", "position": "F",
             "team": "Other", "player_id": 99})
        self.assertEqual(replaced[-3]["name"], "New Forward")


class TestSuggestionPosition(unittest.TestCase):
    def test_replacement_matches_the_squad_slot_position(self):
        # The starter is a defender in the squad but a
        # midfielder in the pool row: the suggestion sold
        # him for a midfielder, which is not a legal
        # like-for-like transfer.
        squad = [
            {"name": "A", "position": "D", "team": "X",
             "player_id": 1},
            {"name": "B", "position": "M", "team": "Y",
             "player_id": 2},
        ]
        pool = [
            {"player": "A", "position": "M", "team": "X",
             "player_id": 1, "expected_points": 2.0},
            {"player": "B", "position": "M", "team": "Y",
             "player_id": 2, "expected_points": 5.0},
            {"player": "C", "position": "M", "team": "Z",
             "player_id": 3, "expected_points": 9.0},
            {"player": "D", "position": "D", "team": "W",
             "player_id": 4, "expected_points": 8.0},
        ]
        out = suggest_transfers(squad, pool, ["A", "B"])
        self.assertEqual([(s["out"], s["in"]) for s in out],
                         [("A", "D"), ("B", "C")])


class TestNameSpellingIdentity(unittest.TestCase):
    def test_junior_comma_and_camel_spellings_are_one_player(self):
        # "Vinicius Jr" beside "Vinicius Junior", the
        # surname-first "Yamal, Lamine" and camel-eaten
        # "deJong" each validated as a second footballer.
        from ucl.models import club_key, name_key

        self.assertEqual(name_key("Vinicius Jr"),
                         name_key("Vinícius Júnior"))
        self.assertEqual(name_key("Yamal, Lamine"),
                         name_key("Lamine Yamal"))
        self.assertEqual(name_key("deJong"), name_key("De Jong"))
        self.assertEqual(name_key("vanDijk"), name_key("Van Dijk"))
        self.assertEqual(club_key("Paris St Germain"),
                         club_key("PSG"))
        squad = (
            [{"name": "G1", "position": "G", "team": "T1"},
             {"name": "G2", "position": "G", "team": "T2"}]
            + [{"name": f"D{i}", "position": "D", "team": f"T{i+3}"}
               for i in range(5)]
            + [{"name": f"M{i}", "position": "M", "team": f"T{i+8}"}
               for i in range(5)]
            + [{"name": "Vinicius Junior", "position": "F",
                "team": "T13"},
               {"name": "Vinicius Jr", "position": "F",
                "team": "T13"},
               {"name": "F3", "position": "F", "team": "T14"}])
        self.assertIn("The squad has a player twice.",
                      validate_squad(squad))


class TestShortClubSpellings(unittest.TestCase):
    def test_short_and_prefixed_spellings_are_one_club(self):
        from ucl.models import club_key

        for spellings in (
                ("Bayern München", "Bayern Munich"),
                ("BVB 09", "Borussia Dortmund"),
                ("1. FSV Mainz 05", "Mainz"),
                ("ACF Fiorentina", "Fiorentina"),
                ("RSC Anderlecht", "Anderlecht"),
                ("KRC Genk", "Genk"),
                ("Ferencvárosi TC", "Ferencvaros"),
                ("Villa", "Aston Villa"),
                ("West Ham", "West Ham United"),
                ("Brighton", "Brighton & Hove Albion"),
                ("Wolves", "Wolverhampton Wanderers"),
                ("Forest", "Nottingham Forest"),
                ("Palace", "Crystal Palace"),
                ("Leeds", "Leeds United")):
            keys = {club_key(name) for name in spellings}
            self.assertEqual(len(keys), 1, spellings)


class TestParticleAndYearSpellings(unittest.TestCase):
    def test_particle_camel_and_year_clubs_are_one_identity(self):
        from ucl.models import club_key, name_key

        for spellings in (("DeBruyne, Kevin", "Kevin De Bruyne"),
                          ("DiMaria", "Di Maria"),
                          ("DeLigt", "De Ligt"),
                          ("McTominay", "Mc Tominay")):
            self.assertEqual(name_key(spellings[0]),
                             name_key(spellings[1]), spellings)
        # VfL is a club prefix, never "Vf L".
        self.assertEqual(club_key("VfL Wolfsburg"),
                         club_key("Wolfsburg"))
        for spellings in (("Lille OSC", "Lille"),
                          ("Udinese Calcio", "Udinese"),
                          ("Como 1907", "Como"),
                          # The year/ordinal written first:
                          # "1. FC Heidenheim" and "1860
                          # Munich" counted apart from the
                          # bare club name in the cap.
                          ("1. FC Heidenheim", "Heidenheim"),
                          ("1. FC Köln", "Köln"),
                          ("1860 Munich", "Munich 1860"),
                          ("TSV 1860 Munich", "1860 Munich"),
                          ("1907 Como", "Como"),
                          ("RasenBallsport Leipzig", "RB Leipzig"),
                          ("OM", "Olympique Marseille"),
                          ("Bilbao", "Athletic Club"),
                          ("La Real", "Real Sociedad"),
                          ("The Celtic Football Club", "Celtic"),
                          ("Stade Brestois", "Brest"),
                          ("Stade Brestois 29", "Brest"),
                          # English/local-city and short
                          # spellings counted apart from
                          # their clubs in the cap.
                          ("Club Bruges", "Club Brugge"),
                          ("Legia Warszawa", "Legia Warsaw"),
                          ("Partizan Belgrade", "FK Partizan"),
                          ("Hamburg", "Hamburger SV"),
                          ("HSV", "Hamburger SV"),
                          ("Werder", "Werder Bremen"),
                          ("Cologne", "1. FC Köln"),
                          ("Düsseldorf", "Fortuna Düsseldorf"),
                          ("1860 Munich", "TSV 1860 München"),
                          ("BMG", "Borussia Mönchengladbach"),
                          ("S04", "FC Schalke 04"),
                          ("Hearts", "Heart of Midlothian"),
                          ("Celtic Glasgow", "Celtic")):
            self.assertEqual(club_key(spellings[0]),
                             club_key(spellings[1]), spellings)

    def test_full_and_bare_club_names_are_one_club(self):
        from ucl.models import _CLUB_ALIASES, club_key

        for spellings in (
                # The generic strip removes "de" before the
                # alias lookup, so the full Sporting name
                # never matched its own alias.
                ("Sporting Clube de Portugal", "Sporting CP"),
                ("Atl. Madrid", "Atletico Madrid"),
                ("GNK Dinamo", "Dinamo Zagreb"),
                ("ŠK Slovan", "Slovan Bratislava"),
                ("Ludogorets Razgrad", "Ludogorets"),
                ("Sheriff Tiraspol", "Sheriff"),
                ("RUSG", "Union Saint-Gilloise"),
                ("Brighton & Hove", "Brighton & Hove Albion"),
                ("Brighton and Hove", "Brighton"),
                ("Young Boys Bern", "BSC Young Boys"),
                ("SK Rapid Wien", "Rapid Vienna"),
                ("FK Austria Wien", "Austria Vienna")):
            self.assertEqual(club_key(spellings[0]),
                             club_key(spellings[1]), spellings)
        # No alias may be dead: every key must survive the
        # generic strip and reach its target.
        for key, target in _CLUB_ALIASES.items():
            self.assertEqual(club_key(key), target, key)
        # A different Dinamo stays a different club.
        self.assertNotEqual(club_key("Dinamo Tbilisi"),
                            club_key("Dinamo Zagreb"))


class TestQualifiedStatusSpellings(unittest.TestCase):
    def _suggestion(self, status):
        squad = [{"name": "Starter", "position": "F",
                  "team": "Arsenal"}]
        pool = [
            {"player": "Starter", "position": "F",
             "team": "Arsenal", "expected_points": 2.0},
            {"player": "Candidate", "position": "F",
             "team": "Chelsea", "expected_points": 9.0,
             "injury_status": status},
        ]
        return suggest_transfers(squad, pool, ["Starter"])

    def test_qualified_absences_never_suggested(self):
        # "unavailable for selection", "will miss out", a
        # named injury and a concussion protocol were
        # suggested as the upgrade beside OUT.
        for status in ("unavailable for selection",
                       "will miss out", "not selected",
                       "left out", "omitted", "head injury",
                       "muscle injury", "concussion protocol",
                       "operation required", "leaving club",
                       "joined another club"):
            self.assertEqual(
                self._suggestion(status), [], status)

    def test_qualified_doubts_are_flagged(self):
        # "serious doubt", "touch and go" and not match
        # fit were suggested unflagged beside DOUBT;
        # minor/carrying an injury stay doubts, not
        # rulings-out.
        for status in ("serious doubt", "big doubt",
                       "major doubt", "touch and go",
                       "not match fit",
                       "lacking match fitness",
                       "on the mend", "assessment needed",
                       "expected back soon", "ankle",
                       "cramp", "fatigue", "rested",
                       "probable", "minor injury",
                       "carrying an injury"):
            out = self._suggestion(status)
            self.assertEqual(len(out), 1, status)
            self.assertTrue(out[0]["in_doubt"], status)


class TestTemporalStatusQualifiers(unittest.TestCase):
    def _suggestion(self, status):
        squad = [{"name": "Starter", "position": "F",
                  "team": "Arsenal"}]
        pool = [
            {"player": "Starter", "position": "F",
             "team": "Arsenal", "expected_points": 2.0},
            {"player": "Candidate", "position": "F",
             "team": "Chelsea", "expected_points": 9.0,
             "injury_status": status},
        ]
        return suggest_transfers(squad, pool, ["Starter"])

    def test_temporal_absences_never_suggested(self):
        # A temporal qualifier hid the bare word:
        # "sidelined until January", "absent until",
        # "ill until Friday", "on loan until June",
        # not fit/unfit and paperwork pending were
        # suggested as the upgrade beside OUT.
        for status in ("sidelined until January",
                       "absent until January",
                       "missing for the match",
                       "ill until Friday",
                       "ineligible until January",
                       "cup tied for the tie",
                       "on loan until June",
                       "loaned to Chelsea",
                       "transferred to Chelsea",
                       "retired from football",
                       "released by mutual consent",
                       "sacked by the club",
                       "not fit", "unfit",
                       "not fit for Saturday",
                       "set to miss the match",
                       "expected to miss out",
                       "awaiting a work permit",
                       "work permit pending",
                       "not yet eligible",
                       "out of contract", "in rehab",
                       "leave of absence",
                       "not in contention",
                       "no chance of playing",
                       "0 percent chance"):
            self.assertEqual(
                self._suggestion(status), [], status)

    def test_temporal_doubts_are_flagged(self):
        # "doubtful for Saturday" and friends were
        # suggested unflagged; playing through injury
        # was vetoed outright and a negated doubt was
        # flagged as one.
        for status in ("doubtful for Saturday",
                       "questionable for Saturday",
                       "uncertain for Saturday",
                       "knock for Saturday",
                       "unlikely to feature",
                       "minutes limit",
                       "playing through injury",
                       "ban appeal pending",
                       "50 percent chance",
                       "absent from training"):
            out = self._suggestion(status)
            self.assertEqual(len(out), 1, status)
            self.assertTrue(out[0]["in_doubt"], status)
        out = self._suggestion("no injury doubt")
        self.assertEqual(len(out), 1)
        self.assertFalse(out[0]["in_doubt"])


class TestNamesakeXiAssignment(unittest.TestCase):
    def _squad(self):
        # Two Pedrinhos: a forward first, a defender second.
        squad = [{"name": "Pedrinho", "position": "F",
                  "team": "ClubA", "player_id": 1}]
        squad += [{"name": f"GK{i}", "position": "G",
                   "team": f"C{i}", "player_id": 10 + i}
                  for i in range(2)]
        squad += [{"name": f"DEF{i}", "position": "D",
                   "team": f"D{i}", "player_id": 20 + i}
                  for i in range(4)]
        squad.append({"name": "Pedrinho", "position": "D",
                      "team": "ClubB", "player_id": 2})
        squad += [{"name": f"MID{i}", "position": "M",
                   "team": f"M{i}", "player_id": 30 + i}
                  for i in range(5)]
        squad += [{"name": f"FWD{i}", "position": "F",
                   "team": f"F{i}", "player_id": 40 + i}
                  for i in range(2)]
        return squad

    def test_namesakes_start_in_their_own_positions(self):
        # The XI lookup took the first Pedrinho (forward)
        # for every slot, so the defender's 5-3-2 was
        # rejected and naming both was a duplicate.
        from ucl.fantasy import validate_xi

        squad = self._squad()
        self.assertEqual(validate_xi(
            ["GK0", "DEF0", "DEF1", "DEF2", "DEF3", "Pedrinho",
             "MID0", "MID1", "MID2", "FWD0", "FWD1"],
            squad, "5-3-2"), [])
        self.assertEqual(validate_xi(
            ["GK0", "DEF0", "DEF1", "DEF2", "Pedrinho",
             "MID0", "MID1", "MID2", "Pedrinho", "FWD0", "FWD1"],
            squad, "4-3-3"), [])
        # A third Pedrinho is still one player too many.
        errors = validate_xi(
            ["GK0", "DEF0", "DEF1", "DEF2", "Pedrinho",
             "MID0", "MID1", "Pedrinho", "Pedrinho",
             "FWD0", "FWD1"], squad, "4-3-3")
        self.assertIn("The starting XI has a player twice.", errors)

    def test_transfer_sells_the_namesake_at_that_position(self):
        from ucl.fantasy import apply_transfer

        out = apply_transfer(
            self._squad(), "Pedrinho",
            {"name": "NewDef", "position": "D",
             "team": "ClubC", "player_id": 99})
        self.assertEqual(
            [(p["name"], p["position"]) for p in out
             if p["name"] in ("Pedrinho", "NewDef")],
            [("Pedrinho", "F"), ("NewDef", "D")])


class TestStageRulesRound61(unittest.TestCase):
    def test_cap_allowance_and_chip_bar_by_matchday(self):
        # The league-phase cap/allowance were hardcoded:
        # a legal final squad was rejected, MD13's five
        # free transfers priced at two plus a rollover,
        # and chips could be burned on MD1/9/11 where
        # UEFA bars them.
        from ucl.fantasy import chip_allowed
        from ucl.payload_checks import xi_problems
        from ucl.xi import max_per_club_for_matchday

        self.assertEqual(
            [max_per_club_for_matchday(m) for m in range(1, 18)],
            [3] * 8 + [4] * 4 + [5, 5, 6, 6, 8])
        squad = []
        for pos, count in (("G", 2), ("D", 5), ("M", 5),
                           ("F", 3)):
            for i in range(count):
                squad.append(_player(
                    "%s%d" % (pos, i), pos,
                    "Alpha" if len(squad) < 8 else "Beta"))
        self.assertEqual(
            validate_squad(squad, matchday=17), [])
        self.assertTrue(validate_squad(squad, matchday=8))
        self.assertTrue(validate_squad(squad))
        players = []
        for i, pos in enumerate(
                ["G"] + ["D"] * 4 + ["M"] * 3 + ["F"] * 3):
            players.append({
                "player": "P%d" % i, "player_id": str(i + 1),
                "position": pos,
                "team": "Alpha" if i < 8 else "Beta",
                "expected_points": 5.0, "captain": i == 0})
        xi = {"formation": "4-3-3", "matchday": 17,
              "max_per_club": 8,
              "label": "Matchday 17 (Sat 05 Jun 2027)",
              "captain": "P0", "players": players,
              "total_points": 60.0,
              "total_points_no_captain": 55.0,
              "club_cap_relaxed": False}
        self.assertEqual(xi_problems(xi), [])
        # A relabelled league XI cannot borrow the cap.
        xi["label"] = "Matchday 7 (Tue 19 Jan 2027)"
        self.assertTrue(xi_problems(xi))
        xi["label"] = "Matchday 17 (Sat 05 Jun 2027)"
        xi["max_per_club"] = 3
        self.assertTrue(xi_problems(xi))
        quiet = {"transfers_used": 0, "free_available": 2}
        self.assertIsNone(free_transfers(quiet, matchday=1))
        self.assertEqual(free_transfers(quiet, matchday=2), 2)
        self.assertEqual(free_transfers(quiet, matchday=3), 3)
        self.assertIsNone(free_transfers(quiet, matchday=9))
        self.assertEqual(free_transfers(quiet, matchday=10), 2)
        self.assertIsNone(free_transfers(quiet, matchday=11))
        self.assertEqual(free_transfers(quiet, matchday=12), 3)
        self.assertEqual(free_transfers(quiet, matchday=13), 5)
        self.assertEqual(free_transfers(quiet, matchday=14), 3)
        self.assertEqual(free_transfers(quiet, matchday=17), 5)
        self.assertEqual(
            transfer_cost(
                5, free_transfers(quiet, matchday=13)), 0)
        self.assertEqual(
            transfer_cost(
                15, free_transfers(quiet, matchday=9)), 0)
        for matchday in (1, 9, 11):
            self.assertFalse(chip_allowed("wildcard", matchday))
            self.assertFalse(chip_allowed("limitless", matchday))
        for matchday in (2, 10, 12, 17):
            self.assertTrue(chip_allowed("wildcard", matchday))
        # An unknown matchday is not known to be unbarred:
        # None was "not in (1, 9, 11)", so a corrupt or
        # missing matchday offered a chip UEFA may bar.
        for matchday in (None, "x", 0, 18, 2.5, True,
                         float("nan"), 10 ** 400):
            self.assertFalse(chip_allowed("wildcard", matchday))
            self.assertFalse(chip_allowed("limitless", matchday))

    def test_huge_matchday_reads_unknown_not_a_crash(self):
        # float(10**400) raised OverflowError in the chip,
        # cap and publish-guard matchday checks.
        from ucl.fantasy import chip_allowed
        from ucl.xi import max_per_club_for_matchday

        self.assertFalse(chip_allowed("wildcard", 10 ** 400))
        self.assertEqual(max_per_club_for_matchday(10 ** 400), 3)
        self.assertEqual(free_transfers(None, matchday=10 ** 400), 2)


class DottedInitialIdentityTest(unittest.TestCase):
    def test_dotted_initial_is_the_spaced_initial(self):
        from ucl.models import club_key, name_key

        self.assertEqual(name_key("N.Jackson"), name_key("N Jackson"))
        self.assertEqual(name_key("N.Jackson"), name_key("N. Jackson"))
        # A dotted abbreviation still folds to one word, so
        # the club generic strip keeps working.
        self.assertEqual(
            club_key("F.C. København"), club_key("Copenhagen"))
        self.assertEqual(club_key("A.S. Roma"), club_key("Roma"))
        self.assertEqual(
            club_key("Galatasaray A.Ş."), club_key("Galatasaray"))
