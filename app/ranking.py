import json
from collections import Counter
import math
import os
import re
import unicodedata
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from itertools import groupby
from urllib.parse import urlsplit, parse_qsl, unquote

DEFAULTS = dict(
    provider=0.15,
    coverage=0.32,
    exact=0.10,
    role=0.12,
    primary=0.20,
    copied=-0.22,
    shared_snippet=-0.12,
    stale=-0.45,
    recent=0.035,
    version=0.50,
    mismatch=-0.65,
    independent_evidence=0.15,
    authority=0.38,
    documentation=0.14,
    preview=-0.65,
    prerelease=-0.85,
    legacy=-0.85,
    document=0.20,
    wrong_document=-0.85,
    period=0.38,
    wrong_period=-0.80,
    stuffing=-0.28,
    language_mismatch=-0.30,
)
# Role descriptions activate evidence vocabularies, never provider queries.
ROLE_PROFILES = (
    ("finance financial accounting accountant controller procurement cfo finops",
     "price prices pricing cost costs fees billing billed invoices invoice budget "
     "spending charges discounts allowance overages rates subscriptions expenditure"),
    ("engineer engineers engineering developer developers programmer devops sre",
     "cpu memory ram runtime latency throughput sdk api implementation concurrency "
     "execution quota quotas requests bandwidth cores storage deployment"),
    ("security cybersecurity infosec auditor ciso appsec",
     "security isolation vulnerabilities vulnerability sandbox sandboxing threats "
     "audit authentication encryption compliance risks risk permissions exploits "
     "access controls mitigation attacks cve malware authorization"),
    ("business owner founder entrepreneur executive ceo",
     "scalability scaling costs features growth support sla availability reliability "
     "integration integrations enterprise revenue roi"),
)
ROLE_TERMS = tuple((set(names.split()), set(evidence.split()))
                   for names, evidence in ROLE_PROFILES)
ROLE_STOPWORDS = set(
    "a an the and or of for in on at to from with as by i am my we our is are "
    "who that work working need needs looking interested".split()
)


def role_terms(role, query_terms):
    description = words(normalize(role or ""))
    # Literal role words work even when no specialist profile applies.
    direct = description - ROLE_STOPWORDS - query_terms
    related = set()
    for names, evidence in ROLE_TERMS:
        if description & (names | evidence):
            related.update(evidence)
    # A repeated query term alone cannot establish audience-specific relevance.
    return direct, related - query_terms


# Broader topic terms can describe the same audience in a page heading.
ROLE_TOPICS = {
    "event": {"festival", "concert", "conference", "convention", "exhibition"},
    "education": {"teaching", "school", "classroom"},
    "healthcare": {"medical", "clinical", "hospital"},
    "emergency": {"disaster", "crisis", "rescue"},
}


def word_forms(terms):
    forms = set(terms)
    for term in terms:
        if len(term) > 4 and term.endswith("ies"):
            forms.add(term[:-3] + "y")
        elif len(term) > 3 and term.endswith("s") and not term.endswith(("ss", "us", "is")):
            forms.add(term[:-1])
    return forms


def role_strength(profile, fields, tokens, signals, path, query_terms):
    direct, related = profile
    if any(signals[k] for k in ("stale", "legacy", "preview", "prerelease",
                                "wrong_document", "wrong_period", "mismatch",
                                "copied", "stuffing", "language_mismatch")):
        return 0
    title = words(fields[0])
    heading = word_forms(title | words(unquote(path).casefold().replace("_", " ")))
    query = word_forms(query_terms)
    audience = word_forms(direct) - query
    audience |= {topic for topic, members in ROLE_TOPICS.items()
                 if members & audience and topic not in query}
    subject = query_terms - ROLE_STOPWORDS - {"what", "which", "when", "where", "how", "why", "who"}
    evidence = word_forms(tokens)
    # A path can identify the audience, but the page text must support the query.
    if (subject and audience & heading
            and all(word_forms({term}) & evidence for term in subject)):
        # Two role units (0.24 by default), below the authority signal (0.38).
        return 2.0
    matching = (direct | related) & evidence
    hits = matching | (audience & heading)
    if not hits or not signals["coverage"]:
        return 0
    # Distinct evidence beats repetitions. Give explicit needs and headings priority.
    strength = (0.30 * min(len(hits), 3)
                + 0.25 * bool(hits & heading)
                + 0.25 * bool(hits & direct))
    primary = signals["authority"] or signals["primary"] or signals["documentation"]
    # Allow a clear literal match to separate otherwise similar pages.
    # Inferred profile terms alone retain the lower non-primary cap.
    literal = hits & direct
    strong_match = len(literal) >= 2 or bool(literal & heading)
    cap = 0.75 if strong_match else 0.35
    return min(1.0 if primary else cap, strength)


def weights():
    overrides = json.loads(os.getenv("FIND_WEIGHTS", "{}"))
    if not isinstance(overrides, dict) or overrides.keys() - DEFAULTS.keys():
        raise ValueError("Invalid weights")
    result = DEFAULTS | overrides
    if not all(math.isfinite(v) for v in result.values()):
        raise ValueError("Invalid weights")
    return result


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).split())


def words(value):
    return set(re.findall(r"\w+", value.casefold()))


MONTHS = {name: n for n, name in enumerate(
    "january february march april may june july august september october november december".split(), 1)}
MONTHS.update({name[:3]: n for name, n in MONTHS.items()})
MONTHS["sept"] = 9
MONTH = "(?:" + "|".join(MONTHS) + r")\.?"
DAY = r"\d{1,2}(?:st|nd|rd|th)?"
DATE_TEXT = rf"(?:\d{{4}}[-/]\d{{1,2}}[-/]\d{{1,2}}|{DAY} {MONTH},? \d{{4}}|{MONTH} {DAY},? \d{{4}}|{MONTH} \d{{4}})"
DATE_PATTERN = re.compile(rf"\b{DATE_TEXT}\b", re.I)


def calendar_day(value, *, month_start=False):
    parts = re.sub(r"(?<=\d)(st|nd|rd|th)\b|[,.]", "", value.casefold())
    fields = re.split(r"[-/ ]+", parts)
    try:
        if len(fields) == 2 and month_start:
            return date(int(fields[1]), MONTHS[fields[0]], 1)
        if len(fields) == 3:
            a, b, c = fields
            if a in MONTHS:
                return date(int(c), MONTHS[a], int(b))
            if b in MONTHS:
                return date(int(c), MONTHS[b], int(a))
            return date(int(a), int(b), int(c))
    except (ValueError, KeyError, OverflowError):
        pass
    return None


def parsed(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if DATE_PATTERN.fullmatch(value):
        return calendar_day(value)
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\d[Tt ]\d\d:\d\d.*", value):
            return datetime.fromisoformat(value).date()
        if re.fullmatch(r"(?:\w{3}, )?\d{1,2} \w{3} \d{4} \d\d:\d\d(?::\d\d)? (?:GMT|UTC|[+-]\d{4})", value):
            return parsedate_to_datetime(value).date()
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def query_date(query):
    query = normalize(query).casefold()
    # Require an applicability phrase so "published on" and "released on" don't match.
    policy = r"polic(?:y|ies)|regulations?|laws?|rules?"
    match = re.search(
        rf"\b(?:as of|in (?:force|effect) on|effective on|(?:{policy}) on)\s+({DATE_TEXT})\b",
        query,
    )
    query = normalize(query).casefold()
    # Require an applicability phrase so "published on" and "released on" don't match.
    policy = r"polic(?:y|ies)|regulations?|laws?|rules?"
    match = re.search(
        rf"\b(?:as of|in (?:force|effect) on|effective on|(?:{policy}) on)\s+({DATE_TEXT})\b",
        query,
    )
    # A balance sheet "as of" date describes the accounts, not publication.
    if (match and match[0].startswith("as of") and FINANCIAL.search(query)
            and not re.search(rf"\b(?:{policy}|in effect|in force)\b", query)):
            and not re.search(rf"\b(?:{policy}|in effect|in force)\b", query)):
        return None
    return calendar_day(match[1], month_start=True) if match else None


def publication(row):
    raw = row.get("published_date") or row.get("date")
    day = parsed(raw)
    if day and not row.get("published_date") and raw in (
        row.get("retrieved_at"), row.get("retrieval_date"), row.get("fetched_at")
    ):
        return None
    return day


def status_on(row, text, cutoff):
    start = parsed(row.get("effective_date"))
    if not start:
        match = re.search(rf"\b(?:effective|in force|takes effect|amended|amendment effective)"
                          rf"(?: from| on| as of)?[: ]+({DATE_TEXT})\b", text)
        if match:
            start = calendar_day(match[1], month_start=True)
    inactive = False
    suspension_end = re.search(rf"\bsuspended until ({DATE_TEXT})\b", text)
    for event in re.finditer(
        rf"\b(superseded|expired|obsolete|suspended|repealed|revoked|reinstated|resumed)"
        rf"(?: (?:effective |as of |from |on |since )?({DATE_TEXT}))?", text
    ):
        if event[1] == "suspended" and suspension_end and event.start() == suspension_end.start():
            resume = calendar_day(suspension_end[1], month_start=True)
            if resume and cutoff >= resume:
                continue
        if text[:event.start()].endswith(("not ", "never ")):
            continue
        when = calendar_day(event[2], month_start=True) if event[2] else None
        if when and when > cutoff:
            continue
        inactive = event[1] not in {"reinstated", "resumed"}
    for field in ("superseded_on", "repealed_on", "suspended_from"):
        changed = parsed(row.get(field))
        if changed and changed <= cutoff:
            inactive = True
    until = parsed(row.get("suspended_until"))
    if until and cutoff > until:
        inactive = False
    return start, inactive


def listing(key):
    path = key[3].lower().rstrip("/")
    return bool(re.search(r"/(?:search|search-results|listing|listings|results)(?:\.\w+)?$", path)
                or (path in {"", "/index.php"} and any(
                    name.lower() in {"q", "s", "search", "query"} for name, _ in key[4])))


def identity(url):
    if not isinstance(url, str) or re.search(r"[\s\\\x00-\x1f]", url):
        return None
    try:
        u = urlsplit(url)
        if (
            u.scheme not in ("http", "https")
            or not u.hostname
            or u.username is not None
        ):
            return None
        params = tuple(
            (k, v)
            for k, v in parse_qsl(u.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k not in ("fbclid", "gclid")
        )
        return u.scheme, u.hostname, u.port, u.path or "/", params
    except ValueError:
        return None


VERSION = re.compile(r"\b(?:v(?:ersion)?\s*(\d+(?:\.\d+)*)|(\d+(?:\.\d+)+))\b")
YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
DOCS = {"docs", "documentation", "manual", "reference", "howto"}
ANNUAL = re.compile(r"\b(?:annual report|10[- ]?k)\b")
FINANCIAL = re.compile(
    r"\b(?:annual reports?|quarterly reports?|(?:10[- ]?[kq]|20[- ]?f|8[- ]?k)|"
    r"fiscal year|fy\s*\d{4}|balance sheets?|financial (?:statements?|reports?|filings?)|"
    r"sec filings?|income statements?|cash flows?)\b"
)
PLAN = re.compile(
    r"\b(?:(?:investment|pension|savings|retirement|benefit) plan|11-k)\b"
)
GENERIC = DOCS | set(
    "the and for with from of in on official current latest annual report pricing map guide investor investors".split()
)


def versions(text):
    return {a or b for a, b in VERSION.findall(text)}


RELEASE_NUMBER = re.compile(r"(?<![\w.])v?(\d{1,4})\.(\d{1,4})(?:\.(\d{1,5}))?(?!\.\d|\d)")
RELEASE_PRE = re.compile(
    r"\b(?:preview|alpha|beta|nightly|canary|rc|pre[- ]?release|release candidate)s?\d*\b"
    r"|\d[._-]?(?:preview|alpha|beta|rc|dev|pre|a|b)\d*\b")


def software_release(query):
    q = normalize(query).casefold()
    if ANNUAL.search(q) or FINANCIAL.search(q) or re.search(
        r"\b(?:press release|film|movie|album|television|tv series)\b", q
    ):
        return False
    return bool(re.search(
        r"\b(?:lts|long[- ]term support|changelog|release notes?|stable releases?|"
        r"software releases?|release candidates?|release history|release announcements?|"
        r"(?:initial|first|latest|newest) (?:stable )?(?:releases?|feature series)|"
        r"(?:newest|latest) (?:[\w.-]+ ){0,4}(?:release|version) series)\b", q)
        or (re.search(r"\b(?:releases?|released|versions?|series)\b", q)
            and re.search(r"\b(?:stable|patch|major|as of|feature series|v?\d+\.x)\b", q))
        or (release_numbers(q) and re.search(r"\b(?:released?|releases|newest series)\b", q)))


def release_numbers(text):
    return {tuple(int(n) for n in match.groups() if n is not None)
            for match in RELEASE_NUMBER.finditer(text)}


def release_order(ordered, records, query):
    """Cover distinct versions without displacing the score leader."""
    if len(ordered) < 2:
        return ordered
    explicit = release_numbers(query)
    two = len(explicit) > 1 or bool(re.search(r"\b(?:two|2(?!\.)|both)\b", RELEASE_NUMBER.sub("", query)))
    latest = bool(words(query) & {"newest", "latest", "current", "recent"})
    series = ("series" in query or "initial" in query or "first stable" in query
              or (bool(explicit) and all(len(r) == 2 for r in explicit)))

    def priority(row):
        quality, numbers = records.get(row[4], (0, set()))
        return quality, max(numbers, default=()) if latest else ()

    def version_keys(row):
        quality, numbers = records.get(row[4], (0, set()))
        return {v[:2] if series else v for v in numbers} if quality else set()

    # evidence_order already preserves the best score. A release index may
    # have no version in its title and must not lose its place for that.
    leader = ordered[0]
    rest = sorted(ordered[1:], key=priority, reverse=True)
    if not two:
        return [leader, *rest]
    covered = version_keys(leader)
    selected = [leader]
    for _, group in groupby(rest, key=lambda row: priority(row)[0]):
        # Promote complementary pages only within their source tier.
        deferred = []
        for row in group:
            keys = version_keys(row)
            if len(covered) < 2 and keys - covered:
                selected.append(row)
                covered.update(keys)
            else:
                deferred.append(row)
        selected.extend(deferred)
    return selected


PRE = re.compile(
    r"(?i)\b(?:alpha|beta|nightly|canary|pre[- ]?release|release candidate|dev)\b"
    r"|\d(?:[.-]?(?:a|b|alpha|beta|rc|dev|pre)\d*)\b"
)
ENVIRONMENT = re.compile(r"(?:^|[.-])(?:preview|staging|stage)(?:[.-]|$)")


def doc_release(row, key):
    title = (row.get("title") or "").casefold()
    if title == row["url"].casefold():
        title = ""
    path = key[3].casefold()
    labels = versions(title) or versions(path)
    if len(labels) != 1:
        return ()
    value = next(iter(labels))
    return tuple(int(part) for part in value.split(".")) if len(value) <= 32 else ()


def preview(key):
    return bool(
        ENVIRONMENT.search(key[1])
        or re.match(r"^/(?:preview|staging)(?:/|$)", key[3], re.I)
    )


def unstable(row, key):
    return bool(PRE.search((row.get("title") or "") + " " + key[3]))


def early_publication(evidence, published, year):
    # A calendar-year report cannot be complete before that year closes.
    # Do not impose a calendar year on an explicitly different fiscal period.
    if re.search(
        r"\b(?:fiscal year|fy\s*\d{4}|year ended|period of report)\b", evidence
    ):
        return False
    match = re.search(
        r"\bpublished(?: on)?\s*:?\s*(?:(\d{4})-\d\d-\d\d|"
        r"[a-z]{3,9} \d{1,2}(?:st|nd|rd|th)?,? (\d{4}))\b",
        evidence,
    )
    if match:
        return int(match[1] or match[2]) <= year
    return bool(published and published.year <= year)


def reporting_year(row, title, evidence):
    evidence = re.sub(r"https?://\S+|\S+\.(?:pdf|html?|xlsx?|docx?)\b", " ", evidence)
    if re.search(r"\.(?:pdf|html?|xlsx?|docx?)(?:[?#].*)?$", title):
        title = ""
    # A filing timestamp does not establish the underlying accounting period.
    for field in ("reporting_year", "period_end", "fiscal_year"):
        match = YEAR.search(str(row.get(field, "")))
        if match:
            return match[0]
    for field in (evidence, title):
        match = re.search(
            r"\b(?:fy\s*|(?:fiscal year|year ended|period of report)\D{0,20}(?:\d{1,2},? )?)((?:19|20)\d{2})\b",
            field,
        )
        if match:
            return match[1]
    for field in (evidence, title):
        match = re.search(
            r"\b((?:19|20)\d{2})\s+annual report\b|\bannual report (?:for )?((?:19|20)\d{2})\b",
            field,
        )
        if match:
            return match[1] or match[2]
    return None


def measurement_strength(text):
    # A topic label alone is not evidence of work performed.
    observed = bool(re.search(
        r"\b(?:measured|benchmarked|we tested|i tested|we recorded|our tests showed)\b", text))
    method = bool(re.search(
        r"\b(?:methodology|test setup|test rig|test conditions|reproduction steps|"
        r"raw data|test configuration|\d+ (?:runs|trials|samples|iterations))\b", text))
    metric = bool(re.search(
        r"\b\d+(?:\.\d+)?\s*(?:ms|ns|seconds?|fps|mb/s|gb/s|watts?|mhz|ghz|requests/s)\b", text))
    if (observed and method) or (metric and (observed or method)):
        return 1.0
    if method and re.search(r"\bdatasets?\b", text):
        return 0.5
    if observed and re.search(r"\b(?:latency|throughput|runtime|speed|power|memory)\b", text):
        return 0.5
    return 0.0


def promotional(text):
    if re.search(r"\b(?:republished from|syndicated from|reprinted from|sponsored (?:post|by|content))\b", text):
        return True
    pitches = re.findall(
        r"\b(?:buy now|shop now|check (?:the )?price|limited time|best deal|"
        r"click here|our top pick|use (?:our )?code|order now)\b", text)
    disclosure = re.search(r"\b(?:affiliate links?|earn (?:a )?commissions?)\b", text)
    return len(pitches) >= 2 or bool(disclosure and pitches)


def fingerprint(host, fields):
    # Ignore short boilerplate. Keep changed numbers and negations distinct.
    tokens = re.findall(r"\w+", " ".join(fields))
    if len(tokens) < 12:
        return None
    facts = tuple(
        t
        for t in tokens
        if any(c.isdigit() for c in t)
        or t in {"no", "not", "never", "without", "except", "only"}
    )
    return host.removeprefix("www."), facts, set(zip(tokens, tokens[1:], tokens[2:]))


def duplicate(mark, kept):
    if mark is None:
        return False
    host, facts, grams = mark
    return any(
        host == h and facts == f and len(grams & g) >= 0.8 * len(grams | g)
        for h, f, g in kept
    )


# Only infer a locale where the script is reasonably predictable.
# Ambiguous or absent signals are neutral, never exclusion criteria.
SCRIPT_CODES = {
    script: codes.split()
    for script, codes in {
        "LATIN": "en fr de es pt it nl sv da fi no pl tr vi id ms ro cs hu",
        "GURMUKHI": "pa", "BENGALI": "bn as", "DEVANAGARI": "hi mr ne",
        "TAMIL": "ta", "TELUGU": "te", "GUJARATI": "gu", "KANNADA": "kn",
        "MALAYALAM": "ml", "THAI": "th", "GREEK": "el", "HEBREW": "he",
        "ARABIC": "ar fa ur", "CYRILLIC": "ru uk bg be mk",
        "CJK": "zh ja", "HIRAGANA": "ja", "KATAKANA": "ja", "HANGUL": "ko",
    }.items()
}
KNOWN_CODES = {code for codes in SCRIPT_CODES.values() for code in codes}


def dominant_script(text):
    counts = Counter(unicodedata.name(c, "").split(" ", 1)[0]
                     for c in text[:600] if c.isalpha())
    if counts:
        script, n = counts.most_common(1)[0]
        if script in SCRIPT_CODES and n >= 3 and n > sum(counts.values()) / 2:
            return script
    return None


def locale_hint(key):
    host, path = key[1], key[3].casefold()
    hints = [value.lower() for name, value in key[4] if name.lower() in {"lang", "locale", "language"}]
    hints.append(path.strip("/").split("/", 1)[0])
    if host.count(".") >= 2:
        hints.append(host.split(".")[0])
    for hint in hints:
        code = re.split("[-_]", hint)[0]
        if code in KNOWN_CODES and re.fullmatch(r"[a-z]{2}(?:[-_][a-z]{2,4}){0,2}", hint):
            return code
    return None


def language_mismatch(script, key, fields):
    if not script:
        return 0
    code = locale_hint(key)
    if code and code not in SCRIPT_CODES[script]:
        return 1
    # A translated title may retain Latin product names and code examples.
    samples = [dominant_script(field) for field in fields]
    return sum(bool(sample and not set(SCRIPT_CODES[script]).intersection(SCRIPT_CODES[sample]))
               for sample in samples) / 2


def history_intent(terms):
    return bool(terms & {"history", "historical", "biography", "born", "designed",
                         "invented", "founded", "architect", "designer"})


def public_identity(key, title):
    # Comparison only. Return the original provider URL, including signatures.
    params = key[4]
    if not title or any(k.lower() in {"signature", "sig", "token", "expires"}
                        or k.lower().endswith("-signature") for k, _ in params):
        return key
    retained = tuple((k, v) for k, v in params if k.lower() not in {"hl", "pubdate", "pstoreid", "refer"})
    return (*key[:4], retained)


def public_evidence(history, release, text, title, path, context, tokens):
    if history:
        institutional = context & {"museum", "archives", "archive", "library", "heritage",
                                   "edu", "gov", "ac", "encyclopedia", "wiki", "university"}
        reference = tokens & {"encyclopedia", "archive", "archives", "museum", "biography",
                              "university", "historical", "heritage", "library"}
        social = bool(re.search(r"/(?:reels?|shorts|posts|status|groups|watch|videos?|@[^/]+)(?:/|$)", path)
                      or re.search(r"\b(?:likes|followers|shares|comments|subscribe|repost)\b", text))
        return bool(institutional or reference), social
    if release:
        notes = bool(re.search(r"release[ -]?notes?|changelog|what.s new", title)
                     or re.search(r"release[-_]?notes|changelog|whatsnew", path))
        return notes, bool(PRE.search(title + " " + path))
    return False, False


REPORTER = re.compile(
    r"\b\d{1,4}\s+(?:U\.?\s*S\.?|S\.?\s*Ct\.?|F\.?(?:\s*Supp\.?)?(?:\s*[234](?:d|th))?|"
    r"[A-Z]{1,3}\.\s*(?:2d|3d)|SCC|SCR)\s+\d{1,6}\b|"
    r"\[\d{4}\]\s+[A-Z]{2,10}\s+\d+\b", re.I)
PARTY_WORD = r"(?:[A-Z][\w'’\-]*|of|the|and|for)"
CASE_NAME = re.compile(
    rf"\b[A-Z][\w'’\-]*(?: {PARTY_WORD}){{0,7}} (?:v|vs)\. "
    rf"[A-Z][\w'’\-]*(?: {PARTY_WORD}){{0,7}}\b")


def legal_request(query):
    """Preserve supplied spelling and reporter punctuation for provider searches."""
    text = normalize(query)
    citation = REPORTER.search(text)
    case = CASE_NAME.search(text)
    if not (citation or case or re.search(
        r"\b(?:v(?:s)?\.\s+\w|court (?:held|holds|opinion|ruling|decision|judgment)|"
        r"majority opinion|opinion of the court|backs the claim|legal judge?ments?)\b", text, re.I
    )):
        return None
    caption = case[0] if case else ""
    caption = re.sub(r"^(?:In|Did|Does|What|Which|According to|Under|For|The case of) ", "", caption)
    caption = re.sub(r" (?:and|for|the|of)$", "", caption)
    return caption, citation[0] if citation else ""


def opinion_evidence(request, fields, host, path, terms):
    caption, citation = request
    title, snippet = fields
    text = title + " " + snippet
    decoded = unquote(path).casefold()
    slug = re.sub(r"[/_.-]+", " ", decoded)
    labels = title + " " + slug
    secondary = re.search(
        r"\b(?:case brief|study (?:guide|notes|article)|case study|summary|summaries|commentary|"
        r"encyclop(?:a?edia|edic)|\w*pedia|wiki\w*|dictionary|glossary|study guides?|"
        r"analysis|explained|lesson|quiz|flashcards|blog|op ed)\b", labels)
    if secondary or re.search(r"\b(?:this (?:article|study|guide)|we (?:analyze|summarize))\b", snippet[:180]):
        return "commentary"

    def compact(value):
        return re.sub(r"[\s.]", "", value.casefold())

    # A reporter reference in prose may just be a quotation. Prefer identifiers
    # attached to the document itself, including reporter/volume/page paths.
    titles = {compact(m[0]) for m in REPORTER.finditer(title)}
    citations = titles | {compact(m[0]) for m in REPORTER.finditer(snippet)}
    paths = {compact(m[0]) for m in REPORTER.finditer(slug)}
    pair = re.search(r"\b(\d{1,4})\s+(.+?)\s+(\d{1,6})$", citation)
    if pair:
        volume, reporter, page = pair.groups()
        if re.search(rf"(?<!\d){volume}[/_.-]+(?:{re.escape(compact(reporter))}[/_.-]+)?{page}(?!\d)", decoded):
            paths.add(compact(citation))
    elif not citation and re.search(r"/[a-z]{1,6}/\d{1,4}/\d{1,6}(?:/|$)", decoded):
        paths.add("reporter path")
    identifiers = titles | paths
    if citation and identifiers and compact(citation) not in identifiers:
        return None
    cited = bool(citation and compact(citation) in (citations | paths))
    named = bool(caption and any(compact(caption) in compact(field) for field in (*fields, slug)))
    if citation and citations and not cited:
        return None
    if caption or citation:
        if not (named or cited):
            return None
    elif not (terms - GENERIC - {"court", "held", "backs", "claim", "what", "which"}) & words(text):
        return None
    if paths and (named or cited):
        return "citation path"
    if titles and (named or cited):
        return "cited opinion"
    if re.search(r"\b(?:opinions?|judgments?|judgements?|full text|slip opinion)\b", labels):
        return "opinion"
    judicial = re.search(
        r"\b(?:opinion of the court|delivered the opinion|majority opinion|"
        r"we hold that|it is so ordered|judgment of the court)\b", text)
    court = re.search(r"\b(?:supreme court|court of appeals|district court|high court|"
                      r"court of justice|judiciary)\b", text) or "court" in host
    record = re.search(r"\b(?:opinions?|judgments?|judgements?|caselaw|cases|"
                       r"full text|slip opinion|decisions?)\b", labels)
    dated = re.search(r"\b(?:decided|delivered|filed|pronounced)\b.{0,45}\b\d{4}\b", text)
    if (judicial and (court or record or citations or dated or named)) or (
        record and (court or citations or dated) and (named or cited or court)
    ) or (named and citations and court):
        return "possible opinion"
    return None


def question_parts(query):
    """Separate explicit questions, leaving pronoun references for name resolution."""
    parts = re.split(r"(?i)\s+and\s+(?=(?:who|what|when|where|which|how)\b)", query, maxsplit=1)
    if len(parts) != 2 or parts[0].count('"') % 2 or not re.search(r"(?i)\b(?:who|what|when|where|which|how)\b", parts[0]):
        return ()
    if re.search(r"(?i)\b(?:he|she|it|they|that|this|their|his|her|its|them|those|these|the person)\b", parts[1]):
        return ()
    return tuple(part.strip(" ,?") for part in parts)


def evidence_needs(query):
    """Only diversify questions with distinct, recognizable evidence needs."""
    if ANNUAL.search(query):
        return {}
    patterns = {
        "release": r"\b(?:latest|stable|current)\b",
        "notes": r"\b(?:release[ -]notes?|changelog|what.s new)\b",
        "creator": r"\b(?:designed|designer|architect|invented|inventor|founded|created|written)\b",
        "birth": r"\b(?:born|birth|biography)\b",
        "event": r"\b(?:opened|opening|inaugurated|established|completed|launched)\b",
        "cost": r"\b(?:billing|pricing|costs?|fees)\b",
        "limits": r"\b(?:limits|quotas|memory|cpu)\b",
        "security": r"\b(?:isolation|vulnerabilities|security|encryption)\b",
    }
    needs = {name: pattern for name, pattern in patterns.items() if re.search(pattern, query)}
    if "notes" not in needs:
        needs.pop("release", None)
    return needs if len(needs) > 1 else {}


def evidence_order(ranked, coverage):
    ordered = sorted(ranked, key=lambda row: (listing(row[1]), -row[0]))
    if not ordered or not coverage:
        return ordered
    # Keep the best result. Only promote a source that adds missing evidence.
    selected = [ordered.pop(0)]
    covered = set(coverage.get(selected[0][4], ()))
    while ordered and len(selected) < 5:
        pos = next((i for i, row in enumerate(ordered)
                    if coverage.get(row[4], set()) - covered), None)
        if pos is None:
            break
        selected.append(ordered.pop(pos))
        covered.update(coverage[selected[-1][4]])
    return selected + ordered


def rank(rows, query, role=None, days=None, today=None, *, trace=None, public=False):
    today = today or date.today()
    w = weights()
    q = normalize(query).casefold()
    terms = words(q)
    legal = legal_request(query)
    software = not legal and software_release(q)
    release_records = {}
    if software:
        wanted = release_numbers(q)
        branch_query = re.search(r"\bv?(\d{1,4})\.x\b", q)
        initial = bool(re.search(r"\b(?:initial|first)\b", q))
        lts = bool(re.search(r"\b(?:lts|long[- ]term support)\b", q))
        product = terms - GENERIC - ROLE_STOPWORDS - set(
            "which when what how two first initial newest latest series version versions stable "
            "release releases released announcement announcements history dates date as feature "
            "major minor patch software notes lts long term support previous most recent "
            "list announced available published issued both many years days".split())
        product = {t for t in product if len(t) > 1 and t.isalpha() and t not in MONTHS}
    opinion_priority = {}
    needs = evidence_needs(q) if public and not legal else {}
    parts = ()
    if public and not (role or legal or software or ANNUAL.search(q)):
        parts = question_parts(query)
        if not parts and re.search(r"\bnamed (?:after|for|in honou?r of)\b", q) and terms & {"born", "birth"}:
            needs = {"namesake": r"\bnamed (?:after|for|in honou?r of)\b",
                     "birth": r"\b(?:born|birth|biography)\b"}
    parts = ()
    if public and not (role or legal or software or ANNUAL.search(q)):
        parts = question_parts(query)
        if not parts and re.search(r"\bnamed (?:after|for|in honou?r of)\b", q) and terms & {"born", "birth"}:
            needs = {"namesake": r"\bnamed (?:after|for|in honou?r of)\b",
                     "birth": r"\b(?:born|birth|biography)\b"}
    coverage = {}
    history = public and not software and history_intent(terms) and not ANNUAL.search(q)
    release_query = public and "release" in terms and bool(terms & {"notes", "stable", "latest"})
    query_script = dominant_script(q)
    phrases = re.findall(r'"([^"]+)"', q) or [q]
    audience = role_terms(role, terms)
    # Scale against the maximum positive contribution, preserving score order.
    ceiling = max(1.0, sum(max(0, value) for value in w.values()))
    target = query_date(q)
    cutoff = target or today
    requested = versions(q)
    year = YEAR.search(re.sub(r"\bfy(?=\d{4}\b)", "", q)) if not target else None
    annual = bool(ANNUAL.search(q))
    doc_query = bool(terms & DOCS)
    subjects = {t for t in terms - GENERIC if t.isalpha() and len(t) >= 3}
    ranked = []
    authoritative = set()
    role_gains = {}
    snippets = {}
    # Mirrors participate in the same release comparison.
    newest = ()
    newest_local = ()
    compare_docs = doc_query and not software and not requested and not year and not target
    if compare_docs:
        rows = list(rows)
        for row in rows:
            key = identity(row.get("url"))
            if not key or listing(key) or preview(key) or unstable(row, key):
                continue
            title_words = words(row.get("title") or "")
            if subjects and not subjects & (title_words | words(key[1])):
                continue
            pub = publication(row)
            if (pub and pub > min(today, cutoff)) or (days and (not pub or (today - pub).days > days)):
                continue
            release = doc_release(row, key)
            newest = max(newest, release)
            if query_script and not language_mismatch(query_script, key, (row.get("title") or "", "")):
                newest_local = max(newest_local, release)
    effective_dates = {}
    doc_groups = {}
    variants = {}
    for index, row in enumerate(rows):
        if trace is not None:
            trace[index] = {"status": "invalid URL"}
        key = identity(row.get("url"))
        if not key:
            continue
        title = row.get("title") or row["url"]
        evidence = (
            row.get("content") or row.get("snippet") or row.get("description") or ""
        )
        # A fallback URL is display metadata. Never match phrases across fields.
        fields = (
            normalize(title).casefold() if title != row["url"] else "",
            normalize(evidence).casefold(),
        )
        text = " ".join(fields)
        tokens = words(text)
        published = publication(row)
        start, inactive = status_on(row, text, cutoff)
        end = parsed(row.get("expires") or row.get("effective_until"))
        if trace is not None:
            trace[index]["status"] = "outside date window"
        if published and published > today:
            continue
        if target and ((published and published > target) or (start and start > target) or (end and end < target)):
            continue
        if days and (not published or (today - published).days > days):
            continue
        if not target:
            inactive = inactive or bool((start and start > today) or (end and end < today))
        age = max(0, (cutoff - (start or published or cutoff)).days)
        host, path = key[1], key[3].casefold()
        labels = host.split(".")
        # Ignore arbitrary leading subdomains and public suffix-like labels.
        idx = (
            -3
            if len(labels) >= 3 and len(labels[-1]) == 2 and len(labels[-2]) <= 3
            else -2
        )
        site = labels[idx] if len(labels) >= abs(idx) else ""
        context = words(path) | set(labels[:-1])
        intent = terms - {site} - GENERIC
        specific = (
            bool(intent & tokens)
            if intent
            else bool(
                (annual and ANNUAL.search(text))
                or (doc_query and DOCS & tokens)
                or (terms & tokens & {"pricing", "map", "guide"})
            )
        )
        topical = specific and bool(subjects & tokens)
        named = site in subjects and topical
        if annual and not (subjects & tokens):
            named = False
        docs = bool(context & DOCS)
        investor = bool(context & {"investor", "investors", "ir", "financials"})
        found = versions(fields[0]) or versions(path)
        if not found and (requested or doc_query):
            found = versions(fields[1][:120])
        matched = any(v == r or v.startswith(r + ".") for v in found for r in requested)
        period = reporting_year(row, *fields) if annual else None
        heading = fields[0] or fields[1][:120]
        wrong_type = annual and bool(PLAN.search(q)) != bool(PLAN.search(heading))
        if annual and re.search(
            r"\b(?:quarterly report|10-q|proxy statement)\b", heading
        ):
            wrong_type = True
        years = (
            {period} if period else (set() if annual else set(YEAR.findall(fields[0])))
        )
        repeated = len(terms) >= 2 and (
            fields[0].count(q) >= 2 or fields[1].count(q) >= 4
        )
        legacy = bool(
            tokens & {"archived", "obsolete", "legacy", "deprecated"}
            or re.search(r"\bend[- ]of[- ]life\b", text)
        )
        release = doc_release(row, key) if compare_docs else ()
        # A rolling major/minor branch can refer to the latest patch.
        branch = re.search(r"/v?(\d{1,3})(?:/|$)", path)
        if compare_docs and not release and branch:
            release = (int(branch[1]),)
        # A translated rolling branch may be one minor ahead of the newest
        # available local manual. Do not classify that adjacent branch as obsolete.
        reference = newest
        if (len(newest_local) >= 2 and len(newest) >= 2
                and newest_local[0] == newest[0]
                and newest[1] - newest_local[1] <= 1
                and not language_mismatch(query_script, key, fields)):
            reference = newest_local
        older = bool(release and release < reference[:len(release)])
        premature = bool(
            annual and year and early_publication(fields[1], published, int(year[0]))
        )
        if premature and period == year[0]:
            years = set()
        commercial = promotional(text)
        measurement = measurement_strength(text) if topical and not annual else 0
        independent = bool(terms & {"independent", "benchmark", "measurements", "review"})
        research = independent or bool(terms & {
            "benchmarks", "performance", "latency", "throughput", "methodology",
            "experiments", "research", "measurement", "tests",
        })

        signals = dict(
            language_mismatch=language_mismatch(query_script, key, fields),
            provider=min(1, max(0, float(row.get("score") or 0))),
            coverage=len(terms & tokens) / max(1, len(terms)),
            exact=all(
                any(
                    re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", field)
                    for field in fields
                )
                for p in phrases
            ),
            role=0,
            primary=measurement if not commercial else 0,
            independent_evidence=measurement if research and not commercial else 0,
            authority=named and not independent and not wrong_type and not repeated,
            documentation=topical
            and ((docs and doc_query) or (annual and investor and not wrong_type)),
            preview=preview(key),
            prerelease=compare_docs and unstable(row, key),
            legacy=compare_docs and (legacy or older),
            document=annual and bool(ANNUAL.search(text)) and not wrong_type,
            wrong_document=wrong_type,
            period=bool(year and year[0] in years),
            wrong_period=premature or bool(year and years and year[0] not in years),
            stuffing=repeated,
            copied=commercial,
            stale=inactive,
            recent=1 / (1 + age / 365) if (start or published) else 0,
            version=matched,
            mismatch=bool(requested and found and not matched),
        )
        if topical and (history or release_query):
            evidence_match, weak = public_evidence(
                history, release_query, text, fields[0], path, context, tokens)
            if evidence_match:
                signals["document"] = True
            if weak:
                signals["preview" if release_query else "copied"] = True
        if software and not listing(key):
            labels = fields[0] + " " + unquote(path).casefold()
            numbers = release_numbers(fields[0]) or release_numbers(path)
            # A dated announcement can lack publication metadata. Do not
            # infer its publication date from the retrieval time.
            announced = re.search(
                rf"\b(?:released|announced|available)(?: on)?[: ]+({DATE_TEXT})\b", text)
            if len(numbers) == 1 and announced and (calendar_day(announced[1]) or cutoff) > cutoff:
                continue
            history_page = bool(re.search(
                r"\b(?:release history|version history|all releases|previous releases|"
                r"releases|changelog|release archive|past releases)\b", labels))
            if not numbers and not history_page:
                numbers = release_numbers(fields[1][:140])
            prerelease = bool(RELEASE_PRE.search(labels) or
                              (not history_page and RELEASE_PRE.search(fields[1][:100])
                               and not release_numbers(fields[0])))
            eligible = {v for v in numbers
                        if (not branch_query or v[0] == int(branch_query[1]))
                        and (not wanted or any(v[:len(r)] == r for r in wanted))}
            if numbers:
                signals["mismatch"] = not eligible
                signals["version"] = bool(eligible and (wanted or branch_query))
            if initial:
                signals["wrong_document"] = bool(eligible and all(len(v) == 3 and v[2] for v in eligible))
                eligible = {v for v in eligible if len(v) == 3 and v[2] == 0}
            signals["prerelease"] = prerelease
            publisher = bool(product & words(site.replace("-", " ")))
            relevant = publisher or not product or bool(product & tokens)
            announcement = bool(re.search(
                r"\b(?:released|release[ -]?(?:notes?|announcement)?|announcing|"
                r"announcements?|now available|generally available)\b", labels))
            document = history_page or announcement
            supported = not lts or bool(re.search(r"\b(?:lts|long[- ]term support)\b", text))
            if relevant and supported and (document or eligible) and not any(
                signals[k] for k in ("preview", "prerelease", "wrong_document", "mismatch",
                                     "wrong_period", "copied", "stuffing", "language_mismatch")
            ):
                signals["document"] = document
                signals["authority"] = publisher and document
                # Give first-party release records credit at scoring time,
                # even when a release index lists versions only in its body.
                if publisher and document and (history_page or eligible):
                    signals["documentation"] = True
                quality = 3 if publisher and document else 2 if publisher else 1
                if initial and not eligible and not history_page:
                    quality = 0
                release_records[index] = (quality, eligible)
        opinion = opinion_evidence(legal, fields, host, path, terms) if legal and not listing(key) else None
        if opinion == "commentary":
            signals.update(authority=False, primary=0, independent_evidence=0, document=False,
                           wrong_document=True)
        elif opinion == "possible opinion":
            signals["document"] = True
        elif opinion:
            signals.update(document=True, authority=True, primary=opinion != "opinion")
            if not (signals["preview"] or signals["copied"] or signals["language_mismatch"]):
                opinion_priority[index] = {"citation path": 3, "cited opinion": 2, "opinion": 1}[opinion]
            if year and re.search(rf"\b(?:decided|delivered|filed|pronounced)\b.{{0,45}}\b{year[0]}\b", text):
                signals.update(period=True, wrong_period=False)
        if role and not listing(key):
            signals["role"] = role_strength(audience, fields, tokens, signals, path, terms)
            if signals["authority"] and not any(signals[k] for k in (
                "wrong_period", "mismatch", "stale", "legacy", "preview",
                "prerelease", "copied", "language_mismatch"
            )):
                authoritative.add(index)
            elif signals["role"] and not (signals["documentation"] or signals["primary"]):
                role_gains[index] = w["role"] * signals["role"]
        score = sum(w[k] * v for k, v in signals.items())
        if (needs or parts) and score > 0 and not listing(key) and not any(
        if (needs or parts) and score > 0 and not listing(key) and not any(
            signals[k] for k in ("copied", "stale", "legacy", "preview", "language_mismatch",
                                 "stuffing", "wrong_period", "mismatch", "prerelease")
        ):
            entity = row.get("_linked_name")
            linked = bool(entity and entity.casefold() in text)
            anchors = subjects - {"who", "what", "which", "when", "where", "was", "that",
                                  "person", "its", "stable", "release", "notes"}
            anchors = {a for a in anchors if not any(re.search(p, a) for p in needs.values())}
            if parts:
                for number, clause in enumerate(parts):
                    clause_terms = words(clause)
                    subject = clause_terms - ROLE_STOPWORDS - {
                        "who", "what", "when", "where", "which", "how", "did", "was", "were",
                        "designed", "built", "opened", "open", "born", "founded", "created",
                    }
                    if not subject:
                        subject = words(re.findall(r"\w+", clause)[-1])
                    if "when" in clause_terms and not YEAR.search(text):
                        continue
                    if "designed" in clause_terms and not tokens & {"designed", "designer", "architect", "design"}:
                        continue
                    if "open" in clause_terms and not tokens & {"open", "opened", "opening", "inaugurated"}:
                        continue
                    if subject and subject <= tokens:
                        coverage.setdefault(index, set()).add(number)
            elif linked or named or anchors & (tokens | words(host)):
            if parts:
                for number, clause in enumerate(parts):
                    clause_terms = words(clause)
                    subject = clause_terms - ROLE_STOPWORDS - {
                        "who", "what", "when", "where", "which", "how", "did", "was", "were",
                        "designed", "built", "opened", "open", "born", "founded", "created",
                    }
                    if not subject:
                        subject = words(re.findall(r"\w+", clause)[-1])
                    if "when" in clause_terms and not YEAR.search(text):
                        continue
                    if "designed" in clause_terms and not tokens & {"designed", "designer", "architect", "design"}:
                        continue
                    if "open" in clause_terms and not tokens & {"open", "opened", "opening", "inaugurated"}:
                        continue
                    if subject and subject <= tokens:
                        coverage.setdefault(index, set()).add(number)
            elif linked or named or anchors & (tokens | words(host)):
                matches = {k for k, pattern in needs.items() if re.search(pattern, text)}
                if "namesake" in needs and entity and not linked:
                    matches.discard("birth")
                if "namesake" in needs and linked and YEAR.search(text):
                    matches.add("birth")
                if "namesake" in needs and entity and not linked:
                    matches.discard("birth")
                if "namesake" in needs and linked and YEAR.search(text):
                    matches.add("birth")
                if "birth" in matches and not (linked or YEAR.search(text)):
                    matches.discard("birth")
                if "notes" in matches and not re.search(needs["notes"], fields[0] + " " + path):
                    matches.discard("notes")
                if matches:
                    coverage[index] = matches
        if trace is not None:
            trace[index] = dict(status="no relevance", base=score,
                                opinion="cited opinion" if opinion == "citation path" else opinion,
                                opinion_priority=opinion_priority.get(index, 0),
                                locale=locale_hint(key),
                                script_match=bool(query_script and not signals["language_mismatch"]
                                                  and any(dominant_script(f) == query_script for f in fields)),
                                obsolete=bool(legacy or older or signals["stale"] or unstable(row, key)),
                                parts={k: round(w[k] * v, 6) for k, v in signals.items() if v},
                                release=release, newest=newest, ceiling=ceiling)
        if not (signals["coverage"] or signals["provider"] or signals["exact"] or index in opinion_priority):
            continue
        reasons = [
            label
            for k, label in (
                ("exact", "Exact match"),
                ("role", "Role match"),
                ("period", "Requested year"),
                ("version", "Requested version"),
                ("stale", "Check status"),
                ("copied", "Commercial or copied"),
            )
            if signals[k]
        ]
        why = ". ".join(reasons + [evidence or title])[:300]
        if listing(key):
            score = min(0, score)
        result = dict(
            url=row["url"],
            title=title,
            date=published.isoformat() if published else None,
            trust=round(min(1, max(0, score / ceiling)), 4),
            why=why,
        )
        # Only compare relevant documentation. Keep unidentified languages neutral.
        group = "other"
        if compare_docs and (docs or tokens & DOCS) and (subjects & tokens):
            if any(signals[k] for k in ("legacy", "stale", "prerelease", "preview")):
                group = "outdated_or_preview"
            elif signals["language_mismatch"]:
                group = "translated"
            elif newest and not release and not named and not (context & {"stable", "current"}):
                group = "unverified_version"
            elif query_script and any(dominant_script(f) == query_script for f in fields):
                group = "current_match"
        doc_groups[index] = group
        mark = fingerprint(host, fields)
        if public:
            canonical = public_identity(key, fields[0])
            variants[index] = (canonical, fields[0])
            if any(k.lower() == "refer" for k, _ in key[4]) and canonical != key:
                key = (*key[:4], tuple((k, v) for k, v in key[4] if k.lower() != "refer"))
            if mark and canonical[4]:
                # Separate versions, filters, record IDs and signed URLs.
                mark = ((host, canonical[4]), mark[1], mark[2])
            elif history and mark:
                # Compare syndicated historical passages across hosts.
                mark = ("", mark[1], mark[2])
        if start and not inactive and not listing(key) and signals["coverage"] and not annual and not history:
            effective_dates[index] = start
        ranked.append((score, key, result, mark, index))
        snippet = fingerprint(host, (fields[1][:1200],))
        if snippet and len(snippet[2]) >= 16:
            # Prefer evidence of authorship over provider order. Ties are ambiguous.
            quality = (not signals["copied"], signals["authority"] or signals["documentation"],
                       signals["primary"], score)
            snippets[index] = (snippet, quality)

    # Compare only eligible snippets. Shared wording never removes a URL.
    for i, (score, key, result, mark, index) in enumerate(ranked):
        if index not in snippets:
            continue
        (host, facts, grams), quality = snippets[index]
        if not quality[0]:  # Already demoted for promotional or syndicated content.
            continue
        if any(other != host and facts == other_facts and better > quality
               and len(grams & other_grams) >= .8 * len(grams | other_grams)
               for (other, other_facts, other_grams), better in snippets.values()):
            score += w["shared_snippet"]
            result["trust"] = round(min(1, max(0, score / ceiling)), 4)
            ranked[i] = (score, key, result, mark, index)
            coverage.pop(index, None)
            if trace is not None:
                trace[index]["parts"]["shared_snippet"] = w["shared_snippet"]
                trace[index]["base"] = score

    # Prefer the latest eligible effective version, independent of upload date.
    if effective_dates:
        latest = max(effective_dates.values())
        for i, (score, key, result, mark, index) in enumerate(ranked):
            if effective_dates.get(index) == latest:
                score += w["period"]
                result["trust"] = round(min(1, max(0, score / ceiling)), 4)
                ranked[i] = (score, key, result, mark, index)

    # Audience fit alone must not reverse a stronger, relevant authority.
    if authoritative and role_gains:
        leader = max((score for score, _, _, _, idx in ranked if idx in authoritative),
                     default=0)
        for i, (score, key, result, mark, index) in enumerate(ranked):
            if index in role_gains and score - role_gains[index] < leader <= score and leader > 0:
                score = math.nextafter(leader, -math.inf)
                result["trust"] = round(min(1, max(0, score / ceiling)), 4)
                ranked[i] = (score, key, result, mark, index)

    # Keep current documentation ahead of outdated copies, then prefer the
    # query language among current copies. Never penalize a missing alternative.
    for _, key, _, _, index in ranked:
        if listing(key):
            doc_groups[index] = "listing"
    floor = None
    for group in ("outdated_or_preview", "translated", "current_match"):
        if group == "current_match":
            # An unversioned third-party copy cannot establish currentness.
            for item in ranked:
                if doc_groups[item[4]] == "unverified_version":
                    floor = item[0] if floor is None else max(floor, item[0])
        positions = [i for i, item in enumerate(ranked) if doc_groups[item[4]] == group]
        if not positions:
            continue
        for i in positions:
            base, key, result, mark, index = ranked[i]
            score = base
            if floor is not None and base <= floor:
                # Preserve ordering within the group and stay below the ceiling.
                score = floor + (ceiling - floor) * .01 / (1 + floor - base)
                result["trust"] = round(min(1, max(0, score / ceiling)), 4)
                ranked[i] = (score, key, result, mark, index)
        floor = max(ranked[i][0] for i in positions)
    if trace is not None:
        for score, key, result, _, index in ranked:
            trace[index].update(listing=listing(key), status="not selected", group=doc_groups[index],
                                adjustment=score-trace[index]["base"], score=score,
                                trust=result["trust"])
    seen = set()
    seen_variants = set()
    output = []
    kept = []
    ordered = evidence_order(ranked, coverage)
    if release_records:
        ordered = release_order(ordered, release_records, q)
    if opinion_priority:
        # Stable ordering preserves the relevance score within each evidence tier.
        ordered.sort(key=lambda row: -opinion_priority.get(row[4], 0))
    for _, key, item, mark, index in ordered:
        if len(output) == 10:
            break
        if key in seen or (public and variants[index] in seen_variants) or duplicate(mark, kept):
            if trace is not None:
                trace[index]["status"] = "duplicate"
            continue
        if len(encode(output + [item])) > 65536:
            if trace is not None:
                trace[index]["status"] = "byte limit"
            continue
        seen.add(key)
        if public:
            seen_variants.add(variants[index])
        if mark:
            kept.append(mark)
        output.append(item)
        if trace is not None:
            trace[index]["status"] = f"rank {len(output)}"
    return output


def encode(results):
    return json.dumps(
        {"results": results}, ensure_ascii=False, separators=(",", ":")
    ).encode()
