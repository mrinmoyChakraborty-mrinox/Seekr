"""Render only the evidence addressed by the selected snapshot slice."""

import re

from bs4 import NavigableString, Tag

from .outline import load_snapshot, visible
from .schemas import OpenRequest, OpenResponse, Warning
from .tables import table_text

MAX_BYTES = 262_144


def ordinal(value):
    return int(value) if re.fullmatch(r"[+-]?[0-9]{1,9}", value) else None


def list_number(item):
    parent = item.parent
    step = -1 if parent.has_attr("reversed") else 1
    siblings = parent.find_all("li", recursive=False)
    number = ordinal(parent.get("start", ""))
    if number is None:
        number = len(siblings) if step == -1 else 1
    for sibling in siblings:
        explicit = ordinal(sibling.get("value", ""))
        if explicit is not None:
            number = explicit
        if sibling is item:
            return number
        number += step


def inline_gap(previous, source):
    if previous is source:
        return " "
    for between in source.previous_elements:
        if between is previous:
            break
        if isinstance(between, Tag) and between.name == "br":
            return "\n"
        if isinstance(between, NavigableString) and not between.strip():
            return "\n" if "\n" in between else " "
    return ""


def section_text(nodes):
    lines = []
    previous_source = previous_block = previous_item = None
    preserve_indent = []
    for node in nodes:
        source = getattr(node, "source_node", node)
        text = visible(node)
        if not text.strip():
            continue
        block = item = None
        if isinstance(source, NavigableString):
            block = source.find_parent(["p", "li", "blockquote", "div", "pre", "dd", "dt"])
            item = source.find_parent("li")
        code = block is not None and block.name == "pre"
        if block is not None and block.name == "blockquote":
            text = re.sub(r"(?<=[\w,)])[ \t]*[\r\n]+[ \t]*(?=[a-z])", " ", text)
        if block is not None and block is previous_block:
            gap = "" if code else inline_gap(previous_source, source)
            if block.name == "blockquote" and gap == "\n":
                gap = " "
            lines[-1] += gap + text
        else:
            if item is not None and item is not previous_item:
                prefix = f"{list_number(item)}. " if item.parent.name == "ol" else "- "
                text = prefix + text.lstrip()
            lines.append(text)
            preserve_indent.append(code)
        previous_source, previous_block, previous_item = source, block, item
    return "\n".join(
        line.rstrip("\n") if code else line.strip()
        for line, code in zip(lines, preserve_indent)
    )


def chart_text(chart):
    lines = []
    associated_tables = {}
    has_values = False
    root = next(reversed(list(chart.parents)), chart)
    elements = [chart, *chart.find_all(True)]
    for element in elements:
        for key in ("aria-label", "alt"):
            if value := element.get(key):
                lines.append(value.strip())
        for key in ("aria-labelledby", "aria-describedby"):
            for ref in element.get(key, "").split():
                target = root.find(id=ref)
                if target is not None:
                    if target.name == "table":
                        if ref not in associated_tables:
                            associated_tables[ref] = target
                    else:
                        lines.append(visible(target))
        label = element.get("data-label") or element.get("aria-label")
        if label and (value := element.get("data-value")):
            lines.append(f"{label}: {value}")
            has_values = True
        if element.name in ("title", "desc", "text", "figcaption", "canvas"):
            lines.append(element.get_text(" ", strip=True))
    if not any(lines):
        lines.append(visible(chart))
    lines.extend(table_text(table) for table in associated_tables.values())
    content = "\n".join(line for line in lines if line)
    has_table_data = any(
        visible(cell).strip()
        for table in [*chart.find_all("table"), *associated_tables.values()]
        for cell in table.find_all("td")
    )
    return content, not (has_values or has_table_data)


def fit_response(response, lines):
    if len(response.model_dump_json().encode("utf-8")) <= MAX_BYTES:
        return response
    response.warnings.append(
        Warning(code="partial", detail="Evidence shortened to fit the response byte limit.")
    )
    low, high = 0, len(lines)
    while low < high:
        middle = (low + high + 1) // 2
        response.content = "\n".join(lines[:middle])
        if len(response.model_dump_json().encode("utf-8")) <= MAX_BYTES:
            low = middle
        else:
            high = middle - 1
    response.content = "\n".join(lines[:low])
    if low == 0 and lines:
        # Slice on Unicode character boundaries and measure the full JSON,
        # including escapes and the partial warning.
        line = lines[0]
        low, high = 0, len(line)
        while low < high:
            middle = (low + high + 1) // 2
            response.content = line[:middle]
            if len(response.model_dump_json().encode("utf-8")) <= MAX_BYTES:
                low = middle
            else:
                high = middle - 1
        response.content = line[:low]
    return response


async def open_page(req: OpenRequest) -> OpenResponse:
    snapshot = await load_snapshot(req)
    parts = snapshot.parts(req.slice_id)
    warnings = snapshot.warnings.copy()
    if not any(piece.statuses for piece in parts):
        warnings = [warning for warning in warnings if warning.code != "outdated"]
    blocks = []
    for piece in parts:
        nodes = snapshot.events[piece.start : piece.stop]
        if piece.info.kind == "table":
            text = table_text(nodes[0])
        elif piece.info.kind == "chart":
            text, partial = chart_text(nodes[0])
            if partial:
                warnings.append(
                    Warning(code="partial", detail="Only the chart's readable evidence is available.")
                )
        else:
            text = section_text(nodes)
        if len(parts) > 1:
            text = f"[{piece.info.title}]\n{text}"
        blocks.append(text)
    content = "\n\n".join(blocks)
    digest = req.slice_id.startswith("digest-")

    response = OpenResponse(
        slice_id=req.slice_id if digest else parts[0].info.slice_id,
        kind="section" if digest else parts[0].info.kind,
        content=content,
        date=snapshot.published_on,
        warnings=warnings,
    )
    return fit_response(response, content.split("\n"))
