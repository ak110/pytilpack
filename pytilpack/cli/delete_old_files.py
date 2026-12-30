__lazy_modules__ = ["argparse", "datetime", "decimal", "pytilpack.cli", "pytilpack.pathlib"]

import argparse
import datetime as dt
import decimal

import pytilpack.cli
import pytilpack.pathlib


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "delete-old-files",
        help="古いファイルを削除",
        description="古いファイルを削除します",
    )
    parser.add_argument(
        "path",
        type=pytilpack.cli.required_path,
        help="対象のディレクトリパス",
    )
    parser.add_argument(
        "--days",
        type=_cutoff,
        dest="before",
        metavar="DAYS",
        required=True,
        help="指定した日数より古いファイルを削除",
    )
    parser.add_argument(
        "--no-delete-empty-dirs",
        action="store_false",
        dest="delete_empty_dirs",
        help="空のディレクトリを削除しない（デフォルトは削除）",
    )
    parser.add_argument(
        "--no-keep-root-empty-dir",
        action="store_false",
        dest="keep_root_empty_dir",
        help="空の場合はルートディレクトリも削除（デフォルトは保持）",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="詳細なログを出力",
    )


def _cutoff(value: str) -> dt.datetime:
    try:
        days = float(value)
        if days < 0 or (days == 0 and decimal.Decimal(value) < 0):
            raise argparse.ArgumentTypeError("日数には0以上の数値を指定してください（例: --days=7）。")
        return dt.datetime.now() - dt.timedelta(days=days)
    except (ValueError, OverflowError, decimal.InvalidOperation) as exc:
        raise argparse.ArgumentTypeError(
            "削除の基準日時を計算できません。有限の数値で、現在からさかのぼれる日数を指定してください（例: --days=7）。"
        ) from exc


def run(args: argparse.Namespace) -> None:
    pytilpack.pathlib.delete_old_files(
        args.path,
        before=args.before,
        delete_empty_dirs=args.delete_empty_dirs,
        keep_root_empty_dir=args.keep_root_empty_dir,
    )
