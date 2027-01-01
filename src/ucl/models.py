"""Data models for the Champions League Analytics app.

Plain dataclasses, built from ESPN responses (see espn.py) or from rows
in the local cache (see store.py). No network access happens here.
"""

import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone


def canonical_id(value):
    """An id as identity, or None when there is no id.

    1, 1.0, "1", "01" and " 1 " are one player/club/fixture:
    keying identity on str(value) split them, so a duplicated
    row filled two XI slots and a fourth player from one club
    passed the cap whenever the copies disagreed on type.
    Id 0 is an id; True and a fractional number are not."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        return str(int(value)) if math.isfinite(value) \
            and value.is_integer() and abs(value) < 10 ** 30 \
            else None
    if isinstance(value, int):
        # str() of a 5000-digit int raises past Python's
        # conversion limit; no real id is that large, and a
        # corrupt one must not crash every identity check.
        return str(value) if abs(value) < 10 ** 30 else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        # "+01" is id 1 with a sign, and a 5000-digit string
        # crashed int() the same way; normalise by stripping
        # zeros instead of converting, so any length is safe.
        # "1.0" is id 1 spelled as a float string, the
        # string twin of the 1.0 float handled above.
        match = re.fullmatch(r"([+-]?)(\d+)(?:\.0+)?", text)
        if match:
            digits = match.group(2).lstrip("0") or "0"
            # Unicode decimal digits are the same number.
            digits = "".join(
                str(unicodedata.digit(char)) for char in digits)
            digits = digits.lstrip("0") or "0"
            if digits == "0":
                return "0"
            return ("-" if match.group(1) == "-" else "") + digits
        # A non-numeric id's case is a feed spelling too:
        # "ABC" and "abc" keyed as two clubs/players.
        return text.casefold()
    return None


def plain_number(value):
    """A finite float from a number or a plain decimal
    string, or None. float() alone read "1_0" goals as ten
    (32 fantasy points), an Arabic-digit score as a result
    and "1e2" minutes as a hundred — spellings no feed
    writes and the dashboard reads as no number at all.
    Identity (canonical_id) still folds digit scripts,
    because there the spelling is the same footballer;
    a quantity spelled that way is corrupt data."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(
                r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", text):
            return None
        value = float(text)
    if not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


_NAME_FOLDS = {"ø": "o", "ł": "l", "đ": "d", "ß": "ss",
               "æ": "ae", "œ": "oe", "þ": "th", "ı": "i",
               "ð": "d", "ŋ": "n", "ħ": "h", "ŧ": "t",
               # Cyrillic/Greek lookalikes are how a corrupt or
               # hostile feed spells one footballer as two:
               # "Pedrinhо" with a Cyrillic о keyed apart from
               # "Pedrinho" and filled a second XI slot.
               "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
               "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
               "һ": "h", "ԁ": "d", "ο": "o", "α": "a", "ε": "e",
               "ι": "i", "κ": "k", "ν": "v", "ρ": "p", "τ": "t",
               "υ": "u", "χ": "x"}


def name_key(value):
    """A name or club label as identity: case, spacing,
    accents and punctuation are how feeds spell one
    footballer or club, not two. NFKD alone leaves ø/ł/æ
    unfolded, so "Sørloth" beside "Sorloth" and
    "Jean-Pierre" beside "Jean Pierre" were two players."""
    if not isinstance(value, str):
        return None
    # Invisible characters are not part of a name: a zero-width
    # space or bidi control inside "Pedrinho" keyed him apart
    # from himself, the same trick the receipts redactor strips.
    value = "".join(
        char for char in value
        if ord(char) not in (0x200B, 0x200C, 0x200D, 0x200E,
                             0x200F, 0x00AD, 0x180E, 0xFEFF, 0x061C,
                             # Grapheme joiner and variation
                             # selectors are invisible too, and
                             # combining() keeps both.
                             0x034F)
        and not 0x2060 <= ord(char) <= 0x2064
        and not 0x202A <= ord(char) <= 0x202E
        and not 0x2066 <= ord(char) <= 0x2069
        and not 0xFE00 <= ord(char) <= 0xFE0F)
    # The acute accent goes before NFKD, which decomposes it
    # into a space plus a combining mark and splits O'Neil.
    # deJong/vanDijk are De Jong/Van Dijk with the space
    # eaten by a feed: split the camel hump before folding.
    # Two lowercase letters at least: VfL is a club prefix,
    # not "Vf L".
    value = re.sub(r"([a-z\u00e0-\u00ff]{2,})([A-Z\u00c0-\u00de])",
                   r"\1 \2", value)
    # A capitalised particle has only one lowercase letter:
    # "DeBruyne", "DiMaria", "DeLigt" and "McTominay" kept
    # the eaten space the two-lowercase guard above requires,
    # so each keyed apart from "De Bruyne" and filled a
    # second squad slot. Named particles only, so VfL (a
    # club prefix) is never split into "Vf L".
    value = re.sub(
        r"\b(De|Di|Da|Do|Dos|Das|Van|Von|Der|Den|Ten|Le|La|"
        r"El|Al|Bin|Ibn|Mc|St)([A-Z][a-z])", r"\1 \2", value)
    # An acronym glued to the word after it is the same
    # eaten space: "FCPorto", "SLBenfica" and "RBLeipzig"
    # counted apart from "FC Porto" and the rest, so a
    # fourth player from the club passed the cap. Two
    # capitals at least, so "VfL" is never split.
    value = re.sub(r"\b([A-Z]{2,})([A-Z][a-z])", r"\1 \2", value)
    folded = "".join(
        _NAME_FOLDS.get(char, char)
        for char in value.lower().replace("\u00b4", ""))
    plain = "".join(
        char for char in unicodedata.normalize("NFKD", folded)
        if not unicodedata.combining(char))
    # Fold again after NFKD: an accented Greek/Cyrillic
    # letter decomposes to the base letter the fold map
    # knows (ί to ι, ѐ to е), so folding only before
    # decomposition keyed "Νίκος" apart from "Νικος" and
    # the same man filled two squad slots.
    plain = "".join(_NAME_FOLDS.get(char, char) for char in plain)
    # Dash and middle-dot variants are the hyphen/space
    # another feed writes ("Jean—Pierre", "Al·Sadd"), and
    # the modifier-letter apostrophe is O'Neil's too.
    for dash in "-_\u2010\u2011\u2012\u2013\u2014\u00b7\u2027/":
        plain = plain.replace(dash, " ")
    # Every apostrophe spelling, including the acute accent
    # (which NFKD turns into a space, splitting O'Neil in
    # two) and the modifier half-ring feeds also write.
    for apostrophe in ("'", "`", "\u2019", "\u02bc", "\u2032",
                       "\u00b4", "\u02bb", "\u02b9", "\u2018"):
        plain = plain.replace(apostrophe, "")
    # A dotted initial is a separate word: "N.Jackson" keyed
    # "njackson" beside "N Jackson", so the same man filled
    # two squad slots. A dotted abbreviation is not: the
    # lookahead needs a real word after the dot, so
    # "F.C. København" and "A.S. Roma" still fold to the
    # "fc"/"as" the club generic strip expects.
    plain = re.sub(r"\b([a-z])\.(?=[a-z]{2,})", r"\1 ", plain)
    plain = plain.replace(".", "")
    # "Yamal, Lamine" is Lamine Yamal written surname-first,
    # as feeds and team sheets write him: the comma form
    # keyed apart and filled a second squad slot.
    if plain.count(",") == 1:
        surname, given = plain.split(",", 1)
        if surname.strip() and given.strip():
            plain = given + " " + surname
    plain = plain.replace(",", " ")
    words = []
    for word in plain.split():
        # Jr/Jnr and Sr are Junior/Senior abbreviated, and
        # St is Saint: "Vinicius Jr", "Paris St Germain" and
        # "St John" each keyed apart from the long form.
        words.append({"jr": "junior", "jnr": "junior",
                      "sr": "senior", "st": "saint"}.get(
                          word.casefold(), word))
    key = " ".join(words).casefold()
    return key or None


# Club spellings that are one club for the three-per-club
# cap: "Man City", "PSG", "Inter" and "Arsenal FC" counted
# apart from their full names, so a squad held four from
# one club whenever the feed spelled it two ways. Generic
# suffixes/prefixes (FC, CF, SK...) strip first; the map
# then folds the short names feeds actually use. Bare
# "Real" stays itself: Madrid and Sociedad share it.
_CLUB_GENERIC = {"fc", "cf", "sc", "sk", "bc", "afc", "ssc",
                 "as", "cd", "ac", "sl", "cp", "ff", "jk",
                 "kv", "de", "club", "fk", "bsc", "gnk",
                 "vfl", "tsg", "pfc", "nk", "hnk", "ofk",
                 "fsv", "sv", "ss", "us", "rc", "ogc", "acf",
                 "rsc", "krc", "tc", "osc", "calcio", "tsv",
                 # "The Celtic Football Club" counted apart
                 # from "Celtic" in the cap: the article and
                 # the word football are not the name.
                 "football", "the"}
_CLUB_ALIASES = {
    "man city": "manchester city",
    "psg": "paris saint germain",
    "paris sg": "paris saint germain",
    "inter": "internazionale",
    "internazionale milano": "internazionale",
    "bayern": "bayern munich",
    "atleti": "atletico madrid",
    "atletico de madrid": "atletico madrid",
    "spurs": "tottenham hotspur",
    "tottenham": "tottenham hotspur",
    "newcastle": "newcastle united",
    # The generic strip removes "de" before this lookup, so
    # the full-name alias keyed with it never matched:
    # "Sporting Clube de Portugal" counted apart from
    # "Sporting CP" and a fourth Sporting player passed.
    # "Atl. Madrid" and the bare forms the generic strip
    # itself creates ("GNK Dinamo" -> "dinamo", "SK Slovan"
    # -> "slovan") split the same way.
    "sporting clube portugal": "sporting",
    "sporting clube": "sporting",
    "atl madrid": "atletico madrid",
    "dinamo": "dinamo zagreb",
    "slovan": "slovan bratislava",
    "ludogorets razgrad": "ludogorets",
    "sheriff tiraspol": "sheriff",
    "bate borisov": "bate",
    "hajduk split": "hajduk",
    "atalanta bergamo": "atalanta",
    "rusg": "union saint gilloise",
    "apoel nicosia": "apoel",
    "omonia nicosia": "omonia",
    "hjk helsinki": "hjk",
    "dortmund": "borussia dortmund",
    "bvb": "borussia dortmund",
    "bvb 09 borussia dortmund": "borussia dortmund",
    "leverkusen": "bayer leverkusen",
    "bayer 04 leverkusen": "bayer leverkusen",
    "juve": "juventus",
    "psv": "psv eindhoven",
    "brugge": "brugge",
    "slavia prague": "slavia praha",
    "sparta prague": "sparta praha",
    "red bull salzburg": "rb salzburg",
    "salzburg": "rb salzburg",
    "leipzig": "rb leipzig",
    "rasenballsport leipzig": "rb leipzig",
    "rasen ballsport leipzig": "rb leipzig",
    "frankfurt": "eintracht frankfurt",
    "stuttgart": "vfb stuttgart",
    "marseille": "olympique marseille",
    "olympique de marseille": "olympique marseille",
    # "OM" and a bare "Bilbao" counted apart from their
    # clubs in the three-per-club cap beside "Marseille"
    # and "Athletic Bilbao".
    "om": "olympique marseille",
    "lille": "losc lille",
    "athletic bilbao": "athletic",
    "bilbao": "athletic",
    "kairat almaty": "kairat",
    "union sg": "union saint gilloise",
    "royale union saint gilloise": "union saint gilloise",
    "copenhagen": "copenhagen",
    "kobenhavn": "copenhagen",
    "malmo": "malmo",
    "olympiakos": "olympiacos",
    # The next spellings feeds use for the same clubs:
    # "Inter Milan", "Man Utd", "Barca", "Sporting Lisbon"
    # and "Ajax Amsterdam" each counted apart from the full
    # name, so a fourth player from the club passed the cap.
    "inter milan": "internazionale",
    "man utd": "manchester united",
    "man united": "manchester united",
    "manchester utd": "manchester united",
    "barca": "barcelona",
    "sporting lisbon": "sporting",
    "sporting lisboa": "sporting",
    "ajax amsterdam": "ajax",
    "feyenoord rotterdam": "feyenoord",
    "az alkmaar": "az",
    "alkmaar": "az",
    "basel 1893": "basel",
    "red star belgrade": "crvena zvezda",
    "red star": "crvena zvezda",
    "shakhtar": "shakhtar donetsk",
    "dynamo kiev": "dynamo kyiv",
    "dinamo kiev": "dynamo kyiv",
    "olympiacos piraeus": "olympiacos",
    "paok thessaloniki": "paok",
    "atletico": "atletico madrid",
    "betis": "real betis",
    "olympique lyon": "lyon",
    "olympique lyonnais": "lyon",
    "bologna 1909": "bologna",
    "1 union berlin": "union berlin",
    "1899 hoffenheim": "hoffenheim",
    "mainz 05": "mainz",
    "schalke 04": "schalke",
    "gladbach": "borussia monchengladbach",
    "monchengladbach": "borussia monchengladbach",
    "stade rennais": "rennes",
    "lazio": "lazio",
    # The spellings beside those: "Bayern Munchen" (the
    # club's own spelling), "BVB 09", "1. FSV Mainz 05",
    # "ACF Fiorentina", "RSC Anderlecht", "KRC Genk",
    # "Ferencvarosi TC" and the short names English feeds
    # use (Villa, West Ham, Brighton, Wolves, Forest,
    # Palace, Leeds) each counted apart from the full name.
    "bayern munchen": "bayern munich",
    "bvb 09": "borussia dortmund",
    "1 mainz 05": "mainz",
    "ferencvarosi": "ferencvaros",
    "real betis balompie": "real betis",
    "sociedad": "real sociedad", "la real": "real sociedad",
    "villa": "aston villa",
    "west ham": "west ham united",
    "brighton": "brighton & hove albion",
    "brighton and hove albion": "brighton & hove albion",
    # The short forms without "Albion" counted apart
    # from the club, as did the city-suffixed Young Boys
    # and the Wien spellings beside Vienna.
    "brighton & hove": "brighton & hove albion",
    "brighton and hove": "brighton & hove albion",
    "young boys bern": "young boys",
    "rapid wien": "rapid vienna",
    "austria wien": "austria vienna",
    "wolves": "wolverhampton wanderers",
    "wolverhampton": "wolverhampton wanderers",
    "forest": "nottingham forest",
    "palace": "crystal palace",
    "leeds": "leeds united",
    # "Stade Brestois" counted apart from "Brest".
    "stade brestois": "brest", "stade brestois 29": "brest",
    # The English/local-city and short spellings beside
    # those: "Club Bruges", "Legia Warszawa", "Partizan
    # Belgrade", "Hamburg"/"HSV", a bare "Werder",
    # "Cologne", a bare "Düsseldorf", "1860 Munich"
    # beside "TSV 1860 München", "BMG", "S04", "Hearts"
    # and "Celtic Glasgow" each counted apart from the
    # club, so a fourth player from it passed the cap.
    "bruges": "brugge",
    "legia warszawa": "legia warsaw",
    "partizan belgrade": "partizan",
    "hamburg": "hamburger", "hsv": "hamburger",
    "werder": "werder bremen",
    "cologne": "koln",
    "dusseldorf": "fortuna dusseldorf",
    "munchen": "munich",
    "bmg": "borussia monchengladbach",
    "s04": "schalke",
    "hearts": "heart of midlothian",
    "celtic glasgow": "celtic",
    "sassuolo": "sassuolo",
    "lens": "lens",
    "nice": "nice",
}


def club_key(value):
    """One club, however the feed spells it (see above).
    None for a missing/unknown label: "?" is not a club."""
    key = name_key(value)
    if not key or key == "?":
        return None
    words = [word for word in key.split()
             if word not in _CLUB_GENERIC]
    # A founding year is not part of the name a feed
    # compares: "Como 1907" counted apart from "Como" (the
    # Bologna 1909 / Basel 1893 aliases were this same case
    # patched one club at a time), so a fourth Como player
    # passed the cap. "Lille OSC" and "Udinese Calcio" are
    # the generic-suffix twins above.
    if len(words) > 1 and re.fullmatch(r"(?:18|19|20)\d{2}",
                                       words[-1]):
        words = words[:-1]
    # The same year written first ("1860 Munich", "1907
    # Como"), and the ordinal in "1. FC Heidenheim" /
    # "1. FC Köln", counted apart from the bare club name,
    # so a fourth player from it passed the cap. (Union
    # Berlin and Mainz only worked because each had its
    # own alias for the "1 ..." spelling.)
    while len(words) > 1 and (
            words[0] == "1"
            or re.fullmatch(r"(?:18|19|20)\d{2}", words[0])):
        words = words[1:]
    folded = " ".join(words) or key
    return _CLUB_ALIASES.get(folded, folded)


def instant(value):
    """Epoch seconds for an ISO date/datetime string, or None.

    Sorting date strings lexically orders by wall-clock text,
    not by moment: "2026-11-24T23:00+02:00" (21:00 UTC) sorted
    after "2026-11-24T22:00Z", so form read backwards and a
    later kickoff could be priced as the next fixture. Naive
    values are read as UTC, as elsewhere in the app."""
    parsed = _parse_moment(value)
    if parsed is None:
        return None
    try:
        return parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def _parse_moment(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        # A lowercase z is the same UTC marker; replacing
        # only the trailing marker keeps a stray Z inside a
        # corrupt value from being silently repaired.
        parsed = datetime.fromisoformat(
            re.sub(r"[zZ]$", "+00:00", value.strip()))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def utc_date(value):
    """The UTC calendar date of an ISO datetime, or None.

    The first ten characters are the feed's local date: a
    Tuesday-night kickoff written "2026-11-25T00:30+02:00"
    read as Wednesday, so the matchday cluster, the
    per-day captain and the dashboard dates all called it
    the second night."""
    parsed = _parse_moment(value)
    if parsed is None:
        return None
    try:
        # An offset that pushes the UTC moment past the
        # representable calendar ("9999-12-31T23:59-12:00",
        # "0001-01-01T00:00+14:00") is corrupt data, not a
        # crash: fromtimestamp raised ValueError and took
        # form, head-to-head and the export with it.
        return parsed.astimezone(timezone.utc).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def fixture_key(match):
    """One row per fixture, however the feed spells it.

    The ESPN id when carried; otherwise the UTC date and the
    two clubs. Keying the fallback on the raw date text split
    one fixture written "2026-11-24T20:00Z" and
    "2026-11-24T22:00+02:00" into two, so form counted the
    win twice and a knockout leg read as both legs."""
    espn_id = canonical_id(match.get("espn_id"))
    if espn_id is not None:
        return ("id", espn_id)
    date = utc_date(match.get("date"))
    if date is None:
        # An unreadable date is no date, however spelled:
        # None beside "" or "  ", and "TBC" beside "tbc ",
        # split one duplicated row into two form results,
        # and a list or dict date crashed the identity set
        # as unhashable instead of reading as undated.
        raw = match.get("date")
        text = raw.strip() if isinstance(raw, str) else ""
        date = text[:10].casefold() if text else None
    return ("fixture", date, canonical_id(match.get("home_id")),
            canonical_id(match.get("away_id")))


@dataclass
class Team:
    espn_id: str
    name: str
    abbreviation: str | None = None
    league: str = "uefa.champions"


@dataclass
class Standing:
    espn_id: str
    name: str
    rank: int | None = None
    played: int | None = None
    wins: int | None = None
    draws: int | None = None
    losses: int | None = None
    goals_for: int | None = None
    goals_against: int | None = None
    goal_difference: int | None = None
    points: int | None = None
    abbreviation: str | None = None


@dataclass
class Match:
    espn_id: str
    league: str
    date: str | None
    home_id: str
    home_name: str
    home_score: int | None
    away_id: str
    away_name: str
    away_score: int | None
    state: str | None = None
    round: str | None = None

    @staticmethod
    def _score_value(value):
        """A plausible whole score as an int, or None. True read as a
        1-1 draw, 1.5/-1/infinity all produced a result, and
        99-0 was a form result here while the projection model
        called it missing data."""
        if isinstance(value, bool):
            return None
        if isinstance(value, str):
            # ESPN's own scoreboard sends scores as strings;
            # elimination and the projection read "2" as a
            # score while form read the match as unfinished
            # and dropped the result. A fractional or signed
            # spelling is still corrupt, not a score.
            text = value.strip()
            # ASCII digits only: isdecimal() alone read an
            # Arabic-digit "٢" as a 2-0 result no feed sent.
            if not text.isascii() or not text.isdecimal() \
                    or len(text) > 2:
                return None
            value = int(text)
        if isinstance(value, float):
            if not value.is_integer():
                return None
            value = int(value)
        if not isinstance(value, int) or not 0 <= value <= 15:
            return None
        return value

    def __post_init__(self):
        for field in ("home_score", "away_score"):
            value = self._score_value(getattr(self, field))
            if value is not None:
                setattr(self, field, value)

    @property
    def finished(self):
        # Both scores: a post match with only the home score in
        # the feed used to crash result_for comparing int to None.
        # State casing is the feed's, not a different state.
        return (isinstance(self.state, str)
                and self.state.strip().lower() == "post"
                and self._score_value(self.home_score) is not None
                and self._score_value(self.away_score) is not None)

    def result_for(self, team_id):
        """'W', 'D' or 'L' for the given team, or None if not finished."""
        if not self.finished:
            return None
        team = canonical_id(team_id)
        home = canonical_id(self.home_id)
        away = canonical_id(self.away_id)
        # "01", 1 and 1.0 are one club: raw str() comparison
        # handed the home club no result at all whenever the
        # feed and the caller spelled its id differently. A
        # club playing itself has no result either.
        if team is None or home is None or away is None \
                or home == away or team not in (home, away):
            return None
        if self.home_score == self.away_score:
            return "D"
        home_won = self.home_score > self.away_score
        if team == home:
            return "W" if home_won else "L"
        return "L" if home_won else "W"


@dataclass
class Player:
    espn_id: str
    name: str
    position: str | None = None  # G, D, M, F
    position_name: str | None = None
    team_id: str | None = None
    jersey: int | None = None
    age: int | None = None


@dataclass
class PlayerSeasonStats:
    espn_id: str
    goals: float = 0
    assists: float = 0
    shots: float = 0
    shots_on_target: float = 0
    attempts_in_box: float = 0
    big_chances_created: float = 0
    big_chances_missed: float = 0
    progressive_carries: float = 0
    touches_in_opp_box: float = 0
    shot_assists: float = 0
    appearances: float = 0
    minutes: float = 0
    starts: float = 0
    yellow_cards: float = 0
    red_cards: float = 0
    own_goals: float = 0
    pass_pct: float | None = None
    recoveries: float = 0
    clean_sheets: float = 0
    saves: float = 0
    goals_conceded: float = 0
    penalties_saved: float = 0
    penalties_missed: float = 0
    penalty_goals: float = 0

    @property
    def per_90(self):
        """Goals/assists per 90 minutes, or None if the player has not
        played enough to rate."""
        def count(value):
            number = plain_number(value)
            if number is None:
                return None
            # Whole counts only: 2.9 goals in 270 minutes
            # published a 0.97-per-90 rate for goals nobody
            # scored, while every other surface treats a
            # fractional count as corrupt.
            if not math.isfinite(number) or number < 0 \
                    or not number.is_integer():
                return None
            return number

        minutes = count(self.minutes)
        if not minutes or minutes < 90:
            return None
        values = {}
        for key in ("goals", "assists", "shots", "shots_on_target"):
            number = count(getattr(self, key))
            if number is None:
                return None
            values[key] = number * 90.0 / minutes
        return values
