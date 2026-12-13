import json
from pathlib import Path

import pytest

from studytools.syllabus import compare, summary


FIXTURES = Path(__file__).resolve().parents[1] / "studytools" / "examples" / "syllabus"


def timetable(tmp_path, filename, text):
    path = tmp_path / filename
    path.write_text(text, encoding="utf-8")
    return path


def test_synthetic_pdfs_compare_with_source_locations():
    result = compare(FIXTURES / "earlier.pdf", FIXTURES / "revised.pdf", [FIXTURES / "notice.pdf"])
    assert [(c["kind"], c["entry"]) for c in result["changes"]] == [
        ("added", "Chemistry Paper 2"), ("contradicted", "Physics Paper 1")
    ]
    chemistry, physics = result["changes"]
    assert chemistry["fields"] == {"date": "17 May", "session": "Periods 3–4"}
    assert chemistry["sources"][0]["quote"] == "Added: Chemistry Paper 2 | Date: 17 May | Session: Periods 3–4"
    revised, notice = physics["sources"]
    assert (revised["page"], revised["location"], revised["cells"][-1]) == (1, "table 1, row 4", "C14")
    assert (notice["page"], notice["location"], notice["quote"]) == (1, "prose line 4", "Physics Paper 1 | Room: B07")
    history, conflict = result["review"]
    assert history["entry"] == "History Paper 1"
    assert [s["role"] for s in history["sources"]] == ["earlier", "revised"]
    assert conflict["sources"] == physics["sources"]
    assert summary(result).count("C14 / B07") == 1
    assert json.loads(json.dumps(result)) == result


def test_reorder_and_blank_field_are_not_removals(tmp_path):
    old = timetable(tmp_path, "a.csv", "Topic,Room\nIntegration,G12\nVectors,G13\n")
    new = timetable(tmp_path, "b.csv", "Room,Topic\nG13, VECTORS\n,Integration\n")
    result = compare(old, new, [])
    assert not result["changes"]
    assert len(result["review"]) == 1
    assert result["review"][0]["entry"] == "Integration"


def test_explicit_removal_and_literal_updated_deadline(tmp_path):
    old = timetable(tmp_path, "a.csv", "Assignment,Due\nEssay,Friday\nLogbook,Week 2\n")
    new = timetable(tmp_path, "b.csv", "Assignment,Due\nEssay,Monday\n")
    notice = timetable(tmp_path, "notice.txt", "Cancelled: Logbook")
    result = compare(old, new, [notice])
    assert not result["review"]
    changed, withdrawn = result["changes"]
    assert (changed["kind"], changed["before"], changed["after"]) == ("changed", "Friday", "Monday")
    assert (withdrawn["kind"], withdrawn["entry"]) == ("removed", "Logbook")
    assert withdrawn["sources"][-1]["quote"] == "Cancelled: Logbook"


def test_duplicate_and_near_matching_entries_require_review(tmp_path):
    old = timetable(tmp_path, "a.csv", "Paper,Room\nMaths Mechanics,A\nScience,G12\nScience,G13\n")
    new = timetable(tmp_path, "b.csv", "Paper,Room\nMath Mechanics,A\nScience,G14\n")
    result = compare(old, new, [])
    assert not result["changes"]
    assert {item["entry"] for item in result["review"]} == {"Maths Mechanics", "Math Mechanics", "Science"}


def test_two_notices_are_not_ranked_by_argument_order(tmp_path):
    paper = timetable(tmp_path, "paper.csv", "Paper,Room\nBiology,A\n")
    one = timetable(tmp_path, "one.txt", "Added: Chemistry | Session: Periods 3–4 | Room: E01")
    two = timetable(tmp_path, "two.txt", "Chemistry | Room: E02")
    for notices in ([one, two], [two, one]):
        result = compare(paper, paper, notices)
        conflict, added = result["changes"]
        assert conflict["kind"] == "contradicted"
        assert set(conflict["values"]) == {"E01", "E02"}
        assert added["fields"] == {"session": "Periods 3–4"}
        assert len(result["review"]) == 1


def test_partial_extraction_holds_unsupported_claims(tmp_path):
    old = timetable(tmp_path, "old.txt", "Papers may change; see appendix.")
    new = timetable(tmp_path, "new.csv", "Paper,Room\nPhysics,A\n")
    result = compare(old, new, [])
    assert not result["changes"]
    candidate = next(i for i in result["review"] if i.get("candidate"))
    assert candidate["entry"] == "Physics"
    assert {s["role"] for s in candidate["sources"]} == {"earlier", "revised"}
    old = timetable(tmp_path, "old.csv", "Paper,Room\nPhysics,B\n")
    notice = timetable(tmp_path, "notice.txt", "All locations now provisional.")
    result = compare(old, new, [notice])
    assert not result["changes"]
    assert any(i.get("candidate", {}).get("kind") == "changed" for i in result["review"])


def test_reinstatement_does_not_inherit_cancelled_dates_or_rooms(tmp_path):
    old = timetable(tmp_path, "old.csv", "Paper,Room,Status\nMaths,west,cancelled\nBiology,A,\n")
    new = timetable(tmp_path, "new.csv", "Paper,Room\nBiology,A\n")
    notice = timetable(tmp_path, "notice.txt", "Added: Maths")
    result = compare(old, new, [notice])
    assert result["changes"][0]["fields"] == {}


def test_text_tables_and_uncertain_values(tmp_path):
    old = timetable(tmp_path, "a.txt", "Paper     Room\nPhysics   West\nBiology   D01\n")
    new = timetable(tmp_path, "b.txt", "Room | Paper\nTBC | Biology\nEast | Physics\n")
    result = compare(old, new, [])
    assert [(c["entry"], c["after"]) for c in result["changes"]] == [("Physics", "East")]
    assert any("TBC" in item["reason"] for item in result["review"])


def test_corrupt_inputs_report_source(tmp_path):
    broken = timetable(tmp_path, "bad.csv", 'Paper,Room\n"unclosed\n')
    with pytest.raises(ValueError, match="bad.csv"):
        compare(broken, broken, [])
    broken = timetable(tmp_path, "bad.pdf", "No PDF structure")
    with pytest.raises(ValueError, match="bad.pdf"):
        compare(broken, broken, [])


def test_disagreeing_status_notices_are_queued(tmp_path):
    paper = timetable(tmp_path, "edition.csv", "Paper,Room\nHistory,R1\n")
    one = timetable(tmp_path, "one.txt", "Removed: History")
    two = timetable(tmp_path, "two.txt", "History | Room: R3")
    result = compare(paper, paper, [one, two])
    assert [(c["kind"], c["field"]) for c in result["changes"]] == [("contradicted", "status")]
    assert result["review"][0]["entry"] == "History"
