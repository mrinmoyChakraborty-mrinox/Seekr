"""Render only the evidence addressed by the selected snapshot slice."""

import re

from bs4 import NavigableString, Tag

from .outline import load_snapshot, visible
from .schemas import OpenRequest, OpenResponse, Warning
from .tables import table_text

MAX_BYTES = 262_144


def section_text(nodes):
    lines = []
    previous_item = None
    for node in nodes:
        source = getattr(node, "source_node", node)
        text = visible(node).strip()
        if not text:
            continue
        item = source.find_parent("li") if isinstance(source, NavigableString) else None
        if item is not None and item is not previous_item:
            parent = item.parent
            if parent.name == "ol":
                start = parent.get("start", "1")
                start = int(start) if re.fullmatch(r"-?\d{1,9}", start) else 1
                position = sum(sibling.name == "li" for sibling in item.previous_siblings if isinstance(sibling, Tag))
                explicit = item.get("value", "")
                number = int(explicit) if re.fullmatch(r"-?\d{1,9}", explicit) else start + position
                text = f"{number}. {text}"
            else:
                text = f"- {text}"
        elif item is not None and lines:
            lines[-1] += " " + text
            continue
        lines.append(text)
        previous_item = item
    return "\n".join(lines)


def chart_text(chart):
    lines = []
    associated_tables = []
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
                        associated_tables.append(table_text(target))
                    else:
                        lines.append(visible(target))
        if element.name in ("title", "desc", "text", "figcaption", "canvas"):
            lines.append(visible(element))
    if not any(lines):
        lines.append(visible(chart))
    lines.extend(associated_tables)
    content = "\n".join(dict.fromkeys(line for line in lines if line))
    image_only = (
        chart.name == "img" or chart.find("img") is not None
    ) and not associated_tables and chart.find(["svg", "canvas", "table"]) is None
    return content, image_only or not content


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
    return response


async def open_page(req: OpenRequest) -> OpenResponse:
    snapshot = await load_snapshot(req)
    piece = snapshot.lookup(req.slice_id)
    nodes = snapshot.events[piece.start : piece.stop]
    warnings = snapshot.warnings.copy()
    if not piece.statuses:
        warnings = [warning for warning in warnings if warning.code != "outdated"]
    if piece.info.kind == "table":
        content = table_text(nodes[0])
    elif piece.info.kind == "chart":
        content, partial = chart_text(nodes[0])
        if partial:
            warnings.append(
                Warning(code="partial", detail="Only the chart's readable evidence is available.")
            )
    else:
        content = section_text(nodes)

    response = OpenResponse(
        slice_id=piece.info.slice_id,
        kind=piece.info.kind,
        content=content,
        date=snapshot.published_on,
        warnings=warnings,
    )
    return fit_response(response, content.split("\n"))
