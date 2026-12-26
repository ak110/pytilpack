__lazy_modules__ = ["argparse", "pathlib"]

import argparse
import pathlib


def required_path(value: str) -> pathlib.Path:
    if not value:
        raise argparse.ArgumentTypeError("パスが空です。対象のパスを指定してください。作業ディレクトリなら . を指定します。")
    return pathlib.Path(value)
