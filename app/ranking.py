import json
from collections import Counter
import math
import os
import re
import unicodedata
from datetime import date
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, parse_qsl

DEFAULTS = dict(
    provider=0.15,
    coverage=0.32,
    exact=0.10,
    role=0.12,
    primary=0.20,
    copied=-0.22,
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
ROLES = {
    "finance": "pricing cost fees billing budget",
    "engineering": "api sdk implementation runtime latency",
    "security": "audit authentication encryption compliance risks",
}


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


def parsed(value):
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        try:
            return parsedate_to_datetime(value).date()
        except (ValueError, TypeError, OverflowError):
            return None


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
PLAN = re.compile(
    r"\b(?:(?:investment|pension|savings|retirement|benefit) plan|11-k)\b"
)
GENERIC = DOCS | set(
    "the and for with from of in on official current latest annual report pricing map guide investor investors".split()
)


def versions(text):
    return {a or b for a, b in VERSION.findall(text)}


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
    retained = tuple((k, v) for k, v in params if k.lower() not in {"hl", "pubdate", "pstoreid"})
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


def rank(rows, query, role=None, days=None, today=None, *, trace=None, public=False):
    today = today or date.today()
    w = weights()
    q = normalize(query).casefold()
    terms = words(q)
    history = public and history_intent(terms) and not ANNUAL.search(q)
    release_query = public and "release" in terms and bool(terms & {"notes", "stable", "latest"})
    query_script = dominant_script(q)
    phrases = re.findall(r'"([^"]+)"', q) or [q]
    audience = words(role or "")
    for name, hints in ROLES.items():
        if name in audience:
            audience.update(words(hints))
    # A query word alone is not independent evidence of role relevance.
    audience.difference_update(terms)
    # Scale against the maximum positive contribution, preserving score order.
    ceiling = max(1.0, sum(max(0, value) for value in w.values()))
    target = re.search(r"\b(?:as of|on|effective)\s+(\d{4}-\d\d-\d\d)", q)
    cutoff = (parsed(target[1]) if target else None) or today
    requested = versions(q)
    year = YEAR.search(re.sub(r"\bfy(?=\d{4}\b)", "", q)) if not target else None
    annual = bool(ANNUAL.search(q))
    doc_query = bool(terms & DOCS)
    subjects = {t for t in terms - GENERIC if t.isalpha() and len(t) >= 3}
    ranked = []
    # Mirrors participate in the same release comparison.
    newest = ()
    newest_local = ()
    compare_docs = doc_query and not requested and not year and not target
    if compare_docs:
        rows = list(rows)
        for row in rows:
            key = identity(row.get("url"))
            if not key or preview(key) or unstable(row, key):
                continue
            title_words = words(row.get("title") or "")
            if subjects and not subjects & (title_words | words(key[1])):
                continue
            pub = parsed(row.get("published_date") or row.get("date"))
            if pub and (pub > cutoff or (days and (today - pub).days > days)):
                continue
            release = doc_release(row, key)
            newest = max(newest, release)
            if query_script and not language_mismatch(query_script, key, (row.get("title") or "", "")):
                newest_local = max(newest_local, release)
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
        published = parsed(row.get("published_date") or row.get("date"))
        effective = re.search(r"\beffective(?: from| on)?\s+(\d{4}-\d\d-\d\d)", text)
        start = parsed(row.get("effective_date")) or (
            parsed(effective[1]) if effective else None
        )
        end = parsed(row.get("expires"))
        if trace is not None:
            trace[index]["status"] = "outside date window"
        if (start or published or cutoff) > cutoff or (end and end < cutoff):
            continue
        if days and published and (today - published).days > days:
            continue
        age = (cutoff - (start or published or cutoff)).days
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
        measurement = bool(tokens & {"measured", "methodology", "dataset"})
        independent = bool(
            terms & {"independent", "benchmark", "measurements", "review"}
        )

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
            role=bool(audience & tokens),
            primary=measurement and bool(tokens & terms),
            independent_evidence=independent
            and measurement
            and bool(subjects & tokens),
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
            copied=bool(tokens & {"affiliate", "sponsored", "syndicated"}),
            stale=bool(
                tokens & {"superseded", "expired", "obsolete", "suspended", "repealed"}
            )
            and not target,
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
        score = sum(w[k] * v for k, v in signals.items())
        if trace is not None:
            trace[index] = dict(status="no relevance", base=score,
                                locale=locale_hint(key),
                                script_match=bool(query_script and not signals["language_mismatch"]
                                                  and any(dominant_script(f) == query_script for f in fields)),
                                obsolete=bool(legacy or older or signals["stale"] or unstable(row, key)),
                                parts={k: round(w[k] * v, 6) for k, v in signals.items() if v},
                                release=release, newest=newest, ceiling=ceiling)
        if not (signals["coverage"] or signals["provider"] or signals["exact"]):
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
            if mark and canonical[4]:
                # Separate versions, filters, record IDs and signed URLs.
                mark = ((host, canonical[4]), mark[1], mark[2])
            elif history and mark:
                # Compare syndicated historical passages across hosts.
                mark = ("", mark[1], mark[2])
        ranked.append((score, key, result, mark, index))

    # Keep current documentation ahead of outdated copies, then prefer the
    # query language among current copies. Never penalize a missing alternative.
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
        for score, _, result, _, index in ranked:
            trace[index].update(status="not selected", group=doc_groups[index],
                                adjustment=score-trace[index]["base"], score=score,
                                trust=result["trust"])
    seen = set()
    seen_variants = set()
    output = []
    kept = []
    for _, key, item, mark, index in sorted(ranked, key=lambda x: x[0], reverse=True):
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
