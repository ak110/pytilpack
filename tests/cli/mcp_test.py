import asyncio
import contextlib
import http.server
import pathlib
import re
import sys
import threading
from collections.abc import Iterator

import mcp
import mcp.client.stdio
import mcp.client.streamable_http
import pytest

import pytilpack._htmlrag_sites as htmlrag_sites
import pytilpack.cli.mcp
import pytilpack.htmlrag


@pytest.fixture(name="page_url")
def _page_url() -> Iterator[str]:

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b"MCP fixture page"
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


def _assert_fetch_result(result: mcp.types.CallToolResult) -> None:
    assert not result.is_error
    assert any(item.type == "text" and "MCP fixture page" in item.text for item in result.content)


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
    _assert_fetch_result(result)
    assert b"private-query" not in log.read_bytes()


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

        async with asyncio.timeout(30), contextlib.AsyncExitStack() as stack:
            read_stream, write_stream = await stack.enter_async_context(
                mcp.client.streamable_http.streamable_http_client(f"http://127.0.0.1:{port}/mcp")
            )
            session = await stack.enter_async_context(mcp.ClientSession(read_stream, write_stream))
            await session.initialize()
            result = await session.call_tool("fetch_url", {"url": page_url})
        _assert_fetch_result(result)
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
@pytest.mark.parametrize(
    ("arguments", "site_used"),
    [({}, True), ({"accept": pytilpack.htmlrag.DEFAULT_ACCEPT}, True), ({"accept": "text/plain"}, False)],
)
async def test_mcp_fetch_url_site_conditions(
    monkeypatch: pytest.MonkeyPatch, page_url: str, arguments: dict[str, str], site_used: bool
) -> None:
    calls: list[str] = []

    def fetch(url: str, **kwargs) -> str:
        del kwargs
        calls.append(url)
        return "専用の取得先の本文"

    monkeypatch.setattr(htmlrag_sites, "fetch", fetch)
    server = pytilpack.cli.mcp._create_server()  # pylint: disable=protected-access
    result = await server.call_tool("fetch_url", {"url": page_url, **arguments})
    assert isinstance(result, mcp.types.CallToolResult)
    texts = [item.text for item in result.content if item.type == "text"]
    assert any(("専用の取得先の本文" if site_used else "MCP fixture page") in text for text in texts)
    assert calls == ([page_url] if site_used else [])
