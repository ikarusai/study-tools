"""Check that users and MCP clients receive the same analysis through the installed entry points."""
import asyncio
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

EXPECTED_TOOLS = {"list_study_files", "syllabus_diff", "revision_budget", "lab_trace"}
SOURCE = Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-m", "studytools"]


async def check_client(transport, expected):
    async with transport as streams:
        async with ClientSession(*streams[:2]) as session:
            await session.initialize()
            metadata = await session.list_tools()
            assert {tool.name for tool in metadata.tools} == EXPECTED_TOOLS
            assert all(tool.annotations.readOnlyHint for tool in metadata.tools)
            listing = await session.call_tool("list_study_files", {})
            assert not listing.isError
            assert "syllabus/notice.pdf" in listing.structuredContent["files"]
            for name, reference in expected.items():
                result = await session.call_tool(name, {})
                assert not result.isError, result.content
                assert result.structuredContent == reference
            outside = await session.call_tool("lab_trace", {"readings": "../readings.csv"})
            assert outside.isError


def test_mcp_transports_match_cli(tmp_path):
    result = subprocess.run([*CLI, "demo", "--json", "--out", str(tmp_path / "lab")], capture_output=True, text=True, check=True)
    sections = json.loads(result.stdout)
    for key in ("report_path", "bundle_path"):
        del sections["lab"][key]
    expected = dict(syllabus_diff=sections["diff"], revision_budget=sections["plan"], lab_trace=sections["lab"])
    asyncio.run(check_client(stdio_client(StdioServerParameters(command=sys.executable, args=["-m", "studytools", "mcp"])), expected))

    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        port = available.getsockname()[1]
    process = subprocess.Popen([*CLI, "mcp", "--transport", "streamable-http", "--port", str(port)])
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            assert process.poll() is None, "MCP HTTP server exited before startup"
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            raise AssertionError("MCP HTTP server startup timed out")
        asyncio.run(check_client(streamable_http_client(f"http://127.0.0.1:{port}/mcp"), expected))
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_no_site_packages_lab_demo_and_replay(tmp_path):
    # -S disables site-packages, including the MCP SDK and all numerical dependencies.
    bundle = tmp_path / "lab"
    subprocess.run([sys.executable, "-S", "-m", "studytools", "demo", "lab", "--out", str(bundle)], cwd=SOURCE, check=True)
    regenerated = tmp_path / "regenerated"
    subprocess.run([sys.executable, "-S", str(bundle / "regenerate.py"), str(regenerated)], cwd=tmp_path, check=True)
    for name in ("report.html", "analysis.json"):
        assert (bundle / name).read_bytes() == (regenerated / name).read_bytes()


def test_custom_inputs_do_not_inherit_demo_notice_or_event(tmp_path):
    import shutil

    for name in ("syllabus/earlier.pdf", "syllabus/revised.pdf", "revision/topics.csv", "revision/calendar.csv"):
        output = tmp_path / name
        output.parent.mkdir(exist_ok=True)
        shutil.copyfile(SOURCE / "studytools/examples" / name, output)

    async def custom_calls():
        params = StdioServerParameters(command=sys.executable, args=["-m", "studytools", "mcp", "--data-dir", str(tmp_path)])
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
            await session.initialize()
            for tool in ("syllabus_diff", "revision_budget"):
                result = await session.call_tool(tool, {})
                assert not result.isError, result.content
                assert result.structuredContent
    asyncio.run(custom_calls())
