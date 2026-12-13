from datetime import datetime, timedelta
from pathlib import Path

import pytest

from studytools.revision import plan, summary


EXAMPLE = Path(__file__).resolve().parents[1] / "studytools" / "examples" / "revision"


def demo(**kwargs):
    return plan(EXAMPLE / "topics.csv", EXAMPLE / "calendar.csv", ics=EXAMPLE / "commitments.ics", **kwargs)


def inputs(tmp_path, topics, calendar, ics=None):
    topic_file, calendar_file = tmp_path / "topics.csv", tmp_path / "calendar.csv"
    topic_file.write_text("id,topic,score_percent,minutes,exam,prerequisites\n" + topics)
    calendar_file.write_text("kind,label,start,end\n" + calendar)
    ics_file = None
    if ics is not None:
        ics_file = tmp_path / "events.ics"
        ics_file.write_text("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:synthetic\n" + ics + "\nEND:VCALENDAR\n")
    return plan(topic_file, calendar_file, ics=ics_file)


def assert_clear(result):
    ends = set()
    for row in result["scheduled"]:
        start, end = map(datetime.fromisoformat, [row["start"], row["end"]])
        assert end - start == timedelta(minutes=30)
        assert start not in ends
        ends.add(start)
        for event in result["protected"]:
            assert end <= datetime.fromisoformat(event["start"]) or start >= datetime.fromisoformat(event["end"])


def test_four_hours_and_extra_hour():
    report = demo()
    assert report["requested_minutes"] == 360
    assert report["available_minutes"] == report["scheduled_minutes"] == 240
    assert report["deferred_minutes"] == 120
    assert len({b["id"] for b in report["scheduled"] + report["deferred"]}) == 12
    assert all(b["reason"] for b in report["deferred"])
    assert {b["topic"] for b in report["deferred"]} == {"Circuits", "Optics"}
    extra = report["extra_hour"]
    assert extra["gain_minutes"] == 60
    assert {row["topic"] for row in extra["added"]} == {"Circuits"}
    assert len(extra["slots_used"]) == 2
    assert not extra["moved"] and not extra["displaced"]
    assert {row["label"] for row in report["protected"]} == {"Dinner", "Sleep", "Choir rehearsal"}
    assert_clear(report)


def test_missed_session_only_changes_what_is_needed():
    original = demo()
    missed = original["scheduled"][1]
    result = demo(previous=original, missed=[missed["id"]])
    assert result["as_of"] == missed["end"]
    assert result["completed_minutes"] == 30
    assert result["scheduled"][0]["id"] == original["scheduled"][0]["id"]
    assert result["scheduled_minutes"] == 210
    assert len(result["replan"]["unchanged_future"]) == 5
    assert all(r["start"] >= result["as_of"] for r in result["scheduled"] if r["status"] == "planned")
    for m in (r for r in result["scheduled"] if r["topic"] == "Moments"):
        forces = [r for r in result["scheduled"] if r["topic"] == "Forces"]
        assert len(forces) == 3 and max(r["end"] for r in forces) <= m["start"]
    assert_clear(result)
    repeated = demo(previous=result)
    assert repeated["scheduled"] == result["scheduled"]
    with pytest.raises(ValueError, match="planned session"):
        demo(previous=result, missed=[result["scheduled"][0]["id"]])


def test_elapsed_dependency_after_missed_prerequisite():
    original = demo()
    result = demo(previous=original, missed=["forces#3", "moments#2"])
    assert result["replan"]["unconfirmed_elapsed"] == ["moments#1"]
    assert result["completed_minutes"] == 60
    assert "unfinished prerequisite" in summary(result)


def test_expired_prerequisite_and_zero_safe_optional_time(tmp_path):
    result = inputs(tmp_path, "a,Topic A,100,30,2027-06-01T10:01,\nb,Topic B,20,30,2027-06-02,a",
                    "free,Lunch,2027-06-01T10:00,2027-06-01T11:00\n"
                    "extra,Maybe,2027-06-01T10:00,2027-06-01T11:30")
    assert result["scheduled_minutes"] == 0
    assert "before the exam" in result["deferred"][0]["reason"]
    assert "Prerequisite Topic A" in result["deferred"][1]["reason"]
    assert result["extra_hour"]["available"] is False


def test_events_with_offsets_and_all_day(tmp_path):
    event = ("BEGIN:VEVENT\nDTSTART:20270601T090000Z\nDTEND:20270601T100000Z\nSUMMARY:Lesson\nEND:VEVENT\n"
             "BEGIN:VEVENT\nDTSTART;VALUE=DATE:20270602\nSUMMARY:Trip\nEND:VEVENT")
    result = inputs(tmp_path, "a,Maths,10,120,2027-06-03T09:00+04:00,",
                    "free,Prep,2027-06-01T12:30+04:00,2027-06-01T14:30+04:00\n"
                    "free,Prep,2027-06-02T14:00+04:00,2027-06-02T19:30+04:00", event)
    assert result["scheduled_minutes"] == 60
    assert [r["start"] for r in result["scheduled"]] == ["2027-06-01T12:30+04:00", "2027-06-01T14:00+04:00"]
    assert_clear(result)


@pytest.mark.parametrize(("event", "msg"), [
    ("DTSTART:20270601T100000\nDTEND:20270601T110000\nRRULE:FREQ=WEEKLY", "Expand recurring"),
    ("DTSTART:20270601T100000Z\nDTEND:20270601T110000Z", "UTC offset"),
    ("DTSTART:20270601T100000", "lacks an end"),
])
def test_unsupported_ics_stops_planning(tmp_path, event, msg):
    with pytest.raises(ValueError, match=msg):
        inputs(tmp_path, "a,Maths,50,30,2027-06-03,", "free,Prep,2027-06-01T10:00,2027-06-01T11:30",
               "BEGIN:VEVENT\n" + event + "\nEND:VEVENT")


def test_subminute_events_and_merged_free_windows(tmp_path):
    report = inputs(tmp_path, "a,Maths,50,120,2027-06-03,",
                    "free,First,2027-06-01T10:00,2027-06-01T11:45\n"
                    "free,Overlap,2027-06-01T10:30,2027-06-01T12:00",
                    "BEGIN:VEVENT\nDTSTART:20270601T100500\nDTEND:20270601T101515\nEND:VEVENT")
    assert report["scheduled_minutes"] == 90
    assert report["scheduled"][0]["start"] == "2027-06-01T10:16"
    assert_clear(report)


def test_bad_prereqs_and_changed_history(tmp_path):
    with pytest.raises(ValueError, match="cycle"):
        inputs(tmp_path, "a,Maths,40,30,2027-06-03,b\nb,English,50,30,2027-06-03,a", "")
    with pytest.raises(ValueError, match="same topic"):
        demo(previous={"schema": "unrelated"})


def test_malformed_csv_has_a_readable_error(tmp_path):
    with pytest.raises(ValueError, match="Malformed CSV near line"):
        inputs(tmp_path, 'a,"Unclosed', "")
