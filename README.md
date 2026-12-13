# Study Tools

Three local tools for a student revising for exams or writing up an experiment. The CLI quotes the timetable, accounts for revision that cannot fit, and lets a teacher reproduce a graph from the readings. Every included example is synthetic. No account, API key, calendar login or model download is required.

## Run a lab in under a minute

To inspect the example immediately, [download the synthetic lab bundle](https://github.com/ikarusai/study-tools/releases/download/v0.1.0/lab-demo.zip), unzip it, and open `report.html`. To generate it yourself with Git and Python 3.10 or later:

```sh
git clone https://github.com/ikarusai/study-tools.git
cd study-tools
python3 -m studytools demo lab
```

Open **study-demo/report.html**. Select a plotted point to inspect the raw reading behind it. Compare the two fitted lines, then check the reason given for the excluded trial. The report, readings, method, and regeneration script travel together. This demo runs offline after cloning and uses only the Python standard library.

## Run all three

From the repository root on macOS or Linux:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
study-tools demo
```

On Windows, activate with `.venv\Scripts\Activate.ps1` in PowerShell. If you already use uv, `uv run --python 3.12 study-tools demo` creates the environment and runs the suite. Installing dependencies requires internet access or a local wheel cache. All analyses run locally after installation.

| Tool | Try it | What to inspect |
| --- | --- | --- |
| Syllabus Diff | `study-tools demo diff` | The added paper and conflicting room each have a source. A missing row stays in review. |
| Revision Budget | `study-tools demo plan` | See which blocks fit, the reason for each deferral and the effect of offering one extra hour. |
| LabTrace | `study-tools demo lab` | Compare fits before and after the recorded exclusion. Follow readings through unit conversion to the graph. |

## Bring your own inputs

```sh
study-tools diff earlier.pdf revised.pdf --notice update.pdf
study-tools plan topics.csv calendar.csv --ics commitments.ics --json > plan.json
study-tools lab readings.csv method.json --out my-lab
```

To replan, pass `--previous plan.json --missed BLOCK_ID` to the same plan command using a block ID from the first result. Keep your own files outside the example folders. Each command supports `--json`, including individual demos.

Read the input formats and worked examples for [Syllabus Diff](docs/syllabus.md), [Revision Budget](docs/revision.md) and [LabTrace](docs/lab.md).

## Ask an assistant about a result

The optional [MCP server](docs/mcp.md) exposes the same Python analyses to compatible Claude and ChatGPT configurations. It serves the bundled synthetic examples by default. The assistant can explain a source conflict, a scheduling trade-off or a fit using the values returned by the tools.

## Verify the release

```sh
python -m pip install -e '.[test]'
python -m pytest -q
```

The tests exercise the calculations, ambiguity handling, fixed commitments, regeneration, and the MCP protocol. [MIT license](LICENSE).
