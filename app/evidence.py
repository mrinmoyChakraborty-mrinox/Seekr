"""Return the evidence addressed by an ID from the inspect outline."""

from .outline import load_snapshot, visible
from .schemas import OpenRequest, OpenResponse


def table_text(table):
    lines = [visible(table.caption)] if table.caption else []
    for row in table.find_all("tr"):
        if row.find_parent("table") is not table:
            continue
        cells = row.find_all(["th", "td"], recursive=False)
        if cells:
            lines.append(" | ".join(visible(cell) for cell in cells))
    return "\n".join(lines) or visible(table)


async def open_page(req: OpenRequest) -> OpenResponse:
    snapshot = await load_snapshot(req)
    piece = snapshot.lookup(req.slice_id)
    nodes = snapshot.events[piece.start : piece.stop]
    if piece.info.kind == "table":
        content = table_text(nodes[0])
    else:
        content = "\n".join(visible(node).strip() for node in nodes)

    return OpenResponse(
        slice_id=piece.info.slice_id,
        kind=piece.info.kind,
        content=content,
        date=snapshot.published_on,
        warnings=snapshot.warnings,
    )
