# Connect an assistant

Activate the project virtual environment and run `python -m pip install '.[mcp]'`. Both transports serve the same four read-only tools. With default settings, calling any analysis without arguments runs its bundled synthetic example.

| Tool | Inputs |
| --- | --- |
| `list_study_files` | Lists the relative paths the server can read. |
| `syllabus_diff` | Earlier and revised documents and an optional list of notices. |
| `revision_budget` | Topic and calendar CSVs, optional ICS file, previous plan object and missed block IDs. |
| `lab_trace` | A readings CSV and a method JSON. Returns values, hashes, fits and trace data. Use the local CLI to export the report. |

Try asking “Run Syllabus Diff on the example. Quote both sources for the room conflict and tell me what still needs confirmation.”

## Claude with a local stdio client

Configure your local MCP client to launch the installed executable. For a Claude Desktop installation that supports local MCP servers, add the entry below to its MCP server configuration and restart the client. Replace the example executable with the full path returned by `command -v study-tools` (PowerShell: `(Get-Command study-tools).Source`). [MCP Python SDK local client guide](https://py.sdk.modelcontextprotocol.io/get-started/real-host/)

```json
{
  "mcpServers": {
    "study-tools": {
      "command": "/absolute/path/to/.venv/bin/study-tools",
      "args": ["mcp"]
    }
  }
}
```

For your own files, append `"--data-dir", "/absolute/path/to/study-inputs"` to the arguments. Use a dedicated input directory. Clients that can reach the server can list and analyze supported files under that directory. File names refer to the server's disk.

## ChatGPT and Claude with remote connectors

Run `study-tools mcp --transport streamable-http`. The endpoint listens at `http://127.0.0.1:8000/mcp`. Connecting a cloud client requires a reachable endpoint. Front the synthetic server with your HTTPS reverse proxy and add `--public-host study.example.edu` using your actual hostname. Point the proxy to the loopback port and preserve the `/mcp` path. The included server has no authentication. Use only the synthetic data on a public endpoint.

- In an eligible ChatGPT workspace, add a custom MCP server in Plugins, provide the HTTPS endpoint (or a configured Secure MCP Tunnel), review the discovered tools, and install it. Workspace permissions apply. [OpenAI connection guide](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)
- In a Claude setup with remote connectors, add a custom connector using the same HTTPS endpoint and enable it in the conversation. [Claude connector guide](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)

The integration tests initialize an MCP client, list tools and call them over stdio and loopback Streamable HTTP. Account-specific installation and a public MCP deployment are separate steps.
