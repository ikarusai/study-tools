# LabTrace

From the repository root, run the synthetic experiment with the Python standard library.

```sh
python3 -m studytools demo lab --out study-demo
```

Open `study-demo/report.html`. Select a plotted point to jump to its raw CSV row. Trial T04 records metres where the method declares millimetres. Its explicit row unit gives 0.006 m. Trial T05 records a simulated clamp slip. The slope changes from 0.00238286 m/N for all six usable trials to 0.00200270 m/N for the five retained trials.

## Supply readings

```sh
study-tools lab readings.csv method.json --out my-report
```

Omit `--out` to inspect the result in the terminal. Add `--json` for the full analysis. The CSV needs the five headers below, in any order. Trial IDs must be unique. Each reading needs its own explicit unit.

```csv
trial,load,load_unit,deflection,deflection_unit
T01,0,N,0.1,mm
T02,1,N,2.0,mm
```

The method file describes the procedure, expected units, and the reason for each exclusion.

```json
{
  "title": "Synthetic cantilever example",
  "synthetic": true,
  "method": "Apply each load at the free end and measure vertical displacement.",
  "load_unit": "N",
  "deflection_unit": "mm",
  "exclusions": {}
}
```

Supported force units are N, mN, and kN. Supported length units are m, cm, mm, µm, and um. LabTrace converts valid measurements into N and m. It flags any difference between the recorded unit and the declared unit, and uses the recorded unit when its dimension matches. A missing or unknown unit, an incompatible dimension, or an invalid number leaves the raw row visible and removes it from both fits. An intentional exclusion, such as `"T05": "The clamp slipped"`, removes a usable trial from the primary fit only.

Both fits use unweighted ordinary least squares with a free intercept. A fit needs at least two distinct loads. A constant deflection has undefined R². The graph and coefficients report the observed relationship over the measured range.

## Reproduce an export

A bundle includes the exact source bytes under `inputs/`, their SHA-256 digests in `manifest.json`, the full transformation log and fit inputs in `analysis.json`, and the self-contained HTML report. Raw row citations use physical CSV line numbers, counting the header as line 1.

```sh
cd study-demo
python3 regenerate.py rebuilt
```

The bundled script verifies both hashes and regenerates the entire bundle using only Python. Running it with the same Python runtime gives byte-identical HTML and JSON. To process edited inputs, run the ordinary `study-tools lab` command with a new output directory. An identical export is safe to repeat. An existing directory with conflicting contents is preserved.
