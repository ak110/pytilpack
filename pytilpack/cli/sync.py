__lazy_modules__ = ["argparse", "pytilpack.cli", "pytilpack.pathlib"]

import argparse

import pytilpack.cli
import pytilpack.pathlib


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "sync",
        help="ディレクトリを同期",
        description="ディレクトリを同期します",
    )
    parser.add_argument(
        "src",
        help="コピー元のパス",
        type=pytilpack.cli.required_path,
    )
    parser.add_argument(
        "dst",
        help="コピー先のパス",
        type=pytilpack.cli.required_path,
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="コピー元に存在しないコピー先のファイル・ディレクトリを削除",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="詳細なログを出力",
    )


def run(args: argparse.Namespace) -> None:
    pytilpack.pathlib.sync(
        args.src,
        args.dst,
        delete=args.delete,
    )
