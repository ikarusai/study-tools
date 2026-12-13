"""Plan equal-length revision blocks against explicit windows using OR-Tools CP-SAT."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from icalendar import Calendar
from ortools.sat.python import cp_model


MINUTES = 30
STEP = timedelta(minutes=MINUTES)


@dataclass(frozen=True)
class Topic:
    id: str
    name: str
    score: int
    blocks: int
    exam: datetime
    requires: tuple[str, ...]

    @property
    def ids(self):
        return [f"{self.id}#{i + 1}" for i in range(self.blocks)]


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime
    label: str
    kind: str


def _rows(data, required):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    try:
        if not reader.fieldnames or not set(required) <= set(reader.fieldnames):
            raise ValueError(f"CSV must include the columns {', '.join(required)}")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError("CSV contains duplicate headers")
        for row in reader:
            if None in row or any(row.get(field) is None for field in required):
                raise ValueError(f"Malformed CSV row at line {reader.line_num}")
            yield {key: value.strip() for key, value in row.items() if value is not None}
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV near line {max(1, reader.line_num)}: {exc}") from exc


def _stamp(value, *, allow_date=False):
    try:
        if not allow_date and len(value) == 10:
            raise ValueError
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.second or stamp.microsecond:
            raise ValueError
        return stamp
    except (ValueError, AttributeError) as exc:
        raise ValueError(f"Expected an ISO date and time with minute precision, got {value!r}") from exc


def _window(start, end, label, kind):
    if not label:
        raise ValueError("Each calendar window needs a label")
    if start.tzinfo != end.tzinfo:
        raise ValueError(f"Use the same UTC offset at both ends of {label!r}")
    if end <= start:
        raise ValueError(f"Window {label!r} must end after it starts")
    return Window(start, end, label, kind)


def _read_csv_inputs(topic_data, window_data):
    topics = {}
    for row in _rows(topic_data, ("id", "topic", "score_percent", "minutes", "exam", "prerequisites")):
        key = row["id"]
        if key in topics or not re.fullmatch(r"[A-Za-z0-9_-]+", key) or not row["topic"]:
            raise ValueError(f"Use a unique topic ID of letters, numbers, underscores or hyphens and a name: {key!r}")
        minutes, score = int(row["minutes"]), int(row["score_percent"])
        if minutes <= 0 or minutes % MINUTES or not 0 <= score <= 100:
            raise ValueError(f"{key} needs positive minutes in multiples of 30 and score_percent in 0–100")
        requires = tuple(item.strip() for item in row["prerequisites"].split("|") if item.strip())
        topics[key] = Topic(key, row["topic"], score, minutes // MINUTES,
                            _stamp(row["exam"], allow_date=True), requires)
    if not topics:
        raise ValueError("Add at least one topic")
    for topic in topics.values():
        unknown = set(topic.requires) - topics.keys()
        if unknown:
            raise ValueError(f"{topic.name} references unknown prerequisites: {', '.join(sorted(unknown))}")
    try:
        list(TopologicalSorter({t.id: t.requires for t in topics.values()}).static_order())
    except CycleError as exc:
        raise ValueError(f"Prerequisites form a cycle: {' → '.join(exc.args[1])}") from exc
    windows = []
    for row in _rows(window_data, ("kind", "label", "start", "end")):
        if row["kind"] not in {"fixed", "free", "extra"}:
            raise ValueError(f"Unknown calendar window kind {row['kind']!r}")
        windows.append(_window(_stamp(row["start"]), _stamp(row["end"]), row["label"], row["kind"]))
    zones = {w.start.tzinfo for w in windows} | {t.exam.tzinfo for t in topics.values()}
    if len(zones) != 1:
        raise ValueError("Use floating local times throughout both CSVs, or specify the same UTC offset throughout")
    return topics, windows, zones.pop()


def _calendar_windows(data, zone):
    def local(value, name):
        if not isinstance(value, datetime):
            return datetime.combine(value, time.min, zone)
        if value.tzinfo is not None:
            if zone is None:
                raise ValueError(f"Add a UTC offset throughout the CSVs for time-zoned event {name!r}")
            return value.astimezone(zone)
        return value.replace(tzinfo=zone)

    try:
        calendar = Calendar.from_ical(data)
    except Exception as exc:
        raise ValueError("Could not parse the iCalendar file") from exc
    if calendar.name != "VCALENDAR":
        raise ValueError("Expected a VCALENDAR file")
    if calendar.get("METHOD", "PUBLISH").upper() != "PUBLISH":
        raise ValueError("Import a calendar snapshot rather than a scheduling message")
    for component in calendar.walk():
        if component.errors:
            raise ValueError(f"Malformed iCalendar component: {component.name}")
        if component.name in {"VFREEBUSY", "VAVAILABILITY"}:
            raise ValueError(f"Export commitments as individual VEVENTs to import {component.name}")
    events = []
    for event in calendar.walk("VEVENT"):
        name = str(event.get("SUMMARY", "Calendar event"))
        if any(prop in event for prop in ("RRULE", "RDATE", "EXDATE", "EXRULE", "RECURRENCE-ID")):
            raise ValueError(f"Expand recurring event {name!r} to individual occurrences before import")
        if str(event.get("STATUS", "")).upper() == "CANCELLED" or str(event.get("TRANSP", "")).upper() == "TRANSPARENT":
            continue
        try:
            start = event.decoded("DTSTART")
            if not isinstance(start, date):
                raise ValueError("invalid DTSTART")
            if "DTEND" in event and "DURATION" in event:
                raise ValueError("both DTEND and DURATION")
            for field in ("DTSTART", "DTEND"):
                if field in event and "TZID" in event[field].params and event.decoded(field).tzinfo is None:
                    raise ValueError(f"unknown TZID at {field}")
            if "DTEND" in event:
                end = event.decoded("DTEND")
                if isinstance(start, datetime) != isinstance(end, datetime):
                    raise ValueError("mixed date and datetime")
            elif "DURATION" in event:
                end = start + event.decoded("DURATION")
            elif not isinstance(start, datetime):
                end = start + timedelta(days=1)
            else:
                raise ValueError("timed event lacks an end")
        except (KeyError, AttributeError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid timing in {name!r}: {exc}") from exc
        events.append(_window(local(start, name), local(end, name), name, "fixed"))
    return events


def _merged(intervals):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _slots(windows, kind, ends_by, cutoff=None):
    """Pack each continuous usable segment into half-hour sessions."""
    busy_kinds = {"fixed", "free"} if kind == "extra" else {"fixed"}
    busy = _merged((w.start, w.end) for w in windows if w.kind in busy_kinds)
    spans = _merged((w.start, w.end) for w in windows if w.kind == kind)
    slots = []
    for start, end in spans:
        end = min(end, ends_by)
        if cutoff:
            start = max(start, cutoff)
        segments = []
        for left, right in busy:
            if right <= start:
                continue
            if left >= end:
                break
            if start < left:
                segments.append((start, left))
            start = max(start, right)
        segments.append((start, end))
        for left, right in segments:
            # A commitment ending at hh:mm:ss releases the next full minute.
            if left.second or left.microsecond:
                left = left.replace(second=0, microsecond=0) + timedelta(minutes=1)
            while left + STEP <= right:
                slots.append(left)
                if len(slots) > 6000:
                    raise ValueError("Trim availability to the exam period (at most 6,000 slots)")
                left += STEP
    return slots


def _iso(t):
    return t.isoformat(timespec="minutes")


def _history(previous, missed, digests, topics, blocks, slots):
    if previous is None:
        if missed:
            raise ValueError("Supply a previous plan with missed blocks")
        return {}, {}, None, []
    if not isinstance(previous, dict) or previous.get("schema") != "study-tools.revision.v1" or previous.get("input_sha256") != digests:
        raise ValueError("The previous plan must come from the same topic and calendar inputs")
    placements = {}
    try:
        cutoff = _stamp(previous["as_of"]) if previous["as_of"] else None
        if cutoff and cutoff.tzinfo != next(iter(blocks.values())).exam.tzinfo:
            raise ValueError
        valid_slots = set(slots)
        for row in previous["scheduled"]:
            key, start = row["id"], _stamp(row["start"])
            if (key not in blocks or key in placements or start not in valid_slots
                    or _stamp(row["end"]) != start + STEP or start + STEP > blocks[key].exam):
                raise ValueError
            placements[key] = start
        if len(set(placements.values())) != len(placements):
            raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError("Invalid previous revision plan or timestamps") from exc
    for key in missed:
        if key not in placements or (cutoff and placements[key] < cutoff):
            raise ValueError(f"Missed block {key!r} must be a planned session in the previous schedule")
    if missed:
        cutoff = max(placements[key] + STEP for key in missed)
    completed = {}
    unconfirmed = []
    for key, start in sorted(placements.items(), key=lambda item: item[1]):
        if cutoff and start + STEP <= cutoff and key not in missed:
            prerequisites = [k for t in blocks[key].requires for k in topics[t].ids]
            if all(k in completed for k in prerequisites):
                completed[key] = start
            else:
                unconfirmed.append(key)
    return placements, completed, cutoff, unconfirmed


def _solve(topics, blocks, slots, completed, preferred, extra=()):
    model = cp_model.CpModel()
    optional = set(extra)
    slots = sorted(slots)
    by_time = [[] for _ in slots]
    choices = {}
    taken, indices, retained = {}, {}, []
    n_choices = 0
    for key, topic in blocks.items():
        if key in completed:
            continue
        choices[key] = {}
        for i, start in enumerate(slots):
            if start + STEP > topic.exam:
                break
            n_choices += 1
            if n_choices > 120_000:
                raise ValueError("Trim the planning period or number of topics (over 120,000 candidate placements)")
            variable = model.new_bool_var(f"{key}@{i}")
            choices[key][i] = variable
            by_time[i].append(variable)
            if preferred.get(key) == start:
                retained.append(variable)
        taken[key] = model.new_bool_var(key)
        model.add(sum(choices[key].values()) == taken[key])
        indices[key] = sum((i + 1) * var for i, var in choices[key].items())
    for same_slot in by_time:
        model.add_at_most_one(same_slot)
    capacity = len(slots) - max(0, len(optional) - 2)
    model.add(sum(taken.values()) <= capacity)
    if optional:
        model.add(sum(v for i, variables in enumerate(by_time) if slots[i] in optional for v in variables) <= 2)
    for key, topic in blocks.items():
        if key in completed:
            continue
        for prerequisite in topic.requires:
            for needed in topics[prerequisite].ids:
                if needed not in completed:
                    model.add(taken[needed] >= taken[key])
                    model.add(indices[needed] < indices[key]).only_enforce_if(taken[key])
    for topic in topics.values():
        # On a fresh plan, identical blocks receive consecutive IDs in time order.
        # During a replan previously placed IDs must stay independently movable.
        if any(key in preferred or key in completed for key in topic.ids):
            continue
        for left, right in zip(topic.ids, topic.ids[1:]):
            model.add(taken[left] >= taken[right])
            model.add(indices[left] < indices[right]).only_enforce_if(taken[right])

    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.linearization_level = 2
    solver.parameters.max_time_in_seconds = 6
    # Solve each priority exactly before using the next one as a tie-break.
    goals = [sum(taken.values()), sum(retained),
             sum((100 - blocks[key].score) * var for key, var in taken.items())]
    for goal in goals:
        if isinstance(goal, int):
            continue
        model.maximize(goal)
        status = solver.solve(model)
        if status != cp_model.OPTIMAL:
            raise ValueError("Could not prove the best revision plan within the solver limit. Try a shorter planning period.")
        model.add(goal == solver.value(goal))
    # Use early slots, then break ties consistently in input-topic order.
    model.minimize(sum((len(blocks) - i) * indices[key] for i, key in enumerate(blocks) if key in indices))
    status = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise ValueError("Could not finish placing revision blocks. Try a shorter planning period.")
    assigned = dict(completed)
    for key, variables in choices.items():
        for index, var in variables.items():
            if solver.value(var):
                assigned[key] = slots[index]
                break
    return assigned


def _session(key, blocks, start, completed):
    return {"id": key, "topic": blocks[key].name, "start": _iso(start), "end": _iso(start + STEP),
            "status": "completed" if key in completed else "planned"}


def _reason(key, blocks, topics, slots, assigned):
    topic = blocks[key]
    candidates = [s for s in slots if s + STEP <= topic.exam]
    if not candidates:
        return f"No remaining 30-minute slot before the exam at {_iso(topic.exam)}."
    for dependency in topic.requires:
        required_ids = topics[dependency].ids
        missing = [k for k in required_ids if k not in assigned]
        if missing:
            return f"Prerequisite {topics[dependency].name} still has {len(missing) * MINUTES} min deferred."
        end = max(assigned[k] + STEP for k in required_ids)
        candidates = [s for s in candidates if s >= end]
        if not candidates:
            return "No remaining slot between completion of the prerequisites and the exam."
    if len(candidates) == 1:
        return "The only eligible slot before the exam is allocated."
    return f"All {len(candidates)} eligible slots before the exam are allocated."


def _changes(preferred, assigned, cutoff):
    future = {k: v for k, v in preferred.items() if not cutoff or v >= cutoff}
    return {
        "unchanged_future": [k for k, s in future.items() if assigned.get(k) == s],
        "moved_future": [{"id": k, "from": _iso(s), "to": _iso(assigned[k])}
                         for k, s in future.items() if k in assigned and assigned[k] != s],
        "newly_deferred_future": [k for k in future if k not in assigned],
    }


def plan(topics: Path, calendar: Path, *, ics: Path | None = None, previous: dict | None = None,
         missed: list[str] | None = None) -> dict:
    """Return a deterministic coverage plan. All calendar imports are read-only."""
    topic_data, window_data = Path(topics).read_bytes(), Path(calendar).read_bytes()
    inputs = {"topics": topic_data, "calendar": window_data}
    topic_map, windows, zone = _read_csv_inputs(topic_data, window_data)
    if ics is not None:
        inputs["ics"] = Path(ics).read_bytes()
        windows.extend(_calendar_windows(inputs["ics"], zone))
    digests = {k: hashlib.sha256(v).hexdigest() for k, v in inputs.items()}
    if sum(t.blocks for t in topic_map.values()) > 500:
        raise ValueError("Trim requested revision to at most 500 half-hour blocks")
    blocks = {key: t for t in topic_map.values() for key in t.ids}
    last_exam = max(t.exam for t in topic_map.values())
    all_slots = _slots(windows, "free", last_exam)
    missed = list(dict.fromkeys(missed or []))
    preferred, completed, cutoff, unconfirmed = _history(previous, missed, digests, topic_map, blocks, all_slots)
    slots = [s for s in all_slots if not cutoff or s >= cutoff]
    assigned = _solve(topic_map, blocks, slots, completed, preferred)
    scheduled = [_session(k, blocks, s, completed) for k, s in sorted(assigned.items(), key=lambda item: item[1])]
    deferred = [{"id": k, "topic": t.name, "minutes": MINUTES,
                 "reason": _reason(k, blocks, topic_map, slots, assigned)}
                for k, t in blocks.items() if k not in assigned]

    extra = _slots(windows, "extra", last_exam, cutoff)
    if len(extra) < 2:
        extra_hour = {"available": False, "reason": "Fewer than two additional 30-minute slots were offered before the last exam."}
    else:
        alternative = _solve(topic_map, blocks, slots + extra, completed, assigned, extra)
        added = [k for k in alternative if k not in assigned]
        displaced = [k for k in assigned if k not in alternative]
        extra_hour = {"available": True, "gain_minutes": MINUTES * (len(alternative) - len(assigned)),
                      "added": [_session(k, blocks, alternative[k], completed) for k in added],
                      "displaced": displaced,
                      "moved": _changes(assigned, alternative, cutoff)["moved_future"],
                      "slots_used": [_iso(s) for s in sorted(set(alternative.values()) & set(extra))],
                      "still_deferred": [k for k in blocks if k not in alternative]}
    return {"schema": "study-tools.revision.v1", "input_sha256": digests, "block_minutes": MINUTES,
            "requested_minutes": len(blocks) * MINUTES, "available_minutes": len(slots) * MINUTES,
            "scheduled_minutes": len(scheduled) * MINUTES, "completed_minutes": len(completed) * MINUTES,
            "deferred_minutes": len(deferred) * MINUTES, "as_of": _iso(cutoff) if cutoff else None,
            "protected": [{"label": w.label, "start": w.start.isoformat(), "end": w.end.isoformat()}
                          for w in windows if w.kind == "fixed"],
            "scheduled": scheduled, "deferred": deferred, "extra_hour": extra_hour,
            "replan": {**_changes(preferred, assigned, cutoff), "missed": missed, "unconfirmed_elapsed": unconfirmed} if previous is not None else None}


def summary(result: dict) -> str:
    lines = [f"{result['scheduled_minutes']} of {result['requested_minutes']} min covered · {result['deferred_minutes']} min deferred"]
    if result["as_of"]:
        lines.append(f"As of {result['as_of']}, {result['completed_minutes']} min counted as completed.")
    for row in result["scheduled"]:
        suffix = " (completed)" if row["status"] == "completed" else ""
        lines.append(f"  {row['start']} – {row['end'][11:16]}  {row['topic']} [{row['id']}]{suffix}")
    for row in result["deferred"]:
        lines.append(f"  Defer {row['id']} ({row['topic']}, {row['minutes']} min). {row['reason']}")
    what_if = result["extra_hour"]
    if what_if["available"]:
        names = ", ".join(row["id"] for row in what_if["added"]) or "no additional blocks"
        lines.append(f"With the optional hour, gain {what_if['gain_minutes']} min ({names}).")
        if what_if["displaced"]:
            lines.append(f"  Displaced: {', '.join(what_if['displaced'])}.")
        for row in what_if["moved"]:
            lines.append(f"  Move {row['id']} from {row['from']} to {row['to']}.")
    else:
        lines.append(f"Extra hour unavailable. {what_if['reason']}")
    if result["replan"] is not None:
        changes = result["replan"]
        if changes["unconfirmed_elapsed"]:
            lines.append("Elapsed sessions requiring an unfinished prerequisite were returned to the budget: "
                         + ", ".join(changes["unconfirmed_elapsed"]) + ".")
        lines.append(f"Replan kept {len(changes['unchanged_future'])} future sessions in place, moved "
                     f"{len(changes['moved_future'])} and deferred {len(changes['newly_deferred_future'])}.")
    return "\n".join(lines)
