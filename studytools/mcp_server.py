"""A read-only MCP adapter for the same analyses used by the CLI."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from . import lab, revision, syllabus
from .cli import EXAMPLES

DOCUMENT = {".csv", ".pdf", ".txt"}
INPUT_TYPES = DOCUMENT | {".ics", ".json"}
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def create_server(data_dir: Path, port: int = 8000, public_host: str | None = None) -> FastMCP:
    root = data_dir.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("--data-dir must be a directory")
    if not 1 <= port <= 65535:
        raise ValueError("--port must be between 1 and 65535")
    bundled = root == EXAMPLES.resolve()
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    if public_host:
        if not re.fullmatch(r"[a-zA-Z0-9.-]+", public_host):
            raise ValueError("--public-host expects a hostname such as study.example.edu")
        hosts.append(public_host)
        origins.append(f"https://{public_host}")

    server = FastMCP(
        "Study Tools",
        instructions="Use the computed results to answer questions. Cite source rows or pages, preserve unresolved conflicts and literal period labels, and show deferred blocks and unit warnings.",
        host="127.0.0.1", port=port, stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins),
    )

    def source(name: str, extensions: set[str]) -> Path:
        path = Path(name)
        if path.is_absolute() or not path.parts or any(part.startswith(".") for part in path.parts):
            raise ValueError("Use a relative file name returned by list_study_files")
        resolved = (root / path).resolve()
        if not resolved.is_relative_to(root) or any(part.startswith(".") for part in resolved.relative_to(root).parts):
            raise ValueError("File is outside the shared inputs")
        if resolved.suffix.lower() not in extensions or not resolved.is_file():
            raise ValueError(f"Input unavailable or unsupported: {name}")
        return resolved

    @server.tool(annotations=READ_ONLY)
    def list_study_files() -> dict[str, Any]:
        """List relative input file names available on this server. Default files are synthetic."""
        names = []
        for directory, folders, files in os.walk(root):
            folders[:] = [name for name in folders if not name.startswith(".")]
            for filename in files:
                path = Path(directory) / filename
                if not filename.startswith(".") and path.suffix.lower() in INPUT_TYPES and path.is_file() and not path.is_symlink():
                    names.append(path.relative_to(root).as_posix())
        return {"files": sorted(names)}

    @server.tool(annotations=READ_ONLY)
    def syllabus_diff(earlier: str = "syllabus/earlier.pdf", revised: str = "syllabus/revised.pdf", notices: list[str] | None = None) -> dict[str, Any]:
        """Compare documents and cite each change. No arguments runs the packaged timetable with its follow-up notice. For custom documents pass relative names and any notices."""
        if notices is None:
            notices = ["syllabus/notice.pdf"] if bundled and (earlier, revised) == ("syllabus/earlier.pdf", "syllabus/revised.pdf") else []
        return syllabus.compare(source(earlier, DOCUMENT), source(revised, DOCUMENT), [source(name, DOCUMENT) for name in notices])

    @server.tool(annotations=READ_ONLY)
    def revision_budget(topics: str = "revision/topics.csv", calendar: str = "revision/calendar.csv", ics: str | None = None,
                        previous: dict | None = None, missed: list[str] | None = None) -> dict[str, Any]:
        """Plan revision and price an extra hour. No arguments runs the synthetic week including its fixed ICS event. For a missed session pass the previous plan object and block IDs."""
        # A blank string explicitly disables the example's ICS event.
        if bundled and ics is None and (topics, calendar) == ("revision/topics.csv", "revision/calendar.csv"):
            ics = "revision/commitments.ics"
        return revision.plan(source(topics, {".csv"}), source(calendar, {".csv"}), ics=source(ics, {".ics"}) if ics else None,
                             previous=previous, missed=missed)

    @server.tool(annotations=READ_ONLY)
    def lab_trace(readings: str = "lab/readings.csv", method: str = "lab/method.json") -> dict[str, Any]:
        """Analyze readings and method. Explain both fits with their source rows, unit conversions and exclusions. For an HTML bundle use the local lab command."""
        return lab.analyze(source(readings, {".csv"}), source(method, {".json"}))

    return server
