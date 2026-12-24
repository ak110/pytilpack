import asyncio
import contextlib
import http.server
import json
import pathlib
import re
import sys
import threading
from collections.abc import Iterator

import mcp
import mcp.client.stdio
import mcp.client.streamable_http
import pytest

import pytilpack.cli.mcp
import pytilpack.functools
import pytilpack.htmlrag


@pytest.fixture(name="page_url")
def _page_url() -> Iterator[str]:

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            headers = {name: self.headers[name] for name in ("Accept", "User-Agent")}
            body = f"MCP fixture page {json.dumps(headers)}".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()


def _assert_fetch_result(result: mcp.types.CallToolResult, accept: str, user_agent: str) -> None:
    assert not result.is_error
    headers = json.dumps({"Accept": accept, "User-Agent": user_agent})
    assert [item.text for item in result.content if item.type == "text"] == [f"MCP fixture page {headers}"]


@pytest.mark.asyncio
async def test_mcp_stdio_fetch_url(page_url: str, tmp_path: pathlib.Path) -> None:
    params = mcp.client.stdio.StdioServerParameters(
        command=sys.executable,
        args=["-m", "pytilpack.cli.main", "mcp", "--transport", "stdio"],
        cwd=pathlib.Path(__file__).parents[2],
    )
    async with contextlib.AsyncExitStack() as stack:
        log = tmp_path / "mcp.log"
        stderr = stack.enter_context(log.open("w", encoding="utf-8"))
        read_stream, write_stream = await stack.enter_async_context(mcp.client.stdio.stdio_client(params, errlog=stderr))
        session = await stack.enter_async_context(mcp.ClientSession(read_stream, write_stream))
        await session.initialize()
        result = await session.call_tool("fetch_url", {"url": page_url + "?token=private-query"})
        failure = await session.call_tool("fetch_url", {"url": "invalid://private-query"})
    _assert_fetch_result(result, pytilpack.htmlrag.DEFAULT_ACCEPT, pytilpack.htmlrag.get_default_user_agent())
    assert any(item.type == "text" and item.text.startswith("Error: ") for item in failure.content)
    logged = log.read_text(encoding="utf-8")
    assert "URLの取得に失敗しました" in logged
    assert "private-query" not in logged


@pytest.mark.asyncio
async def test_mcp_http_fetch_url(page_url: str) -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "pytilpack.cli.main",
        "mcp",
        "--transport",
        "http",
        "--host",
        "127.0.0.1",
        "--port",
        "0",
        cwd=pathlib.Path(__file__).parents[2],
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stderr is not None
    startup: list[str] = []
    try:
        try:
            async with asyncio.timeout(30):
                while line_bytes := await process.stderr.readline():
                    line = line_bytes.decode("utf-8", errors="replace")
                    startup.append(line)
                    plain = re.sub(r"\x1b\[[0-9;]*m", "", line)
                    if match := re.search(r"Uvicorn running on http://127\.0\.0\.1:([1-9][0-9]*)", plain):
                        port = int(match[1])
                        break
                else:
                    raise AssertionError(f"MCPサーバーが終了した: {''.join(startup)}")
        except TimeoutError as exc:
            raise AssertionError(f"MCPサーバーの起動完了を確認できない: {''.join(startup)}") from exc
        assert port != 8000, "--portが無視され、既定のポートで待ち受けた"

        async with asyncio.timeout(30), contextlib.AsyncExitStack() as stack:
            read_stream, write_stream = await stack.enter_async_context(
                mcp.client.streamable_http.streamable_http_client(f"http://127.0.0.1:{port}/mcp")
            )
            session = await stack.enter_async_context(mcp.ClientSession(read_stream, write_stream))
            await session.initialize()
            result = await session.call_tool("fetch_url", {"url": page_url, "accept": "text/plain", "user_agent": "test-agent"})
        _assert_fetch_result(result, "text/plain", "test-agent")
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.terminate()
        try:
            await asyncio.wait_for(process.communicate(), timeout=5)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await asyncio.wait_for(process.communicate(), timeout=5)


@pytest.mark.asyncio
async def test_mcp_fetch_url_description() -> None:
    server = pytilpack.cli.mcp._create_server()  # pylint: disable=protected-access
    tools = {tool.name: tool for tool in await server.list_tools()}
    description = tools["fetch_url"].description
    assert description is not None
    assert description.startswith("主にAIエージェントが外部の資料を読むためのwget・curlの代わり")
    for name in ("ChatGPT", "Gemini", "Stack Overflow", "GitHub", "GitLab", "npm", "YouTube"):
        assert name in description
    assert "専用の取得先から本文を取得" in description
    assert "GitLabのファイル" in description
    assert "GitLabのファイルやIssue" not in description
    assert "raw" not in description


@pytest.mark.asyncio
async def test_mcp_fetch_url_certificate_verification(monkeypatch: pytest.MonkeyPatch, self_signed_url: str) -> None:
    monkeypatch.setattr(pytilpack.functools.time, "sleep", lambda seconds: None)
    server = pytilpack.cli.mcp._create_server()  # pylint: disable=protected-access
    texts = []
    for arguments in ({}, {"no_verify": True}):
        result = await server.call_tool("fetch_url", {"url": self_signed_url, **arguments})
        assert isinstance(result, mcp.types.CallToolResult)
        texts.append("".join(item.text for item in result.content if item.type == "text"))
    assert "ConnectError" in texts[0]
    assert texts[1] == "self-signed page"
