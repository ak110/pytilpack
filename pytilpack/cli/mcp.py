__lazy_modules__ = ["argparse", "logging", "mcp.server.mcpserver", "pytilpack.htmlrag"]

import argparse
import logging

from mcp.server.mcpserver import MCPServer

import pytilpack.htmlrag

logger = logging.getLogger(__name__)


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "mcp",
        help="MCPサーバーを起動",
        description="Model Context ProtocolサーバーとしてpytilpackのFetch機能を提供します",
    )
    parser.add_argument(
        "--transport",
        type=str,
        choices=["stdio", "http"],
        default="stdio",
        help="通信方式（デフォルト: stdio）",
    )
    parser.add_argument(
        "--host",
        type=str,
        default="localhost",
        help="サーバーのホスト名（httpの場合のみ使用、デフォルト: localhost）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="サーバーのポート番号（httpの場合のみ使用、デフォルト: 8000）",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="詳細なログを出力",
    )


def run(args: argparse.Namespace) -> None:
    _run_server(transport=args.transport, host=args.host, port=args.port)


def _run_server(transport: str = "stdio", host: str = "localhost", port: int = 8000) -> None:
    if transport == "stdio":
        _create_server().run(transport="stdio")
    elif transport == "http":
        _create_server().run(transport="streamable-http", host=host, port=port)
    else:
        raise ValueError(f"サポートされていない通信方式です: {transport}")


def _create_server() -> MCPServer:
    mcp = MCPServer("pytilpack", instructions="pytilpackのユーティリティ機能を提供するMCPサーバー")

    @mcp.tool(
        description=(
            "主にAIエージェントが外部の資料を読むためのwget・curlの代わりで、URLから本文を取得して返す。"
            "HTMLは簡略化し、他のテキスト形式・JSON・XMLはそのまま返す。"
            "普通の取得では本文を取れない有名サイト（ChatGPT・Geminiの共有リンク、Stack Overflow、"
            "GitHubのファイルやIssue、GitLabのファイル、npm、YouTubeなど）は、専用の取得先から本文を取得する"
            "（acceptが既定値と異なる時を除く）。"
            "接続エラーと一時的なHTTPエラーは再試行する。\n\n"
            "Args:\n"
            "    url: 取得するURL\n"
            "    no_verify: SSL証明書の検証を無効化するかどうか\n"
            "    accept: 受け入れるコンテンツタイプ\n"
            "    user_agent: User-Agentヘッダー（未指定時はデフォルト値を使用）\n\n"
            "Returns:\n"
            "    取得した内容\n"
        )
    )
    def fetch_url(
        url: str,
        no_verify: bool = False,
        accept: str = pytilpack.htmlrag.DEFAULT_ACCEPT,
        user_agent: str | None = None,
    ) -> str:
        try:
            return pytilpack.htmlrag.fetch_url(
                url=url,
                no_verify=no_verify,
                accept=accept,
                user_agent=user_agent,
            )
        except Exception as e:
            message = (
                f"URLの取得に失敗しました（{type(e).__name__}）。"
                "URLとアクセス可否を確かめて再試行するか、no_verify・accept・user_agentの指定を見直す"
            )
            logger.error(message)
            return f"Error: {message}"

    return mcp
