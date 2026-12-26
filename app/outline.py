from copy import deepcopy
import asyncio
import hashlib
import hmac
import json
from collections import Counter
from math import log
import re
import secrets
from dataclasses import dataclass

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .access import Access
from .publication import publication_date
from .render import render
from .schemas import Failure, InspectResponse, Slice, Warning

_KEY = secrets.token_bytes(32)
HEADING = re.compile("^h[1-6]$")
ATTACK = re.compile(
    r"ignore (?:all |the )?(?:previous|prior|above) instructions|system prompt|disregard previous",
    re.I,
)
LOGIN = re.compile(
    r"(?:log ?in|sign ?in) (?:is required|to (?:read|view|access|continue|see))", re.I
)


def clean(text):
    return " ".join(text.split())


@dataclass
class Piece:
    info: Slice
    # Half-open interval in the normalized DOM event stream, never returned by /inspect.
    start: int
    stop: int


@dataclass
class Snapshot:
    events: list
    pieces: dict[str, Piece]
    warnings: list[Warning]
    published_on: str | None = None

    def lookup(self, slice_id):
        if slice_id not in self.pieces:
            raise Failure("not_found")
        return self.pieces[slice_id]

    def rank(self, words):
        """Weight matches by rarity across all slices before applying the reply cap."""
        terms = set(words)
        pairs = set(zip(words, words[1:]))
        phrase = " " + " ".join(words) + " "
        frequency = Counter()
        matches = []

        def features(text):
            tokens = re.findall(r"\w+", text.casefold())
            hits = terms.intersection(tokens)
            adjacent = pairs.intersection(zip(tokens, tokens[1:]))
            exact = len(words) > 1 and phrase in " " + " ".join(tokens) + " "
            return hits, adjacent, exact

        for piece in self.pieces.values():
            body = " ".join(visible(x) for x in self.events[piece.start : piece.stop])
            title_hits = features(piece.info.title)
            body_hits = features(body)
            frequency.update(title_hits[0] | body_hits[0])
            matches.append((piece, title_hits, body_hits))

        weights = {
            w: 0.25 + log((len(matches) + 1) / (count + 0.5))
            for w, count in frequency.items()
        }

        def score(features):
            hits, adjacent, exact = features
            total = sum(weights[w] for w in sorted(hits))
            return total * (1 + exact) + sum(
                (weights[a] + weights[b]) / 2 for a, b in sorted(adjacent)
            )

        return [
            piece
            for piece, _, _ in sorted(
                matches,
                key=lambda item: 1.5 * score(item[1]) + score(item[2]),
                reverse=True,
            )
        ]

    def preview(self, query):
        words = re.findall(r"\w+", query.casefold())
        ranked = self.pieces.values()
        if words:
            ranked = self.rank(words)
        items = [p.info for p in ranked]
        warnings = self.warnings.copy()
        reply = InspectResponse(outline=items[:200], warnings=warnings)
        if len(items) > 200 or len(reply.model_dump_json().encode()) > 65536:
            reply.warnings.append(
                Warning(
                    code="partial", detail="Outline shortened to fit response limits."
                )
            )
            while len(reply.model_dump_json().encode()) > 65536:
                reply.outline.pop()
        return reply


def events(node):
    # Keep structured elements whole so their descendants never duplicate prose.
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, Tag):
            if (
                HEADING.match(item.name)
                or item.name in ("table", "svg", "canvas")
                or (item.name == "figure" and not item.find("table"))
                or item.has_attr("data-chart")
            ):
                yield item
            elif item.name == "img" and re.search(
                r"chart|graph|diagram", item.get("alt", ""), re.I
            ):
                yield item
            else:
                stack.extend(reversed(item.contents))
        elif (
            isinstance(item, NavigableString)
            and not isinstance(item, Comment)
            and item.strip()
        ):
            yield item


# Match the existing four-characters-per-token estimate.
LIMIT = 3200


def visible(node):
    if not isinstance(node, Tag):
        return str(node)
    return (
        node.get_text(" ", strip=True) or node.get("aria-label") or node.get("alt", "")
    )


def row_parts(row, budget):
    """Only break a row when it cannot fit on its own. Keep column positions."""
    if len(visible(row)) <= budget:
        yield row
        return
    cells = row.find_all(["td", "th"], recursive=False)
    if not cells or budget <= len(cells):
        yield row
        return
    template = Tag(name="tr", attrs=dict(row.attrs))
    for cell in cells:
        template.append(Tag(name=cell.name, attrs=dict(cell.attrs)))
    width = budget - len(cells)
    for index, cell in enumerate(cells):
        text = cell.get_text(" ", strip=True)
        for offset in range(0, len(text), width):
            fragment = deepcopy(template)
            fragment.contents[index].append(
                NavigableString(text[offset : offset + width])
            )
            yield fragment


def table_parts(table):
    """Keep rows atomic and carry the column labels into each openable range."""
    if len(visible(table)) <= LIMIT:
        yield table
        return
    rows = [r for r in table.find_all("tr") if r.find_parent("table") is table]
    headers = [r for r in rows if r.find_parent("thead")]
    if not headers and rows and rows[0].find("th") and not rows[0].find("td"):
        headers = rows[:1]
    header_ids = {id(r) for r in headers}
    data = [r for r in rows if id(r) not in header_ids]
    if not data:
        yield table
        return
    base = Tag(name="table", attrs=dict(table.attrs))
    if table.caption:
        base.append(deepcopy(table.caption))
    if headers:
        head = Tag(name="thead")
        base.append(head)
        for row in headers:
            head.append(deepcopy(row))
    base.append(Tag(name="tbody"))
    overhead = len(visible(base))
    part = deepcopy(base)
    size = overhead
    for row in (
        piece
        for original in data
        for piece in row_parts(original, LIMIT - overhead - 1)
    ):
        cost = len(visible(row)) + 1
        if size + cost > LIMIT and part.tbody.contents:
            yield part
            part = deepcopy(base)
            size = overhead
        part.tbody.append(deepcopy(row))
        size += cost
    yield part


def normalize(root):
    for node in events(root):
        if isinstance(node, Tag):
            if node.name == "table":
                yield from table_parts(node)
            else:
                yield node
        else:
            # A single paragraph may exceed the budget. Prefer whitespace.
            start = 0
            while len(node) - start > LIMIT:
                end = start + LIMIT
                space = node.rfind(" ", start + LIMIT // 2, end)
                if space >= 0:
                    end = space + 1
                yield NavigableString(node[start:end])
                start = end
            yield NavigableString(node[start:])


NOTE = re.compile(
    r"notice|footnote|endnote|warning|alert|disclaimer|advisory|doc-note|^fn\d*", re.I
)


def strip_chrome(root):
    for box in root.select(
        "nav,footer,[role=navigation],[role=contentinfo],[role=menu],.menu,.navbar"
    ):
        if not box.parent:
            continue
        for child in list(box.contents):
            if isinstance(child, NavigableString) and re.match(
                r"^\s*(?:notice|warning|footnote|important|note)\s*:", child, re.I
            ):
                box.insert_before(child.extract())
        for tag in list(box.find_all(True)):
            if not any(parent is box for parent in tag.parents):
                continue
            markers = [tag.get("id", ""), tag.get("role", ""), *tag.get("class", [])]
            if any(NOTE.search(m) for m in markers) or re.match(
                r"^(?:notice|warning|footnote|important|note)\s*:", visible(tag), re.I
            ):
                box.insert_before(tag.extract())
        box.decompose()
    for icon in root.select("svg,canvas,.icon,[role=presentation]"):
        if not icon.parent:
            continue
        classes = " ".join(icon.get("class", []))
        if re.search(r"\b(icon|logo|decorative)\b", classes, re.I) or (
            icon.name in ("svg", "canvas")
            and not icon.has_attr("data-chart")
            and not icon.find_parent("figure")
            and not icon.find("text")
            and not re.search(
                r"chart|graph|diagram|plot|map", visible(icon) + " " + classes, re.I
            )
            and not icon.find("desc")
            and not icon.get("aria-label")
        ):
            icon.decompose()


def build(html, req, final_url, *, document=False, after_render=False):
    soup = BeautifulSoup(html, "html.parser")
    published_on = None if document else publication_date(soup, final_url)
    title = clean(soup.title.get_text(" ", strip=True)) if soup.title else ""
    root = soup.body or soup
    scripts = soup.find_all("script")
    executable = any(
        script.get("type", "").lower().partition(";")[0].strip()
        in (
            "",
            "module",
            "text/javascript",
            "application/javascript",
            "text/ecmascript",
            "application/ecmascript",
        )
        and (script.get("src") or script.get_text(strip=True))
        for script in scripts
    )
    for tag in root.select(
        "head,script,style,template,noscript,[hidden],[aria-hidden=true],input[type=hidden]"
    ):
        if tag.parent:
            tag.decompose()
    strip_chrome(root)
    main = root.select_one("main,[role=main]") or root.find("article") or root
    password = main.select_one('input[type="password" i]') is not None
    main_text = clean(main.get_text(" ", strip=True))
    gate = LOGIN.search(main_text)
    locked_replies = re.search(
        r"\b(?:sign|log) ?in to (?:view|read|see|access) (?:all |the )?\d+ replies\b",
        main_text,
        re.I,
    )
    for field in root.select('input[type="password" i]'):
        if field.parent:
            (field.find_parent("form") or field).decompose()
    focus = clean(main.get_text(" ", strip=True))
    structured = main.find(["table", "figure", "svg", "canvas"])
    if not document and (password or gate) and not structured:
        evidence = any(
            clean(str(x))
            and not LOGIN.search(str(x))
            and not x.find_parent(
                [
                    "header",
                    "aside",
                    "button",
                    "label",
                    "a",
                    "form",
                    "h1",
                    "h2",
                    "h3",
                    "h4",
                    "h5",
                    "h6",
                ]
            )
            and not re.fullmatch(
                r"(sign ?in|log ?in|password|username|email)[:.]?", clean(str(x)), re.I
            )
            for x in main.find_all(string=True)
            if not isinstance(x, Comment)
        )
        if not evidence or locked_replies:
            return Snapshot(
                [], {}, [Warning(code="login_required", detail="Sign-in required.")]
            )
    # A heading and login link can be the entire server-rendered page.
    # Evaluate the rendered DOM even if JavaScript removed its own script tags.
    placeholder = re.fullmatch(r"(?:loading[\s.\u2026]*)?", focus, re.I)
    empty_mount = main.select_one("#app:empty,#root:empty") and not main.find(
        ["p", "article"]
    )
    sparse = not structured and (len(focus) < 120 or placeholder or empty_mount)
    if (
        not after_render
        and sparse
        and (executable or (scripts and (placeholder or empty_mount)))
    ):
        return None
    text = clean(root.get_text(" ", strip=True))
    warnings = []
    if ATTACK.search(text):
        warnings.append(
            Warning(code="injection", detail="Instruction-like page text detected.")
        )
    # Keep inline emphasis and links with their paragraph when packing sections.
    for paragraph in root.find_all("p"):
        if (
            paragraph.parent
            and not paragraph.find_parent(["table", "figure"])
            and not paragraph.select_one(
                "table,figure,svg,canvas,img,[data-chart],h1,h2,h3,h4,h5,h6"
            )
            and paragraph.find(True)
        ):
            paragraph.replace_with(NavigableString(paragraph.get_text()))
    stream = list(normalize(root))
    snapshot = Snapshot(stream, {}, warnings, published_on)
    scope = (
        hmac.digest(_KEY, req.account.model_dump_json().encode(), "sha256").hex()
        if req.account
        else ""
    )
    # Hash evidence and structure, excluding ephemeral HTML attributes.
    digest = hashlib.sha256(title.encode())
    for node in stream:
        if isinstance(node, Tag):
            record = [
                (
                    tag.name,
                    tag.get("aria-label"),
                    tag.get("alt"),
                    tag.get("rowspan"),
                    tag.get("colspan"),
                )
                if isinstance(tag, Tag)
                else str(tag)
                for tag in [node, *node.descendants]
                if not isinstance(tag, Comment)
                and (isinstance(tag, Tag) or tag.strip())
            ]
        else:
            record = str(node)
        digest.update(json.dumps(record, ensure_ascii=False).encode() + b"\0")
    version = digest.hexdigest()
    prefix = json.dumps([req.url, final_url, scope, version]).encode()
    path = []

    def add(start, stop, kind="section", label=""):
        if stop <= start:
            return
        parts = [name for _, name in path if name]
        if label:
            parts.append(label)
        heading = " › ".join(parts) or title or "Overview"
        if document and not parts and not title:
            heading = clean(visible(stream[start]))[:96] or "Overview"
        if len(heading) > 240:
            heading = heading[:80] + " … " + heading[-150:]
        size = len(" ".join(visible(x) for x in stream[start:stop]))
        uid = hashlib.sha256(prefix + f":{start}:{stop}:{kind}".encode()).hexdigest()[
            :32
        ]
        info = Slice(slice_id=uid, title=heading, kind=kind, tokens=(size + 3) // 4)
        snapshot.pieces[uid] = Piece(info, start, stop)

    def section(start, stop):
        size = 0
        for i in range(start, stop):
            cost = len(visible(stream[i]))
            if size and size + 1 + cost > LIMIT:
                add(start, i)
                start, size = i, 0
            size += cost + bool(size)
        add(start, stop)

    start = 0
    for index, node in enumerate(stream):
        if not isinstance(node, Tag):
            continue
        section(start, index)
        if HEADING.match(node.name):
            level = int(node.name[1])
            while path and path[-1][0] >= level:
                path.pop()
            path.append((level, clean(node.get_text(" ", strip=True))))
            start = index
        else:
            kind = "table" if node.name == "table" else "chart"
            caption = node.find(["caption", "figcaption", "title"])
            label = (
                caption.get_text(" ", strip=True)
                if caption
                else node.get("aria-label") or node.get("alt") or kind.title()
            )
            add(index, index + 1, kind, clean(label))
            start = index + 1
    section(start, len(stream))
    if after_render and sparse:
        warnings.append(
            Warning(
                code="partial",
                detail="JavaScript rendering returned little readable content.",
            )
        )
    elif not stream:
        warnings.append(Warning(code="partial", detail="No readable HTML found."))
    return snapshot


def parse_page(page, req):
    from html import escape

    mime = page.mime.partition(";")[0].strip().lower()
    if mime in ("text/html", "application/xhtml+xml"):
        return build(page.text(), req, page.url)
    markdown = mime in ("text/markdown", "text/x-markdown", "application/markdown")
    if not (
        markdown
        or mime in ("text/plain", "application/json", "text/json")
        or mime.endswith("+json")
    ):
        raise Failure("unsupported")
    # Escape before parsing so source strings cannot become active HTML.
    blocks = []
    for line in page.text().splitlines(keepends=True):
        heading = (
            re.fullmatch(r"(#{1,6})[ \t]+(.+)", line.rstrip("\r\n"))
            if markdown
            else None
        )
        # Numbered headings start at column zero. Indented TOC entries stay prose.
        numbered = mime == "text/plain" and re.fullmatch(
            r"(\d+(?:\.\d+)*)\.?[ \t]+\S.{0,140}",
            line.rstrip("\r\n"),
        )
        if numbered and ("." in numbered[1] or line.startswith(numbered[1] + ".")):
            level = min(6, numbered[1].count(".") + 1)
            blocks.append(f"<h{level}>{escape(clean(line))}</h{level}>")
        elif heading:
            level = len(heading[1])
            blocks.append(f"<h{level}>{escape(heading[2])}</h{level}>")
        else:
            blocks.append("<p>" + escape(line) + "</p>")
    return build("".join(blocks), req, page.url, document=True)


async def load_snapshot(req):
    access = Access(req.url, req.account)
    for attempt in range(2):
        page = await access.get(req.url)
        if page.status in (401, 403):
            if attempt == 0 and await access.login():
                continue
            if page.status == 403:
                raise Failure("blocked")
            return Snapshot(
                [], {}, [Warning(code="login_required", detail="Sign-in required.")]
            )
        snap = await asyncio.to_thread(parse_page, page, req)
        if snap is None:
            try:
                # Reserve time for a usable fallback inside the route deadline.
                async with asyncio.timeout(10):
                    html = await render(page, access)
                if html:
                    snap = await asyncio.to_thread(
                        build, html, req, page.url, after_render=True
                    )
            except Exception:
                snap = None
            if snap is None or any(w.code == "partial" for w in snap.warnings):
                static = await asyncio.to_thread(
                    build, page.text(), req, page.url, after_render=True
                )
                if snap is None:
                    for warning in static.warnings:
                        if warning.code == "partial":
                            warning.detail = "JavaScript content unavailable."
                    snap = static
                elif sum(p.info.tokens for p in static.pieces.values()) > sum(
                    p.info.tokens for p in snap.pieces.values()
                ):
                    snap = static
        if (
            attempt == 0
            and any(w.code == "login_required" for w in snap.warnings)
            and await access.login()
        ):
            continue
        return snap


async def inspect_page(req):
    return (await load_snapshot(req)).preview(req.query)
