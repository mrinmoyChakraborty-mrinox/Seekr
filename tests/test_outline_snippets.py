from app.outline import build
from app.schemas import InspectRequest


def test_split_sections_show_what_they_contain():
    query = "right to effective assistance of counsel"
    req = InspectRequest(contract="agent-search/1", url="https://example.org/op", query=query)
    filler = "<p>" + "The agency record was reviewed by the court. " * 60 + "</p>"
    answer = "<p>We hold there is no right to effective assistance of counsel here.</p>"
    outline = build("<h1>Opinion</h1>" + filler * 5 + answer + filler * 5, req, req.url).preview(query).outline
    assert any("effective assistance of counsel" in s.title for s in outline)
    assert all(len(s.title) <= 200 for s in outline)
