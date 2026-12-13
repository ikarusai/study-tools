# Revision Budget

The synthetic week contains six hours of revision. Dinner, sleep and a choir rehearsal leave four hours free. The plan covers Forces, Moments and Waves. It defers two Circuits blocks and two Optics blocks. The optional Thursday hour buys both Circuits blocks.

From the repository root after installation, run

```sh
D=studytools/examples/revision
study-tools plan "$D/topics.csv" "$D/calendar.csv" --ics "$D/commitments.ics"
```

## Enter a week

Use UTF-8 CSV files with the headers below. Times have minute precision. Use one local clock throughout. If an imported event has a time zone, use one explicit UTC offset throughout the CSVs, such as `2027-05-10T17:00+04:00`. Convert a week spanning a daylight-saving change to UTC first.

| Topic column | Value |
| --- | --- |
| `id` | Unique letters, numbers, `-` or `_`. Used in prerequisites and session IDs. |
| `topic` | Display name. |
| `score_percent` | Latest topic score, a whole number from 0 to 100. Lower scores receive priority when time is scarce. |
| `minutes` | Requested revision time in multiples of 30. Each block covers part of a topic. |
| `exam` | ISO local date and time or date. A date alone sets the deadline to the start of that date. Use a full timestamp with offset-aware CSVs. |
| `prerequisites` | Zero or more topic IDs separated by `\|`. All blocks for each prerequisite must finish before a dependent topic starts. |

The calendar CSV has four columns, `kind,label,start,end`. Use `free` for a window you can study in, `fixed` for a protected commitment and `extra` for an optional window you might release. Free windows can overlap fixed commitments. The solver merges overlapping availability and subtracts all fixed time before creating 30-minute slots, starting at the beginning of each continuous segment. It drops fragments shorter than one session. A first plan uses the dates in your files, so enter upcoming free windows.

Pass a local `.ics` snapshot to add read-only fixed commitments. Timed events require an end or duration. All-day events block whole days. Transparent and cancelled single events leave time available. Expand recurring events and overrides to individual occurrences before import. A recurrence, unsupported free/busy component, scheduling message or unresolved event time stops the import with an explanation.

## Read a plan

The planner first maximizes covered minutes. Among plans with equal coverage, it keeps as many existing sessions in place as possible during replanning. It then prefers weaker topics and uses early slots to break ties. Each deferred block has its own ID, duration and reason based on the selected plan. A partial topic contributes the minutes actually scheduled.

The extra-hour comparison runs the same solver with up to two additional slots drawn from declared `extra` windows. Those slots can be on different days. It reports gained minutes, added blocks and any moved or displaced sessions. If the windows contain fewer than 60 usable extra minutes, the comparison reports that an extra hour is unavailable.

## Replan after a missed session

Save the output before replanning. Quote IDs containing `#` so the command works across shells.

```sh
D=studytools/examples/revision
study-tools plan "$D/topics.csv" "$D/calendar.csv" --ics "$D/commitments.ics" --json > week.json
study-tools plan "$D/topics.csv" "$D/calendar.csv" --ics "$D/commitments.ics" \
  --previous week.json --missed 'forces#1'
```

List every missed session through the most recent one. Its end becomes the new planning cutoff. The planner counts earlier unreported sessions as completed, returns elapsed sessions with unmet prerequisites to the budget, and places future sessions after the cutoff. A missed block can return in a different future slot. The result lists future sessions retained, moved and newly deferred. Save the new JSON to replan again. The input-file hashes must match the saved plan. Start a fresh plan if you edit the underlying week.

The solver is [OR-Tools CP-SAT](https://developers.google.com/optimization/cp/cp_solver/).
