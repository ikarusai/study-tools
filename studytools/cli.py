"""The command-line entry point. Each analysis loads only its own dependencies."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

EXAMPLES = Path(__file__).with_name("examples")


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="study-tools", description="Compare exam documents, budget revision time, and reproduce a lab graph.")
    commands = cli.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="run the bundled synthetic examples")
    demo.add_argument("example", nargs="?", choices=["all", "diff", "plan", "lab"], default="all")
    demo.add_argument("--out", type=Path, default=Path("study-demo"), help="lab bundle destination (default: study-demo)")

    diff = commands.add_parser("diff", help="compare two syllabus versions and follow-up notices")
    diff.add_argument("earlier", type=Path)
    diff.add_argument("revised", type=Path)
    diff.add_argument("--notice", type=Path, nargs="+", action="extend", default=[], metavar="FILE")

    plan = commands.add_parser("plan", help="schedule revision around exams and fixed commitments")
    plan.add_argument("topics", type=Path)
    plan.add_argument("calendar", type=Path)
    plan.add_argument("--ics", type=Path, help="read fixed commitments from a calendar export")
    plan.add_argument("--previous", type=Path, help="plan JSON from an earlier run")
    plan.add_argument("--missed", nargs="+", action="extend", default=[], metavar="BLOCK_ID")

    lab = commands.add_parser("lab", help="trace load and deflection readings and compare fits")
    lab.add_argument("readings", type=Path)
    lab.add_argument("method", type=Path)
    lab.add_argument("--out", type=Path, help="export the HTML report and regeneration bundle here")

    for subcommand in (diff, plan, lab, demo):
        subcommand.add_argument("--json", action="store_true", help="emit machine-readable results")

    mcp = commands.add_parser("mcp", help="serve the analyses to an MCP client")
    mcp.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    mcp.add_argument("--data-dir", type=Path, default=EXAMPLES, help="directory of inputs shared with clients (default: synthetic samples)")
    mcp.add_argument("--port", type=int, default=8000, help="loopback HTTP port")
    mcp.add_argument("--public-host", help="HTTPS hostname forwarded by your reverse proxy")
    return cli


def render(title, result, summary, as_json):
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        if title:
            print(title)
        print(summary(result))


def demo(args):
    reports = {}
    if args.example in ("all", "diff"):
        from . import syllabus
        source = EXAMPLES / "syllabus"
        result = syllabus.compare(source / "earlier.pdf", source / "revised.pdf", [source / "notice.pdf"])
        reports["diff"] = ("Syllabus Diff", result, syllabus.summary)
    if args.example in ("all", "plan"):
        from . import revision
        source = EXAMPLES / "revision"
        result = revision.plan(source / "topics.csv", source / "calendar.csv", ics=source / "commitments.ics")
        reports["plan"] = ("Revision Budget", result, revision.summary)
    if args.example in ("all", "lab"):
        from . import lab
        source = EXAMPLES / "lab"
        result = lab.export(source / "readings.csv", source / "method.json", args.out)
        reports["lab"] = (None, result, lab.summary)

    if args.json:
        # A single example has precisely the same schema as its standalone command.
        output = {key: entry[1] for key, entry in reports.items()} if args.example == "all" else reports[args.example][1]
        print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print("Synthetic examples\n")
        for index, entry in enumerate(reports.values()):
            if index:
                print()
            render(*entry, False)


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "demo":
            demo(args)
        elif args.command == "diff":
            from . import syllabus
            result = syllabus.compare(args.earlier, args.revised, args.notice)
            render("Syllabus Diff", result, syllabus.summary, args.json)
        elif args.command == "plan":
            from . import revision
            previous = None
            if args.previous:
                previous = json.loads(args.previous.read_text(encoding="utf-8"))
                if not isinstance(previous, dict):
                    raise ValueError("--previous must be a plan JSON object")
            result = revision.plan(args.topics, args.calendar, ics=args.ics, previous=previous, missed=args.missed)
            render("Revision Budget", result, revision.summary, args.json)
        elif args.command == "lab":
            from . import lab
            result = lab.export(args.readings, args.method, args.out) if args.out else lab.analyze(args.readings, args.method)
            render(None, result, lab.summary, args.json)
        elif args.command == "mcp":
            from .mcp_server import create_server
            server = create_server(args.data_dir, args.port, args.public_host)
            server.run(transport=args.transport)
    except ModuleNotFoundError as exc:
        dependency = {"pdfplumber": ".", "ortools": ".", "icalendar": ".", "mcp": ".[mcp]"}.get(exc.name)
        if dependency is None:
            raise
        print(f"Missing {exc.name}. From the project directory, run: python -m pip install '{dependency}'", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"study-tools: {exc}", file=sys.stderr)
        return 2
    return 0
