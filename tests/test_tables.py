from bs4 import BeautifulSoup

from app.tables import table_text


def render(html):
    return table_text(BeautifulSoup(html, "html.parser").table)


def test_layout_wrapper_keeps_nested_data_tables_independent():
    html = """
    <table role="presentation"><tr><td>
      <table><tr><th>Country</th><th>Gold</th><th>Silver</th></tr>
      <tr><td><img alt="Flag of">Country A</td><td>4</td><td>8</td></tr></table>
    </td><td>
      <table><caption>Population (millions)</caption>
      <tr><th>Region</th><th>Residents</th></tr><tr><td>North</td><td>5.2</td></tr></table>
    </td></tr></table>
    """
    assert render(html) == (
        "Country | Gold | Silver\nCountry A | 4 | 8\n\n"
        "Population (millions)\nRegion | Residents\nNorth | 5.2"
    )


def test_outer_data_and_nested_data_each_appear_once():
    html = """
    <table><caption>Results</caption><tr><th>Group</th><th>Details</th></tr>
    <tr><td>Group A</td><td><table><tr><th>Team</th><th>Points</th></tr>
    <tr><td>Team A</td><td>7</td></tr></table></td></tr></table>
    """
    assert render(html) == "Results\nGroup | Details\nGroup A | \n\nTeam | Points\nTeam A | 7"


def test_financial_grid_preserves_units_years_symbols_and_footnotes():
    html = """
    <table aria-describedby="units"><caption>Consolidated Balance Sheets</caption>
    <thead><tr><th rowspan="2">Metric</th><th colspan="2">2023</th>
    <th colspan="2">2022</th></tr><tr><th>Currency</th><th>Amount</th>
    <th>Currency</th><th>Amount</th></tr></thead>
    <tbody><tr><th>Inventories</th><td>$</td><td>(1,250.25)<sup>[1]</sup></td>
    <td>$</td><td></td></tr><tr><th>Total current assets</th>
    <td>$</td><td>8,500</td><td>$</td><td>7,900</td></tr></tbody>
    <tfoot><tr><td colspan="5">[1] After impairment.</td></tr></tfoot></table>
    <p id="units">Amounts in USD millions</p>
    """
    lines = render(html).splitlines()
    assert lines[:5] == [
        "Consolidated Balance Sheets",
        "Metric | 2023 | 2023 | 2022 | 2022",
        "Metric | Currency | Amount | Currency | Amount",
        "Inventories | $ | (1,250.25)[1] | $ | ",
        "Total current assets | $ | 8,500 | $ | 7,900",
    ]
    assert "[1] After impairment." in lines[5]
    assert lines[-1] == "Note: Amounts in USD millions"


def test_merged_numeric_cell_does_not_manufacture_second_value():
    html = """
    <table><tr><th>Area</th><th>2024</th><th>2025</th></tr>
    <tr><th rowspan="2">North</th><td colspan="2">12.5%</td></tr>
    <tr><td></td><td>13.25%</td></tr></table>
    """
    assert render(html).splitlines() == [
        "Area | 2024 | 2025", "North | 12.5% | ", "North |  | 13.25%",
    ]


def test_standings_blank_and_repeated_header_keep_stats_in_columns():
    html = """
    <table><thead><tr><th>Team</th><th>Played</th><th>GF</th><th>Points</th></tr></thead>
    <tbody><tr><th>Team A</th><td>3</td><td></td><td>7</td></tr>
    <tr><th>Team</th><th>Played</th><th>GF</th><th>Points</th></tr>
    <tr><th>Team B</th><td>3</td><td>5</td><td>4</td></tr></tbody></table>
    """
    assert render(html).splitlines() == [
        "Team | Played | GF | Points", "Team A | 3 |  | 7",
        "Team | Played | GF | Points", "Team B | 3 | 5 | 4",
    ]
