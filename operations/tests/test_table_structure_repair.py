from __future__ import annotations

from scripts.run_table_structure_repair import repair_markdown


def test_promotes_structural_header_without_changing_visible_text() -> None:
    markdown = (
        "<table>"
        "<tr><td>Learning activity</td><td>Ects</td><td>Sector</td></tr>"
        "<tr><td>Data Analysis</td><td>6</td><td>SECS-S/03</td></tr>"
        "</table>"
    )

    repaired, repairs = repair_markdown(markdown)

    assert (
        '<th scope="col">Learning activity</th>'
        '<th scope="col">Ects</th>'
        '<th scope="col">Sector</th>'
    ) in repaired
    assert "Data Analysis</td><td>6</td><td>SECS-S/03" in repaired
    assert repairs[0]["operations"][0]["recognized_text_changed"] is False


def test_removes_only_one_interior_empty_cell_under_header() -> None:
    markdown = (
        "<table>"
        "<tr><td>Learning activity</td><td>Ects</td><td>Sector</td></tr>"
        "<tr><td>Course</td><td>6</td><td>ABC</td></tr>"
        "<tr><td>Final exam</td><td></td><td>15</td><td>NA</td></tr>"
        "</table>"
    )

    repaired, repairs = repair_markdown(markdown)

    assert "<tr><td>Final exam</td><td>15</td><td>NA</td></tr>" in repaired
    operations = repairs[0]["operations"]
    assert [item["operation"] for item in operations] == [
        "promote-structural-column-header",
        "remove-single-interior-empty-cell",
    ]


def test_does_not_remove_boundary_or_multiple_empty_cells() -> None:
    markdown = (
        "<table>"
        "<tr><td>Name</td><td>Credit</td><td>Sector</td></tr>"
        "<tr><td>Course</td><td>6</td><td>ABC</td></tr>"
        "<tr><td></td><td>Total</td><td>6</td><td></td></tr>"
        "</table>"
    )

    repaired, _ = repair_markdown(markdown)

    assert "<tr><td>Total</td><td>6</td><td></td></tr>" in repaired


def test_does_not_promote_narrative_or_existing_header() -> None:
    markdown = (
        "<table>"
        "<tr><th>Label</th><th>Value</th></tr>"
        "<tr><td>This is a sentence.</td><td>Note</td></tr>"
        "<tr><td>Alpha</td><td>Beta</td></tr>"
        "</table>"
    )

    repaired, repairs = repair_markdown(markdown)

    assert repaired == markdown
    assert repairs == []


def test_normalizes_and_promotes_full_span_group_header() -> None:
    markdown = (
        "<table>"
        '<tr><td colspan="4">First course year</td></tr>'
        "<tr><td>Learning activity</td><td>Ects</td><td>Sector</td></tr>"
        "<tr><td>Course</td><td>6</td><td>ABC</td></tr>"
        "</table>"
    )

    repaired, repairs = repair_markdown(markdown)

    assert (
        '<th scope="colgroup" colspan="3">First course year</th>'
        in repaired
    )
    operation_names = [
        item["operation"] for item in repairs[0]["operations"]
    ]
    assert "normalize-full-span-to-header-width" in operation_names
    assert "promote-structural-colgroup-header" in operation_names
