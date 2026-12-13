"""Conservative, source-cited comparison of timetable and syllabus records."""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

import pdfplumber
from pdfminer.pdfexceptions import PDFException


def _key(value: str) -> str:
    return " ".join(value.casefold().split())


@dataclass
class Row:
    entry: str
    fields: dict[str, str]
    state: str
    source: dict


@dataclass
class Document:
    path: Path
    role: str
    rows: list[Row] = field(default_factory=list)
    review: list[dict] = field(default_factory=list)

    def cite(self, location, quote=None, *, page=None, cells=None):
        source = {"document": self.path.name, "role": self.role, "location": location,
                  "quote": quote}
        if page is not None:
            source["page"] = page
        if cells is not None:
            source["cells"] = cells
        return source

    def issue(self, reason, source, entry=None):
        issue = {"reason": reason, "sources": [source]}
        if entry:
            issue["entry"] = entry
        self.review.append(issue)


_IDENTITIES = {"paper", "entry", "assessment", "assignment", "topic", "item", "title"}
_STATES = {"": "", "active": "active", "scheduled": "active", "added": "added",
           "removed": "removed", "canceled": "removed", "cancelled": "removed"}
_METADATA = re.compile(
    r"Synthetic example|Mock exam timetable|Follow-up notice|Version \d+|Page \d+(?: of \d+)?", re.I
)
_ACTION = re.compile(r"^(Added|Removed|Cancelled|Canceled):\s*(.+)$", re.I)
_NOTICE_FIELDS = {"room", "date", "session", "time", "due", "deadline", "requirement",
                  "topic", "weight", "details", "status", "location", "venue", "period"}
_UNCERTAIN = re.compile(
    r"\?|\b(?:TBC|TBD|TBA|pending|provisional|unconfirmed|to be "
    r"(?:confirmed|determined|announced)|either|or)\b", re.I
)
_SCHEDULE_FIELDS = {"date", "room", "venue", "session", "location", "period", "time", "due", "deadline"}


def _record(doc, entry, fields, state, source):
    if not entry.strip():
        doc.issue("Entry has no identifier.", source)
    elif _key(state) not in _STATES:
        doc.issue(f"Unrecognized status {state!r}.", source, entry)
    else:
        known = {}
        for name, value in fields.items():
            if name in _SCHEDULE_FIELDS and _UNCERTAIN.search(value):
                doc.issue(f"Confirm the provisional {name} ({value}).", source, entry)
            else:
                known[name] = value
        doc.rows.append(Row(entry.strip(), known, _STATES[_key(state)], source))


def _table(doc, records):
    """Each record is the extracted cell list paired with its citation."""
    if not records:
        return
    heads = [_key(h or "") for h in records[0][0]]
    identities = ["id"] if "id" in heads else [h for h in heads if h in _IDENTITIES]
    if len(identities) != 1 or "" in heads or len(set(heads)) != len(heads):
        for _, source in records:
            doc.issue("Table needs one identifiable entry column and distinct column labels.", source)
        return
    identity = identities[0]
    for cells, source in records[1:]:
        if len(cells) != len(heads) or None in cells:
            doc.issue("Row and header cells do not align.", source)
            continue
        data = dict(zip(heads, (cell.strip() for cell in cells)))
        entry = data.pop(identity)
        status = data.pop("status", "")
        _record(doc, entry, data, status, source)


def _line(doc, line, source):
    if not line.strip() or _METADATA.fullmatch(" ".join(line.split())):
        return
    parts = [part.strip() for part in line.split("|")]
    entry, *parts = parts
    action = _ACTION.fullmatch(entry)
    if action:
        state, entry = action.groups()
    elif parts:
        state = ""
    else:
        doc.issue("Check unstructured text for an instruction or change.", source)
        return
    fields = {}
    for part in parts:
        name, colon, value = part.partition(":")
        name = _key(name)
        if not colon or name not in _NOTICE_FIELDS or name in fields or not value.strip():
            doc.issue("Check the field labels and values in this notice.", source)
            return
        fields[name] = value.strip()
    status = fields.pop("status", "")
    if status and state and _STATES.get(_key(status)) != _STATES.get(_key(state)):
        doc.issue("The action and status in this notice disagree.", source)
        return
    _record(doc, entry, fields, status or state, source)


def _prose(doc, lines, page=None):
    """Read explicit notice lines and simple delimited or aligned text tables."""
    heads = None
    for number, plain, layout in lines:
        text = plain.strip()
        if not text:
            heads = None
            continue
        source = doc.cite(f"{'prose ' if page else ''}line {number}", plain, page=page)
        if _METADATA.fullmatch(" ".join(text.split())):
            heads = None
            continue
        pipe = "|" in text
        parts = [value.strip() for value in text.split("|")] if pipe else [
            part.strip() for part in re.split(r"\s{2,}|\t", layout.strip())
        ]
        starts = [m.start() for m in re.finditer(r"\S(?:.*?\S)?(?=\s{2,}|$)", layout.rstrip())]
        names = [_key(value) for value in parts]
        identity_count = sum(name in _IDENTITIES | {"id"} for name in names)
        if (len(names) > 1 and ("id" in names or identity_count == 1)
                and len(set(names)) == len(names)
                and all(name in _IDENTITIES | _NOTICE_FIELDS | {"id"} for name in names)):
            heads = (parts, source, pipe, starts)
            continue
        is_notice = _ACTION.match(text) or any(":" in cell and
                    _key(cell.partition(":")[0]) in _NOTICE_FIELDS for cell in parts[1:])
        aligned = heads and (not page or pipe or (len(starts) == len(heads[3])
                             and all(abs(a-b) <= 2 for a, b in zip(starts, heads[3]))))
        if aligned and pipe == heads[2] and len(parts) == len(heads[0]) and not is_notice:
            source["cells"] = parts
            _table(doc, [(heads[0], heads[1]), (parts, source)])
            continue
        heads = None
        _line(doc, text, source)


def _pdf(doc):
    with pdfplumber.open(doc.path) as pdf:
        if not pdf.pages:
            doc.issue("PDF contains no pages.", doc.cite("document"))
        for number, page in enumerate(pdf.pages, 1):
            tables = page.find_tables()
            for i, table in enumerate(tables, 1):
                records = []
                for j, cells in enumerate(table.extract(), 1):
                    quote = " | ".join(cell or "" for cell in cells)
                    source = doc.cite(f"table {i}, row {j}", quote, page=number, cells=cells)
                    records.append((cells, source))
                _table(doc, records)
            # Preserve notices printed alongside, above or below a timetable. Exclude
            # table characters before extracting prose so rows are not reported twice.
            boxes = [table.bbox for table in tables]

            def outside_tables(obj):
                x = (obj["x0"] + obj["x1"]) / 2
                y = (obj["top"] + obj["bottom"]) / 2
                return not any(left <= x <= right and top <= y <= bottom
                               for left, top, right, bottom in boxes)

            region = page.filter(outside_tables)
            prose = region.extract_text()
            plain = [line for line in prose.splitlines() if line.strip()]
            layout = [line for line in region.extract_text(layout=True).splitlines() if line.strip()]
            if len(plain) != len(layout):
                layout = plain
            _prose(doc, ((i, a, b) for i, (a, b) in enumerate(zip(plain, layout), 1)), number)
            if not prose.strip() and not tables:
                doc.issue("No extractable text or table on this page. Check the original.",
                          doc.cite("page", page=number))
            elif page.images:
                doc.issue("Check images on this page for additional instructions.",
                          doc.cite("page", page=number))


def _read(path: Path, role: str) -> Document:
    doc = Document(Path(path), role)
    ext = doc.path.suffix.casefold()
    if ext == ".pdf":
        try:
            _pdf(doc)
        except (PDFException, pdfplumber.utils.exceptions.PdfminerException) as exc:
            raise ValueError(f"Could not read PDF {doc.path.name}: {exc}") from exc
    elif ext == ".csv":
        records = []
        try:
            with doc.path.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.reader(stream, strict=True)
                start = 1
                for cells in reader:
                    end = reader.line_num
                    if cells:
                        where = f"line {start}" if start == end else f"lines {start}–{end}"
                        records.append((cells, doc.cite(where, " | ".join(cells), cells=cells)))
                    start = end + 1
        except csv.Error as exc:
            raise ValueError(f"Could not read CSV {doc.path.name}: {exc}") from exc
        _table(doc, records)
    elif ext == ".txt":
        lines = doc.path.read_text(encoding="utf-8-sig").splitlines()
        _prose(doc, ((i, line, line) for i, line in enumerate(lines, 1)))
    else:
        raise ValueError(f"Expected a PDF, CSV or TXT file: {doc.path.name}")
    if not doc.review and not doc.rows:
        doc.issue("Document contains no entry records. Check the original.", doc.cite("document"))
    return doc


def _sources(rows):
    sources = []
    for row in rows:
        if row.source not in sources:
            sources.append(row.source)
    return sources


def _by_entry(doc):
    entries = defaultdict(list)
    for row in doc.rows:
        entries[_key(row.entry)].append(row)
    return entries


def compare(old: Path, new: Path, notices: list[Path]) -> dict:
    """Compare two editions and unordered follow-up notices without filling blanks."""
    earlier = _read(old, "earlier")
    revised = _read(new, "revised")
    docs = [earlier, revised, *(_read(path, f"notice {i}") for i, path in enumerate(notices, 1))]
    review = [issue for doc in docs for issue in doc.review]
    changes = []
    before, after = _by_entry(earlier), _by_entry(revised)
    followups = defaultdict(list)
    for doc in docs[2:]:
        for row in doc.rows:
            followups[_key(row.entry)].append(row)

    for key in sorted(set(before) | set(after) | set(followups)):
        old_rows, new_rows, notices_for_entry = before.get(key, []), after.get(key, []), followups.get(key, [])
        all_rows = old_rows + new_rows + notices_for_entry
        entry = (new_rows or old_rows or notices_for_entry)[0].entry

        def change(kind, rows, **details):
            changes.append({"kind": kind, "entry": entry, **details, "sources": _sources(rows)})

        def check(reason, rows, extra=()):
            review.append({"entry": entry, "reason": reason,
                           "sources": [*_sources(rows), *extra]})

        if len(old_rows) > 1 or len(new_rows) > 1:
            check("Multiple rows share this identifier in one edition.", all_rows)
            continue
        previous = old_rows[0] if old_rows else None
        current = new_rows[0] if new_rows else None
        effective = new_rows + notices_for_entry
        removed = [row for row in effective if row.state == "removed"]
        if removed:
            # A later, explicit removal can withdraw an existing listing. Competing
            # explicit statuses or follow-up details leave the outcome unresolved.
            competing = [row for row in notices_for_entry if row.state != "removed"]
            if competing:
                change("contradicted", removed + competing, field="status",
                       values=["explicit removal", "active listing or notice"])
            elif not previous or previous.state != "removed":
                change("removed", old_rows + removed)
            continue
        if previous and previous.state != "removed" and not current:
            check("Missing from the revised edition. Confirm whether it still applies.",
                  old_rows, [revised.cite("entire document checked")])
        if not effective:
            continue

        added_explicitly = any(row.state == "added" for row in effective)
        added = current is not None or added_explicitly
        if not previous and not added:
            check("Notice refers to an unidentified entry. Confirm its identity.", effective)
            continue
        if previous and previous.state == "removed" and not (current or added_explicitly):
            check("Notice supplies details for a previously removed entry. Confirm its status.", all_rows)
            continue
        additions = previous is None or previous.state == "removed"
        if additions and not added_explicitly:
            similar = [row for missing in before.keys() - after.keys()
                       if SequenceMatcher(None, missing, key).ratio() >= 0.78
                       for row in before[missing]]
            if similar:
                check("New listing could match an unrecognized or renamed earlier entry.",
                      similar + effective)
                added = False

        # Do not carry values from a missing row into an addition. Its last known
        # values can still expose a disagreement with a follow-up notice.
        claims = effective if current or additions else old_rows + effective
        field_names = sorted({f for row in all_rows for f in row.fields})
        agreed = {}
        for name in field_names:
            evidence = [row for row in claims if row.fields.get(name)]
            values = list(dict.fromkeys(row.fields[name] for row in evidence))
            if len(values) > 1:
                change("contradicted", evidence, field=name, values=values)
                continue
            prior = previous.fields.get(name, "") if previous else ""
            if values:
                agreed[name] = values[0]
                if not additions and values[0] != prior:
                    change("changed" if prior else "added_field", old_rows + evidence,
                           field=name, before=prior or None, after=values[0])
            elif current and prior and not additions:
                check(f"The revised {name} is blank or omitted. Confirm the value.", old_rows + new_rows)
        if additions and added:
            change("added", effective, fields=agreed)
    confirmed = []
    for item in changes:
        key = _key(item["entry"])
        if item["kind"] == "contradicted":
            review.append({"entry": item["entry"], "field": item["field"],
                           "reason": "Contradiction (" + item["field"] + "): " + " / ".join(item["values"]),
                           "sources": item["sources"], "kind": "contradicted"})
        else:
            # Partial extraction can make an entry look new or hide an exception.
            # An explicit addition/removal does not depend on a complete baseline.
            explicit = any(r.state in {"added", "removed"} for r in
                           [*after.get(key, []), *followups.get(key, [])])
            relevant = docs[1:] if explicit and item["kind"] in {"added", "removed"} else docs
            uncertain = [s for doc in relevant for issue in doc.review
                         if "entry" not in issue or _key(issue["entry"]) == key
                         for s in issue["sources"]]
            if uncertain:
                sources = list(item["sources"])
                sources.extend(s for s in uncertain if s not in sources)
                review.append({"entry": item["entry"], "reason": "Check unresolved source material before "
                               f"accepting the candidate change ({item['kind']}).",
                               "candidate": {k: v for k, v in item.items() if k != "sources"},
                               "sources": sources})
                continue
        confirmed.append(item)
    return {"documents": [{"document": d.path.name, "role": d.role} for d in docs],
            "changes": confirmed, "review": review}


def _citation(source):
    where = f"{source['role']} {source['document']}"
    if "page" in source:
        where += f" p.{source['page']}"
    where += f", {source['location']}"
    return f"{where} «{source['quote']}»" if source["quote"] is not None else where


def summary(result: dict) -> str:
    """Human-readable changes with their original source locations."""
    lines = []
    for item in result["changes"]:
        kind, entry = item["kind"], item["entry"]
        if kind == "added":
            fields = ", ".join(f"{k} {v}" for k, v in item["fields"].items())
            message = f"Added {entry}" + (f" ({fields})" if fields else "")
        elif kind == "removed":
            message = f"Removed {entry}"
        elif kind == "contradicted":
            continue  # Show the evidence once, alongside the unresolved review item.
        else:
            message = f"{entry} ({item['field']}): {item['before'] or 'unspecified'} → {item['after']}"
        lines.append(message)
        lines.extend(f"  {_citation(source)}" for source in item["sources"])
    if not lines:
        lines.append("No confirmed changes.")
    if result["review"]:
        lines.append(f"Review ({len(result['review'])})")
        for item in result["review"]:
            who = item["entry"] + " — " if "entry" in item else ""
            lines.append(f"  {who}{item['reason']}")
            lines.extend(f"    {_citation(source)}" for source in item["sources"])
    return "\n".join(lines)
