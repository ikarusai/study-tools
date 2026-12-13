"""Trace load–deflection readings to the source CSV and regenerate a portable report."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import hashlib
import html
import io
import json
import math
from pathlib import Path
import tempfile


@dataclass(frozen=True)
class Unit:
    dimension: str
    si: str
    factor: float


UNITS = {
    "N": Unit("force", "N", 1.0),
    "mN": Unit("force", "N", 0.001),
    "kN": Unit("force", "N", 1000.0),
    "m": Unit("length", "m", 1.0),
    "cm": Unit("length", "m", 0.01),
    "mm": Unit("length", "m", 0.001),
    "µm": Unit("length", "m", 0.000001),
    "um": Unit("length", "m", 0.000001),
}
COLUMNS = ("trial", "load", "load_unit", "deflection", "deflection_unit")
AXES = {"load": "force", "deflection": "length"}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_method(data: bytes) -> dict:
    try:
        spec = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid method JSON: {exc}") from exc
    if not isinstance(spec, dict):
        raise ValueError("Method must be a JSON object.")
    for key in ("title", "method"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            raise ValueError(f"Method needs a nonempty string for {key}.")
    if type(spec.get("synthetic", False)) is not bool:
        raise ValueError("Method field synthetic must be true or false.")
    for axis, dimension in AXES.items():
        name = spec.get(f"{axis}_unit")
        unit = UNITS.get(name) if isinstance(name, str) else None
        if unit is None or unit.dimension != dimension:
            raise ValueError(f"Method {axis}_unit must identify a supported {dimension} unit.")
    exclusions = spec.get("exclusions", {})
    if not isinstance(exclusions, dict) or any(
        not key.strip() or not isinstance(reason, str) or not reason.strip()
        for key, reason in exclusions.items()
    ):
        raise ValueError("Each excluded trial needs a nonempty reason.")
    return spec


def _measurement(raw: dict, axis: str, spec: dict) -> tuple[float | None, dict, str | None]:
    label = raw[f"{axis}_unit"].strip()
    unit = UNITS.get(label)
    dimension = AXES[axis]
    event = {"field": axis, "input": raw[axis], "unit": label, "expected_unit": spec[f"{axis}_unit"]}
    issue = None
    if unit is None:
        issue = f"{axis}: unknown unit {label!r}."
    elif unit.dimension != dimension:
        issue = f"{axis}: {label!r} measures {unit.dimension}, expected {dimension}."
    if issue:
        return None, {**event, "action": "unusable", "reason": issue}, issue
    try:
        value = float(raw[axis])
        converted = value * unit.factor
        if not math.isfinite(converted) or (value != 0 and converted == 0):
            raise ValueError
    except (ValueError, OverflowError):
        issue = f"{axis}: reading {raw[axis]!r} is outside the supported numeric range."
        return None, {**event, "action": "unusable", "reason": issue}, issue
    if label != spec[f"{axis}_unit"]:
        issue = f"{axis}: row gives {label}, method declares {spec[f'{axis}_unit']}. Used the row unit."
    return converted, {**event, "action": "normalize", "factor": unit.factor,
                       "result": converted, "result_unit": unit.si}, issue


def _fit(rows: list[dict]) -> dict:
    result = {"n": len(rows), "trials": [r["trial"] for r in rows], "slope_m_per_N": None,
              "intercept_m": None, "r_squared": None, "unavailable_reason": None}
    if len(rows) < 2:
        return {**result, "unavailable_reason": "At least two usable trials are required."}
    x = [r["load_N"] for r in rows]
    y = [r["deflection_m"] for r in rows]
    if min(x) == max(x):
        return {**result, "unavailable_reason": "At least two different loads are required."}
    try:
        xm = math.fsum(x) / len(x)
        ym = math.fsum(y) / len(y)
        xx = math.fsum((v - xm) ** 2 for v in x)
        xy = math.fsum((a - xm) * (b - ym) for a, b in zip(x, y))
        yy = math.fsum((v - ym) ** 2 for v in y)
        slope = xy / xx
        offset = ym - slope * xm
        residuals = math.fsum(((b - ym) - slope * (a - xm)) ** 2 for a, b in zip(x, y))
        r2 = 1 - residuals / yy if yy else None
        if not all(math.isfinite(v) for v in (slope, offset)) or (r2 is not None and not math.isfinite(r2)):
            raise ArithmeticError
    except (ArithmeticError, ValueError):
        return {**result, "unavailable_reason": "Readings exceed the numeric range of the fit."}
    return {**result, "slope_m_per_N": slope, "intercept_m": offset, "r_squared": r2}


def _analyze(csv_data: bytes, method_data: bytes, csv_name: str, method_name: str) -> dict:
    spec = _read_method(method_data)
    reader = csv.reader(io.StringIO(csv_data.decode("utf-8-sig"), newline=""), strict=True)
    exclusions = spec.get("exclusions", {})
    rows, log, warnings = [], [], []
    trials = set()
    try:
        header = next(reader, [])
        if sorted(header) != sorted(COLUMNS):
            raise ValueError(f"CSV must contain exactly these headers: {', '.join(COLUMNS)}.")
        for values in _records(reader):
            start, end, cells = values
            if len(cells) != len(header):
                raise ValueError(f"CSV line {start} has {len(cells)} cells, expected {len(header)}.")
            raw = dict(zip(header, cells))
            trial = raw["trial"].strip()
            if not trial or trial in trials:
                raise ValueError(f"CSV line {start} needs a unique, nonempty trial ID.")
            trials.add(trial)
            source = {"file": csv_name, "line": start, "end_line": end}
            ref = {"trial": trial, "source": source}
            normalized = {}
            issues = []
            for axis in AXES:
                value, event, issue = _measurement(raw, axis, spec)
                normalized[axis] = value
                log.append({**ref, **event})
                if issue:
                    issues.append(issue)
                    warnings.append({**ref, "message": issue})
            reason = exclusions.get(trial)
            if reason:
                log.append({**ref, "action": "exclude_from_primary_fit", "reason": reason,
                            "decision_source": {"file": method_name, "field": ["exclusions", trial]}})
            status = "unusable" if None in normalized.values() else ("excluded" if reason else "included")
            rows.append({**ref, "raw": raw, "load_N": normalized["load"], "deflection_m": normalized["deflection"],
                         "status": status, "exclusion_reason": reason, "issues": issues})
    except csv.Error as exc:
        raise ValueError(f"Invalid CSV near line {reader.line_num}: {exc}") from exc
    missing = set(exclusions) - trials
    if missing:
        raise ValueError(f"Method excludes unknown trial(s): {', '.join(sorted(missing))}.")
    if not rows:
        raise ValueError("Readings CSV has no trials.")
    return {
        "format_version": 1,
        "title": spec["title"], "method": spec["method"], "synthetic": spec.get("synthetic", False),
        "declared_units": {axis: spec[f"{axis}_unit"] for axis in AXES},
        "inputs": {"readings": {"name": csv_name, "sha256": _sha(csv_data)},
                   "method": {"name": method_name, "sha256": _sha(method_data)}},
        "rows": rows, "transformations": log, "warnings": warnings,
        "fits": {"all_usable": _fit([r for r in rows if r["status"] != "unusable"]),
                 "included": _fit([r for r in rows if r["status"] == "included"])},
    }


def _records(reader):
    while True:
        start = reader.line_num + 1
        cells = next(reader, None)
        if cells is None:
            break
        if cells:
            yield start, reader.line_num, cells


def analyze(readings: Path, method: Path) -> dict:
    """Calculate the report from the exact bytes hashed in the returned provenance."""
    readings, method = Path(readings), Path(method)
    return _analyze(readings.read_bytes(), method.read_bytes(), readings.name, method.name)


def _number(value: float | None) -> str:
    return "—" if value is None else format(value, ".6g")


def _source(row: dict) -> str:
    src = row["source"]
    lines = str(src["line"]) if src["line"] == src["end_line"] else f"{src['line']}–{src['end_line']}"
    return f"{src['file']}:{lines}"


def summary(result: dict) -> str:
    label = " (synthetic)" if result["synthetic"] else ""
    lines = [f"LabTrace{label} — {result['title']}"]
    for row in result["rows"]:
        if row["exclusion_reason"]:
            lines.append(f"  Excluded {row['trial']} [{_source(row)}] — {row['exclusion_reason']}")
    for warning in result["warnings"]:
        lines.append(f"  Review {warning['trial']} [{_source(warning)}] — {warning['message']}")
    for key, title in (("all_usable", "All usable trials"), ("included", "After exclusions")):
        fit = result["fits"][key]
        description = (fit["unavailable_reason"] or
                       f"slope {_number(fit['slope_m_per_N'])} m/N, intercept {_number(fit['intercept_m'])} m")
        lines.append(f"  {title} (n={fit['n']}) — {description}")
    if "report_path" in result:
        lines.append(f"  Report: {result['report_path']}")
    return "\n".join(lines)


def _chart(result: dict) -> str:
    from decimal import Decimal

    points = [row for row in result["rows"] if row["status"] != "unusable"]
    if not points:
        return '<p>No trial has a usable load and deflection to plot.</p>'

    def decimal(value):
        return Decimal(str(value))

    def bounds(key):
        values = [decimal(row[key]) for row in points]
        lo, hi = min(values), max(values)
        pad = (hi - lo) / 18 if hi > lo else (abs(hi) or Decimal(1)) / 10
        return lo - pad, hi + pad

    x0, x1 = bounds("load_N")
    y0, y1 = bounds("deflection_m")

    def px(x):
        return 105 + (x - x0) * 600 / (x1 - x0)

    def py(y):
        return 260 - (y - y0) * 230 / (y1 - y0)

    pieces = ['<svg viewBox="0 0 740 325" role="group" aria-labelledby="plot-title plot-desc">',
              '<title id="plot-title">Deflection against applied load</title>',
              '<desc id="plot-desc">Measured points link to their source rows. Diamonds show excluded trials. '
              'The solid line is the fit after exclusions. The dashed line includes all usable trials.</desc>',
              '<defs><clipPath id="plot-area"><rect x="105" y="30" width="600" height="230"/></clipPath></defs>']
    for i in range(5):
        x = x0 + (x1 - x0) * i / 4
        y = y0 + (y1 - y0) * i / 4
        pieces.extend([
            f'<path class="grid" d="M{px(x):.2f},30 V260 M105,{py(y):.2f} H705"/>',
            f'<text x="{px(x):.2f}" y="282" text-anchor="middle">{x:.3g}</text>',
            f'<text x="94" y="{py(y) + 4:.2f}" text-anchor="end">{y:.3g}</text>',
        ])
    pieces.extend(['<text x="405" y="313" text-anchor="middle">Load (N)</text>',
                   '<text x="16" y="145" text-anchor="middle" transform="rotate(-90 16 145)">Deflection (m)</text>',
                   '<g clip-path="url(#plot-area)">'])
    for key, style in (("included", "primary-fit"), ("all_usable", "all-fit")):
        fit = result["fits"][key]
        if fit["slope_m_per_N"] is None:
            continue
        domain = [decimal(row["load_N"]) for row in points
                  if key == "all_usable" or row["status"] == "included"]
        left, right = min(domain), max(domain)
        slope, intercept = decimal(fit["slope_m_per_N"]), decimal(fit["intercept_m"])
        pieces.append(f'<path class="{style}" d="M{px(left):.2f},{py(slope * left + intercept):.2f} '
                      f'L{px(right):.2f},{py(slope * right + intercept):.2f}"/>')
    pieces.append('</g>')
    for row in points:
        cx, cy = px(decimal(row["load_N"])), py(decimal(row["deflection_m"]))
        label = html.escape(f"{row['trial']} · {_source(row)} · {_number(row['deflection_m'])} m")
        if row["status"] == "excluded":
            mark = f'<path class="drop" d="M{cx:.2f},{cy - 6:.2f} l6,6 -6,6 -6,-6 Z"/>'
        else:
            mark = f'<circle class="point" cx="{cx:.2f}" cy="{cy:.2f}" r="5"/>'
        pieces.append(f'<a href="#row-{row["source"]["line"]}" aria-label="{label}"><title>{label}</title>{mark}</a>')
    return ''.join(pieces) + '</svg>'


STYLE = """
:root {color-scheme:light;font:16px/1.5 system-ui,sans-serif;color:#202b2a;background:#f4f5f1}
* {box-sizing:border-box} body {max-width:960px;margin:auto;padding:32px 18px}
header,section {background:white;border:1px solid #d4ded7;border-radius:10px;padding:20px 24px;margin-bottom:16px}
h1 {font-size:clamp(1.65rem,4vw,2.45rem);line-height:1.15;margin:.35rem 0 1rem}
h2 {font-size:1.2rem;margin:0 0 .8rem} p {margin:.4rem 0} .flag {font-weight:650;color:#235c50}
.scroll {overflow-x:auto} table {width:100%;border-collapse:collapse;font-size:.9rem}
th,td {padding:.45rem .6rem;text-align:left;vertical-align:top;border-bottom:1px solid #e2e7e3}
th {color:#354840} tr:target {background:#fff3c2} code {overflow-wrap:anywhere;font-size:.85em}
svg {display:block;width:100%;min-width:480px;height:auto} svg text {font:13px system-ui;fill:#354840}
.grid {stroke:#dee5e0;fill:none} .primary-fit {stroke:#08634e;stroke-width:3;fill:none}
.all-fit {stroke:#92501c;stroke-width:2;stroke-dasharray:7 5;fill:none}
.point {fill:#08634e;stroke:white;stroke-width:1} .drop {fill:#fff;stroke:#92501c;stroke-width:2}
a:focus .point,a:focus .drop {stroke:#171717;stroke-width:3} summary {cursor:pointer}
dt {font-weight:600} dd {margin:0 0 .5rem} .key {font-size:.89rem;color:#42544a}
@media print {body {background:white;padding:0} section,header {border:0} .scroll {overflow:visible}}
"""


def _table(headings, body) -> str:
    cells = ''.join(f'<th scope="col">{html.escape(h)}</th>' for h in headings)
    return (f'<div class="scroll"><table><thead><tr>{cells}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def _html(result: dict) -> str:
    escape = html.escape
    title = escape(result["title"])
    label = "LabTrace · Synthetic experiment" if result["synthetic"] else "LabTrace"
    units = result["declared_units"]
    blocks = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
              '<meta name="viewport" content="width=device-width,initial-scale=1">',
              f'<title>{title} · LabTrace</title><style>{STYLE}</style></head><body><main>',
              f'<header><p class="flag">{label}</p><h1>{title}</h1><p>{escape(result["method"])}</p>',
              f'<p>Declared units: load in {escape(units["load"])}, deflection in {escape(units["deflection"])}.</p></header>']
    if result["warnings"]:
        blocks.append('<section><h2>Readings to review</h2><ul>')
        for item in result["warnings"]:
            blocks.append(f'<li><a href="#row-{item["source"]["line"]}">{escape(item["trial"])} · '
                          f'{escape(_source(item))}</a> — {escape(item["message"])}</li>')
        blocks.append('</ul></section>')
    blocks.extend(['<section><h2>Load–deflection graph</h2><div class="scroll">', _chart(result), '</div>',
                   '<p class="key">Select a point to see the raw reading. Circles are included trials. '
                   'Diamonds are excluded trials. The solid line shows the fit after exclusions. '
                   'The dashed line includes all usable trials.</p></section>',
                   '<section><h2>Linear fit</h2><p>Ordinary least squares, deflection = slope × load + intercept.</p>'])
    fits = []
    for key, name in (("all_usable", "All usable trials"), ("included", "After exclusions")):
        fit = result["fits"][key]
        description = escape(fit["unavailable_reason"] or ", ".join(fit["trials"]))
        fits.append(f'<tr><th scope="row">{name}</th><td>{fit["n"]}</td>'
                    f'<td>{_number(fit["slope_m_per_N"])}</td><td>{_number(fit["intercept_m"])}</td>'
                    f'<td>{_number(fit["r_squared"])}</td><td>{description}</td></tr>')
    blocks.extend([_table(("Fit", "Trials", "Slope (m/N)", "Intercept (m)", "R²", "Trials or reason"), fits),
                   '</section><section><h2>Raw readings and exclusions</h2>'])
    data_rows = []
    for row in result["rows"]:
        raw = row["raw"]
        notes = [row["status"].capitalize(), *row["issues"]]
        if row["exclusion_reason"]:
            notes.append(f'Exclusion from primary fit: {row["exclusion_reason"]}')
        data_rows.append(f'<tr id="row-{row["source"]["line"]}"><th scope="row">{escape(row["trial"])}</th>'
                         f'<td>{escape(_source(row))}</td><td>{escape(raw["load"])} {escape(raw["load_unit"])}</td>'
                         f'<td>{escape(raw["deflection"])} {escape(raw["deflection_unit"])}</td>'
                         f'<td>{_number(row["load_N"])}</td><td>{_number(row["deflection_m"])}</td>'
                         f'<td>{escape(" · ".join(notes))}</td></tr>')
    blocks.extend([_table(("Trial", "Source", "Raw load", "Raw deflection", "N", "m", "Decision"), data_rows),
                   '</section><section><h2>Transformation log</h2><ol>'])
    for event in result["transformations"]:
        if event["action"] == "normalize":
            action = (f'{event["field"]}: {event["input"]} {event["unit"]} × {_number(event["factor"])}'
                      f' → {_number(event["result"])} {event["result_unit"]}')
        elif event["action"] == "exclude_from_primary_fit":
            source = event["decision_source"]
            action = f'{source["file"]} → exclusions[{event["trial"]!r}]: {event["reason"]}'
        else:
            action = event["reason"]
        blocks.append(f'<li><a href="#row-{event["source"]["line"]}">{escape(event["trial"])}</a>'
                      f' — {escape(action)}</li>')
    blocks.append('</ol></section><section><h2>Source fingerprints</h2><dl>')
    for info in result["inputs"].values():
        blocks.append(f'<dt>{escape(info["name"])}</dt><dd>SHA-256 <code>{info["sha256"]}</code></dd>')
    blocks.append('</dl><p>From the exported directory, run <code>python3 regenerate.py rebuilt</code> '
                  'to verify the inputs and reproduce this report.</p></section></main></body></html>')
    return '\n'.join(blocks) + '\n'


def _json(data: dict) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()


REPLAY_INFO = """LabTrace portable report

Open report.html in a browser. The graph, fit, and source rows are in that file.
analysis.json records the per-row transformations, fit inputs, and SHA-256 hashes.

To replay with Python 3.10+ and its standard library, from this directory run:

    python3 regenerate.py rebuilt

The script verifies inputs/readings.csv and inputs/method.json against manifest.json
before computing both fits. rebuilt/report.html and rebuilt/analysis.json are the
regenerated outputs. On the same Python runtime their bytes match the originals.
"""


def _write_bundle(directory: Path, files: dict[str, bytes]) -> None:
    directory = directory.absolute()
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise ValueError(f"Choose an output directory: {directory}")
    if directory.exists() and any(directory.iterdir()):
        # Repeating the same export is harmless. Never replace an edited report or input.
        if all((directory / name).is_file() and (directory / name).read_bytes() == data
               for name, data in files.items()):
            return
        raise ValueError(f"Output directory contains different files: {directory}. Choose a new directory.")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory.parent) as tmp:
        staging = Path(tmp) / "bundle"
        staging.mkdir()
        for name, data in files.items():
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        # On POSIX a directory rename may only replace an empty directory. A
        # concurrently populated destination remains intact.
        if directory.exists() and not any(directory.iterdir()):
            # Directory replacement on Windows requires a missing destination.
            directory.rmdir()
        staging.rename(directory)


def _bundle(readings: bytes, method: bytes, names: tuple[str, str], destination: Path) -> dict:
    result = _analyze(readings, method, *names)
    files = {"inputs/readings.csv": readings, "inputs/method.json": method,
             "manifest.json": _json(result["inputs"]), "analysis.json": _json(result),
             "report.html": _html(result).encode(), "REPRODUCE.txt": REPLAY_INFO.encode(),
             "regenerate.py": Path(__file__).read_bytes()}
    _write_bundle(destination, files)
    return {**result, "report_path": str((destination / "report.html").absolute()),
            "bundle_path": str(destination.absolute())}


def export(readings: Path, method: Path, output_dir: Path) -> dict:
    """Export captured raw bytes, machine-readable analysis, HTML and a standalone regenerator."""
    readings, method = Path(readings), Path(method)
    return _bundle(readings.read_bytes(), method.read_bytes(), (readings.name, method.name), Path(output_dir))


def _replay() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Verify a LabTrace bundle and regenerate it offline.")
    parser.add_argument("output", type=Path, help="new or empty destination directory")
    args = parser.parse_args()
    base = Path(__file__).resolve().parent
    try:
        manifest = json.loads((base / "manifest.json").read_bytes())
        readings = (base / "inputs/readings.csv").read_bytes()
        method = (base / "inputs/method.json").read_bytes()
        for key, data in (("readings", readings), ("method", method)):
            if _sha(data) != manifest[key]["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {key}.")
        names = manifest["readings"]["name"], manifest["method"]["name"]
        print(summary(_bundle(readings, method, names, args.output)))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.exit(1, f"LabTrace: {exc}\n")


if __name__ == "__main__":
    _replay()
