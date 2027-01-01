"""The stale-data banner names sources in plain English.

Coverage scopes are internal keys (``league:uefa.champions``,
``team:359``); showing them raw tells a reader nothing. The banner
must translate them and give the last-updated date.
"""

import contextlib
import io
import pathlib
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

INDEX = pathlib.Path(__file__).resolve().parents[1] / "docs" / "index.html"


class StaleLabelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_league_scope_is_named_for_readers(self):
        self.assertIn("Non-Premier-League injury data", self.html)

    def test_team_scope_is_named_for_readers(self):
        self.assertIn("Injury data for one Premier League club", self.html)

    def test_raw_scope_is_not_shown(self):
        self.assertNotIn('Injury source \\"" + scope', self.html)

    def test_last_updated_date_is_shown(self):
        self.assertIn('" (last updated " + at.toLocaleDateString()', self.html)

    def test_non_pl_stale_suffix_is_conditional_on_age(self):
        # Fresh non-PL data must not be labelled stale, and stale
        # data must not lose the label: the suffix follows the
        # same three-day threshold as the banner.
        self.assertIn('(leagueStale ? " (stale)" : "")', self.html)
        self.assertNotIn(
            'leagueCov.updated).toLocaleDateString() + " (stale)"',
            self.html,
        )

    def test_pl_date_comes_from_pl_coverage_not_any_source(self):
        # injuries_updated stamps any source landing; the PL
        # header date must come from per-club coverage instead.
        self.assertIn('scope.indexOf("team:") === 0', self.html)
        self.assertIn("dateLabel(plUpdated || data.injuries_updated)",
                      self.html)

    def test_unreadable_timestamps_do_not_read_as_invalid_date(self):
        # A corrupt generated_at/injuries timestamp is a truthy
        # Invalid Date: the header printed it literally beside
        # the banner saying the age was unknown.
        self.assertIn('return "an unknown time";', self.html)
        self.assertIn('"Data as of " + dateLabel(data.generated_at)',
                      self.html)
        self.assertIn("dateLabel(leagueCov.updated, true)", self.html)
        self.assertNotIn(
            "new Date(data.generated_at).toLocaleString()", self.html)
        self.assertNotIn("leagueAt.toLocaleDateString()", self.html)

    def test_future_timestamps_warn_instead_of_looking_fresh(self):
        # A future generated_at/injuries_updated has a negative
        # age and would otherwise pass every staleness check.
        self.assertIn("refresh timestamp is in the future", self.html)
        self.assertIn("injury data timestamp is in the future", self.html)

    def test_injury_status_is_escaped_in_options(self):
        # A markup-bearing injury_status from data.json
        # broke out of the bench/captain <option> and
        # rendered as live HTML; every other field was
        # already escaped.
        self.assertIn("esc(bEntry.injury_status)", self.html)
        self.assertIn("esc(entry.injury_status)", self.html)
        self.assertNotIn('" · " + bEntry.injury_status', self.html)
        self.assertNotIn('" · " + entry.injury_status', self.html)

    def test_swap_pool_never_offers_a_ruled_out_player(self):
        # The dashboard only read exact OUT/SUSPENDED, so an
        # "injured"/"will not feature"/"two match
        # suspension" player in a stale pool was offered as
        # the swap/suggestion beside the Python veto; the
        # classification now mirrors suggest_transfers.
        self.assertIn("!entryRuledOut(a)", self.html)
        self.assertIn("function entryRuledOut(entry)", self.html)
        self.assertIn("function entryDoubt(entry)", self.html)
        self.assertIn('"WILL NOT FEATURE"', self.html)
        # The rest of the Python ruled-out list: awaiting a
        # visa/registration, clubless, in a boot and pending
        # registration were suggested here as the upgrade.
        for phrase in ('"CLUBLESS"', '"IN A BOOT"',
                       '"PENDING REGISTRATION"',
                       '"AWAITING VISA"',
                       'OPERATION REQUIRED',
                       '"UNDERGOING REHAB"'):
            self.assertIn(phrase, self.html)
        self.assertIn("entryDoubt(best)", self.html)
        self.assertNotIn('a.injury_status !== "OUT"', self.html)

    def test_doubt_discount_is_not_applied_twice(self):
        # rank_players already discounts DOUBT projections before
        # export; the dashboard must not discount them again, and
        # must not veto doubtful players from the fantasy XI.
        self.assertNotIn(
            'injury_status === "DOUBT" ? 0.8', self.html)
        self.assertNotIn(
            'entry.injury_status !== "OUT" && entry.injury_status !== "DOUBT"',
            self.html)

    def test_banner_sits_above_the_hero_stats(self):
        # A warning below the headline numbers is read after them.
        self.assertLess(self.html.index('id="stale-banner"'),
                        self.html.index('class="hero-stats"'))

    def test_missing_coverage_and_past_matchday_warn(self):
        self.assertIn("Non-PL injury data: no coverage", self.html)
        self.assertIn(
            "Non-Premier-League injury coverage is missing", self.html)
        self.assertIn("has already been played", self.html)

    def test_autopick_does_not_claim_to_be_best(self):
        self.assertNotIn("best valid 15", self.html)
        self.assertIn("not a proven best squad", self.html)

    def test_swap_clears_stale_day_captains_and_keeps_discipline(self):
        self.assertIn("workingXi.captains = null", self.html)
        self.assertIn("discipline: alt.discipline || null", self.html)

    def test_club_cap_relaxed_xi_is_warned_about(self):
        self.assertIn("workingXi.club_cap_relaxed", self.html)
        self.assertIn("breaks the per-club cap for this stage", self.html)

    def test_swap_pool_tells_same_name_players_apart(self):
        # Name-keying collapsed two same-name players in the
        # swap pool and swapped in the wrong club's player.
        # Raw id keying split one man spelled 12 / "012" /
        # Arabic digits into two pool rows, and id 0 became
        # no id at all.
        self.assertIn('var id = canonicalIdKey(a.player_id);',
                      self.html)
        self.assertIn('canonicalIdKey(a.player_id) ===',
                      self.html)
        self.assertIn(
            'player_id: alt.player_id != null ? alt.player_id : null',
            self.html)

    def test_suggestion_for_starter_missing_from_pool(self):
        # The pool excludes OUT players; the injured starter has
        # no pool entry and must still get a suggestion, priced
        # from zero against bench cover that is not ruled out.
        self.assertIn("if (!mine && !squadEntry) return;", self.html)
        self.assertIn("var baseline = outPoints, benchAlt = null;",
                      self.html)
        self.assertIn("Ruled-out bench cover is not cover.", self.html)
        # Folded suggestion dedupe, squad-slot formation
        # count, and the Python projection cap: one signing
        # spelled two club ways headed the list twice, and
        # a corrupt 1e308 projection priced infinite gain.
        self.assertIn(
            'var key = nameKey(s.in) + "|" + clubKey(s.inTeam);',
            self.html)
        self.assertIn("var p = (s && s.position) ||", self.html)
        self.assertIn(
            "Math.abs(entry.expected_points) <= 100", self.html)

    def test_duplicate_banner_warnings_are_shown_once(self):
        self.assertIn("warnings.indexOf(warning) === index", self.html)


class CliStaleWarningTest(unittest.TestCase):
    def _warn(self, meta):
        from ucl.cli import _warn_if_stale
        from ucl.store import Store

        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        store = Store(tmp.name)
        try:
            for key, value in meta.items():
                store.set_meta(key, value)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                _warn_if_stale(store)
            return out.getvalue()
        finally:
            store.close()
            pathlib.Path(tmp.name).unlink(missing_ok=True)

    def test_old_cache_warns_before_picks(self):
        old = (datetime.now(timezone.utc) - timedelta(days=16)).isoformat()
        text = self._warn(
            {"last_refresh": old, "last_injuries_refresh": old})
        self.assertIn("stale data", text)
        self.assertIn("stale injury data", text)

    def test_missing_and_future_timestamps_warn(self):
        self.assertIn("no data refresh timestamp", self._warn({}))
        future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        text = self._warn(
            {"last_refresh": future, "last_injuries_refresh": future})
        self.assertIn("in the future", text)

    def test_fresh_cache_is_quiet(self):
        now = datetime.now(timezone.utc).isoformat()
        self.assertEqual(
            self._warn({"last_refresh": now,
                        "last_injuries_refresh": now}), "")


class FutureCoverageLabelTest(unittest.TestCase):
    def test_future_coverage_is_warned_not_fresh(self):
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("timestamped in the future", html)
        self.assertIn("(coverage[scope] || {}).updated", html)


class DashboardControlsLabelTest(unittest.TestCase):
    def test_every_control_has_a_name_and_toggle_state(self):
        html = INDEX.read_text(encoding="utf-8")
        # Placeholder-only search, title-only remove buttons and
        # unassociated captain labels left screen-reader users
        # with unnamed controls; toggles announced no state.
        for needle in (
                "for='fantasy-q'", "aria-label='Remove ",
                "for='cap-tue'", "for='cap-wed'",
                "for='tr-out'", "for='tr-in'",
                "aria-pressed='\" + (FSEARCH.pos === pos)",
                "aria-pressed='\" + active"):
            self.assertIn(needle, html)

    def test_stored_state_is_validated_on_load(self):
        # Corrupt localStorage rows crashed the render and a
        # wrong-shaped chipsUsed broke matchday controls.
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("seenNames[nameKey(row.name)]", html)
        self.assertIn("rec.freeAvailable = F_FREE_TRANSFERS", html)
        # A blank/invisible-only squad name loaded as a
        # player, and a league record carrying null or
        # five free transfers priced every move free.
        self.assertIn("!nameKey(row.name)", html)
        self.assertIn(
            "rec.freeAvailable > F_FREE_TRANSFERS + 1", html)
        self.assertIn("free = Math.min(free, 5)", html)
        # Ruled-out reads every spelling, not only a
        # discipline flag of exactly true.
        self.assertIn("!entryRuledOut(entry)", html)


if __name__ == "__main__":
    unittest.main()


class DashboardRound20Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_own_squad_offers_every_legal_formation(self):
        # xi.py offers eight shapes for the headline XI; the
        # squad builder offered six, so 5-4-1 and 5-2-3 could
        # not be set up for his own team at all.
        self.assertIn('"5-4-1": { G: 1, D: 5, M: 4, F: 1 }', self.html)
        self.assertIn('"5-2-3": { G: 1, D: 5, M: 2, F: 3 }', self.html)

    def test_chip_switch_and_reset_free_the_chip(self):
        self.assertIn("FSTATE.chipsUsed[rec.chip] = null", self.html)
        self.assertIn("FSTATE.chipsUsed[chip] === md", self.html)

    def test_best_captain_is_a_starter_who_can_play(self):
        self.assertNotIn(
            "consider(FSTATE.squad.map", self.html)
        self.assertIn("!fantasyAvailable(n)", self.html)


class DashboardRound26Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_suggestions_use_exact_reoptimised_gain(self):
        self.assertIn("function fantasyBestTotal(entries)", self.html)
        self.assertIn("after.scored - exactBefore.scored", self.html)
        self.assertIn("re-optimised over formations", self.html)
        self.assertNotIn(
            "measured against the best option you already own",
            self.html)
        # Duplicated pool rows of one signing filled the
        # twenty candidate slots and sliced out the
        # distinct next-best signing (mirror of Python).
        self.assertIn("seenCandidate[key]", self.html)

    def test_auto_xi_chooses_formation_and_fills_ruled_out_slots(self):
        self.assertIn("fantasyAutoXi(rec, true)", self.html)
        self.assertIn("rec.formation = best.formation", self.html)
        self.assertNotIn(
            'POOL[s.name].injury_status === "DOUBT"', self.html)

    def test_captain_auto_pick_is_by_day(self):
        self.assertIn("var byDay = fantasyBestCaptains(rec);",
                      self.html)
        self.assertIn("rec.captainWed = byDay.wed.name", self.html)

    def test_second_night_captain_must_be_yet_to_play(self):
        # A stored second-night captain whose fixture
        # is on the first night promised a switch UEFA
        # does not allow, priced into the switched
        # total; a one-night matchday has no switch.
        self.assertIn(
            "wedEntry.fixture_date <= dates[0]", self.html)
        self.assertIn("dates.length < 2", self.html)

    def test_stored_chip_on_impossible_matchday_is_cleared(self):
        # chipsUsed wildcard MD25 / limitless MD9 burned
        # both chips for the season: the validator
        # allowed matchdays to 30 and never checked the
        # barred MD1/9/11 without a matchday record.
        # Blank/self stored transfers counted to -4.
        self.assertIn("parsed.chipsUsed[chip] > 17",
                      self.html)
        self.assertIn(
            "fChipBarred(parsed.chipsUsed[chip])",
            self.html)
        self.assertIn("nameKey(t.out) === nameKey(t.in)",
                      self.html)

    def test_stored_xi_names_are_canonicalised(self):
        # "Salah" beside " salah " in a stored XI was a
        # folded duplicate the exact dedupe kept, the
        # accented spelling discarded the whole XI as
        # not-in-squad, a folded captain spelling reset
        # the armband, and a consecutive repeat of one
        # transfer counted a second -4.
        self.assertIn("function canonicalSquadName(name)",
                      self.html)
        self.assertIn("rec.xi = rec.xi.map(canonicalSquadName)",
                      self.html)
        self.assertIn("seenXi[nameKey(n)]", self.html)
        self.assertIn(
            "rec.captainTue = canonicalSquadName(rec.captainTue)",
            self.html)
        self.assertIn("move === lastTransfer", self.html)

    def test_manual_transfer_cannot_buy_a_ruled_out_player(self):
        self.assertIn("is ruled out this matchday", self.html)


class TableEscapingTest(unittest.TestCase):
    def test_table_cells_and_matchday_are_escaped(self):
        # Numbers from data.json are still data: a markup-bearing
        # rank/points/matchday rendered as live HTML, a raw
        # status broke out of the badge class attribute, and a
        # missing status crashed the table render.
        html = INDEX.read_text(encoding="utf-8")
        for needle in ("esc(row.rank)", "esc(row.points)",
                       "esc(DATA.matchday)", "badgeCls"):
            self.assertIn(needle, html)
        self.assertNotIn("row.status.toLowerCase()", html)
        self.assertNotIn('"<td>" + row.rank', html)


class PlainEnglishLabelsTest(unittest.TestCase):
    def test_section_hints_keep_their_explanation_after_load(self):
        # The load handler used to overwrite both hints with a
        # bare matchday label, dropping what the lists mean.
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("outside the headline top 10", html)
        self.assertIn("Projections are estimates, not guarantees", html)
        self.assertIn("top 20 by expected points", html)
        self.assertNotIn('", by expected points."', html)

    def test_projection_breakdown_spells_out_its_terms(self):
        html = INDEX.read_text(encoding="utf-8")
        for needle in ('"Appearance "', '"Assists "',
                       '"Clean sheet "', '"Recoveries "',
                       '"Yellow cards "', '"Goals conceded "',
                       '" · clean sheet "'):
            self.assertIn(needle, html)
        for abbrev in ('"App "', '"Ast "', '"Rec "', '"Yel "',
                       '"GC "'):
            self.assertNotIn(abbrev, html)


class TableHeaderLabelsTest(unittest.TestCase):
    def test_table_abbreviations_are_spelled_out(self):
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("P played, W won, D drawn, L lost", html)
        self.assertIn('title="Goal difference"', html)
        self.assertIn('scope="col"', html)


class LoadFailureTest(unittest.TestCase):
    def test_no_javascript_and_failed_load_say_so_everywhere(self):
        # With JS off the page sat on "Loading…" forever, and a
        # failed fetch left the table and ranked lists blank,
        # which reads as "nothing to report", not "broken".
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("<noscript>", html)
        self.assertIn("needs JavaScript to load its data", html)
        for needle in ("League table unavailable — data failed",
                       "No players to watch — data failed",
                       "No projections — data failed",
                       "nothing \" +\n      \"below is current"):
            self.assertIn(needle, html)


class ChipBarTest(unittest.TestCase):
    def test_unknown_matchday_bars_chips(self):
        # Mirror of fantasy.chip_allowed: a chip stored
        # under a corrupt matchday key was kept and burned,
        # and a missing DATA.matchday offered both chips.
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("return matchday === null || matchday === 1 ||",
                      html)


class BadgeExplanationTest(unittest.TestCase):
    def test_form_and_discipline_badges_explain_themselves(self):
        # Form pills read as bare "W D L" letters and the ban
        # reason lived in a hover title touch users never see.
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("Recent form, ", html)
        self.assertIn("oldest first: ", html)
        self.assertIn("aria-hidden='true'", html)
        self.assertIn("one more yellow card triggers a one-match ban",
                      html)
        self.assertIn("sr-only'> (", html)


class DashboardIdentityMirrorTest(unittest.TestCase):
    def test_identity_fold_mirrors_python(self):
        # The dashboard fold missed the lookalikes, invisible
        # characters and dotted initials Python folds, so a
        # Cyrillic-o Pedrinho loaded as a second squad player
        # and F.C. Koebenhavn counted apart from Copenhagen
        # in the stored-squad cap.
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("function foldIdentity(text)", html)
        self.assertIn('normalize("NFKD")', html)
        self.assertIn(r"/\b([a-z])\.(?=[a-z]{2,})/g", html)
        self.assertIn("hasOwnProperty.call(generic, w)", html)
        self.assertIn("hasOwnProperty.call(words, w)", html)
        # Fold again after NFKD and strip every combining
        # mark: the tonos spelling and a mark outside
        # U+0300-U+036F loaded as second squad players.
        self.assertIn("function foldLetters(s)", html)
        self.assertIn(r"replace(/\p{M}/gu", html)
        self.assertIn('.replace(/ς/g, "σ")', html)

    def test_pool_and_name_maps_are_folded_and_prototype_safe(self):
        # Exact-name POOL keying missed a squad "Odegaard"
        # beside the pool's accented spelling, a duplicate
        # add under the other spelling built a squad its own
        # validator rejected, and feed names like
        # Constructor/__proto__ reached Object's properties.
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("var POOL = Object.create(null);", html)
        self.assertIn("POOL[nameKey(p.player)] = p", html)
        self.assertIn("POOL[nameKey(name)]", html)
        self.assertIn(
            "nameKey(p.name) === nameKey(name)", html)
        self.assertIn("var seenNames = Object.create(null);", html)
        # A negative captain still scores double: initialising
        # the captain copy at zero overstated the exact total.
        self.assertIn("var total = 0, captain = -Infinity;", html)

    def test_repo_saved_state_is_validated_like_local_state(self):
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("function validateFantasyState(parsed)", html)
        self.assertIn("FSTATE = validateFantasyState(saved);", html)
        self.assertNotIn("FSTATE = saved;", html)

    def test_suggestion_position_comes_from_the_squad_slot(self):
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn(
            "var pos = squadEntry ? squadEntry.position : mine.position;",
            html)
        self.assertIn("benchCanCover(s.position)", html)


    def test_camel_and_glued_acronym_clubs_are_one_club(self):
        # "ManCity"/"RealMadrid" counted apart from their
        # spaced spellings in the dashboard cap, and a glued
        # acronym ("FCPorto", "RBLeipzig") apart from "FC
        # Porto" in both folds, so a fourth player from the
        # club passed.
        from ucl.models import club_key

        for spellings in (("ManCity", "Man City"),
                          ("RealMadrid", "Real Madrid"),
                          ("ParisSaintGermain", "PSG"),
                          ("FCPorto", "FC Porto"),
                          ("SLBenfica", "Benfica"),
                          ("RBLeipzig", "RB Leipzig"),
                          ("VfL Wolfsburg", "Wolfsburg")):
            self.assertEqual(club_key(spellings[0]),
                             club_key(spellings[1]), spellings)
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn(r".replace(/\b([A-Z]{2,})([A-Z][a-z])/g", html)


class DashboardCaptainNightsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_single_night_matchday_offers_no_captain_switch(self):
        # MD8 is one Wednesday and the final one Saturday:
        # the page still rendered a second captain select
        # under the fallback weekday ("switch from
        # Wednesday to Wednesday") and a pick in it was
        # silently cleared on the next render.
        self.assertIn("var hasSecondNight = mdDates.length !== 1;",
                      self.html)
        self.assertIn("if (hasSecondNight) {", self.html)
        self.assertIn("var capWedSelect = "
                      "document.getElementById(\"cap-wed\");",
                      self.html)
        self.assertNotIn(
            'document.getElementById("cap-wed")'
            '.addEventListener', self.html)

    def test_captain_selects_offer_only_that_nights_starters(self):
        # Both selects listed the whole XI: a first-night
        # player picked as second-night captain was
        # silently cleared, and a second-night player was
        # labelled the first night's captain.
        self.assertIn("function capEligible(n, second, current)",
                      self.html)
        self.assertIn("entry.fixture_date > mdDates[0]", self.html)
        self.assertIn("entry.fixture_date === mdDates[0]",
                      self.html)
