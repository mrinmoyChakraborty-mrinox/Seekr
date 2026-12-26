"""Serialize an HTML table as a grid without shifting cells under merged headers."""

from itertools import groupby
from urllib.parse import unquote

from bs4 import Comment, NavigableString, Tag

from .outline import visible


def span(cell, attribute, limit):
    raw = cell.get(attribute, "1").strip()
    if not raw.isascii() or not raw.isdecimal():
        return 1
    # Strip leading zeros before applying the bound, even on malformed huge values.
    digits = raw.lstrip("0")
    if not digits:
        return 0
    return min(int(digits[: len(str(limit)) + 1]), limit)


def cell_text(cell):
    parts = [
        " " if isinstance(node, Tag) else str(node)
        for node in cell.descendants
        if (isinstance(node, Tag) and node.name == "br")
        or (isinstance(node, NavigableString) and not isinstance(node, Comment))
    ]
    return " ".join("".join(parts).split()).replace("\\", "\\\\").replace("|", "\\|")


def table_text(table):
    rows = [row for row in table.find_all("tr") if row.find_parent("table") is table]
    grid = []

    # Row spans stop at the end of their row group. Keep direct table rows
    # together as an implicit group when the parser did not insert a tbody.
    for _, group in groupby(rows, key=lambda row: id(row.parent)):
        group_rows = list(group)
        carried = {}
        for index, row in enumerate(group_rows):
            values = {column: value for column, (value, _) in carried.items()}
            carried = {
                column: (value, remaining - 1)
                for column, (value, remaining) in carried.items()
                if remaining > 1
            }
            column = 0
            for cell in row.find_all(["th", "td"], recursive=False):
                width = span(cell, "colspan", 1000) or 1
                remaining_rows = len(group_rows) - index
                height = span(cell, "rowspan", remaining_rows) or remaining_rows
                while any(slot in values for slot in range(column, column + width)):
                    column += 1
                value = cell_text(cell)
                for slot in range(column, column + width):
                    values[slot] = value
                    if height > 1:
                        carried[slot] = (value, height - 1)
                column += width
            if values:
                grid.append(values)

    width = max((max(row) + 1 for row in grid), default=0)
    lines = [visible(table.caption)] if table.caption else []
    lines.extend(" | ".join(row.get(column, "") for column in range(width)) for row in grid)
    # Render in-table footers with the rows and follow only local note references.
    root = next(reversed(list(table.parents)), table)
    references = table.get("aria-describedby", "").split()
    references.extend(
        unquote(link["href"][1:])
        for link in table.select('a[href^="#"]')
        if link.find_parent("table") is table
    )
    for ref in dict.fromkeys(references):
        target = root.find(id=ref)
        if target is not None and target is not table and table not in target.parents:
            if note := visible(target).strip():
                lines.append(f"Note: {note}")
    return "\n".join(lines) or visible(table)
