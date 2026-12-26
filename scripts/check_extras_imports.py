import argparse
import concurrent.futures
import email
import os
import pathlib
import subprocess
import sys
import zipfile

EXTRA_MODULES = {
    "babel": ("pytilpack.babel",),
    "bleach": ("bleach",),
    "environ": ("pytilpack.environ",),
    "fastapi": ("pytilpack.fastapi",),
    "flask": ("pytilpack.flask", "pytilpack.flask_login"),
    "htmlrag": ("pytilpack.htmlrag",),
    "logging": ("filelock",),
    "markdown": ("pytilpack.markdown",),
    "mcp": ("pytilpack.cli.mcp",),
    "msal": ("pytilpack.msal",),
    "pycryptodome": ("pytilpack.pycrypto",),
    "pydantic": ("pytilpack.pydantic",),
    "pytest": ("pytilpack.pytest",),
    "pyyaml": ("pytilpack.yaml",),
    "quart": ("pytilpack.quart", "pytilpack.quart_auth"),
    "sqlalchemy": ("pytilpack.sqlalchemy",),
    "tiktoken": ("pytilpack.tiktoken",),
    "tqdm": ("pytilpack.tqdm",),
    "web": ("pytilpack.web",),
}

_TIMEOUT = 180


def main() -> int:
    parser = argparse.ArgumentParser(
        description="配布wheelの各extraを単独導入し、インポートに必要な依存がそろうことを検証する。"
    )
    parser.add_argument("wheel", type=pathlib.Path)
    parser.add_argument("--extra", action="append", default=None, help="検証するextra。省略時はベースと全extra")
    args = parser.parse_args()
    wheel = args.wheel.resolve(strict=True)
    with zipfile.ZipFile(wheel) as archive:
        metadata_path = next(name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        metadata = email.message_from_bytes(archive.read(metadata_path))
        extras = set(metadata.get_all("Provides-Extra", []))
        modules = sorted(
            {
                name[:-3].replace("/", ".").removesuffix(".__init__")
                for name in archive.namelist()
                if name.startswith("pytilpack/") and name.endswith(".py")
            }
        )

    if extras != set(EXTRA_MODULES) | {"all"}:
        print("wheelのextrasと検証対象が一致しません。EXTRA_MODULESを配布モジュールへ合わせてください。", file=sys.stderr)
        return 1

    optional_modules = {module for names in EXTRA_MODULES.values() for module in names}
    base_modules = [
        module
        for module in modules
        if module.count(".") <= 1 and not module.startswith("pytilpack._") and module not in optional_modules
    ]
    selections = args.extra if args.extra is not None else ["", *sorted(extras)]
    for extra in selections:
        if extra and extra != "all" and extra not in EXTRA_MODULES:
            parser.error(f"未定義のextra: {extra}")

    def selected_modules(extra: str) -> list[str]:
        if extra == "all":
            return modules
        if extra:
            return list(EXTRA_MODULES[extra])
        return base_modules

    with concurrent.futures.ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as executor:
        results = list(executor.map(lambda extra: _check_extra(wheel, extra, selected_modules(extra)), selections))
    for message in results:
        if message:
            print(message, file=sys.stderr)
    return int(any(results))


def _check_extra(wheel: pathlib.Path, extra: str, modules: list[str]) -> str:
    requirement = f"pytilpack2[{extra}] @ {wheel.as_uri()}" if extra else wheel.as_uri()
    command = [
        "uv",
        "run",
        "--no-project",
        "--isolated",
        "--python",
        sys.executable,
        "--with",
        requirement,
        "python",
        "-I",
        "-X",
        "utf8",
        str(pathlib.Path(__file__).resolve()),
        "--check-installed",
        extra,
        *modules,
    ]
    returncode, output = _run(command, timeout=4 * _TIMEOUT)
    if returncode:
        return f"extra {extra or 'ベース'} の隔離環境での検証に失敗しました。\n{output}"
    return ""


def _check_installed(extra: str, modules: list[str]) -> list[str]:
    messages: list[str] = []
    python = [sys.executable, "-I", "-X", "utf8"]
    command = [
        *python,
        "-c",
        "import importlib, sys; [importlib.import_module(name) for name in sys.argv[1:]]",
        *modules,
    ]
    returncode, output = _run(command)
    if returncode:
        messages.append(
            f"extra {extra or 'ベース'} のインポートに失敗しました。下の出力が示す不足モジュールを、"
            "pyproject.tomlの[project.optional-dependencies]（ベースでは[project].dependencies）へ加えるか、"
            "EXTRA_MODULESの対象モジュールを見直す。\n"
            f"{output}",
        )
    if extra in ("fastapi", "flask", "quart"):
        assertion_command = [
            *python,
            str(pathlib.Path(__file__).with_name("check_web_extra.py").resolve()),
            extra,
        ]
        returncode, output = _run(assertion_command)
        if returncode:
            messages.append(
                f"extra {extra} のpytestなしasserts検証に失敗しました。"
                f"pytilpack/{extra}/asserts.pyがpytestなしでインポート・実行できるよう修正する。"
                f"再現: uv run --no-project python scripts/check_extras_imports.py <wheel> --extra {extra}\n"
                f"{output}",
            )
    cli_command = [
        *python,
        str(pathlib.Path(__file__).with_name("check_cli_extra.py").resolve()),
        extra,
    ]
    returncode, output = _run(cli_command)
    if returncode:
        messages.append(
            f"extra {extra or 'ベース'} のCLI検証に失敗しました。"
            "pytilpack/cli/main.pyの_SUBCOMMANDSとextras判定を修正する。"
            "再現: uv run --no-project python scripts/check_extras_imports.py <wheel>"
            f"{f' --extra {extra}' if extra else ''}\n"
            f"{output}",
        )
    return messages


def _run(command: list[str], *, timeout: int = _TIMEOUT) -> tuple[int, str]:
    try:
        result = subprocess.run(command, check=False, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        return 1, f"{timeout}秒でタイムアウトしました。\n{_text(e.stdout)}{_text(e.stderr)}"
    except OSError as e:
        return 1, f"起動に失敗しました: {e}\n"
    return result.returncode, f"{result.stdout}{result.stderr}"


def _text(value: str | bytes | None) -> str:
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return value or ""


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--check-installed":
        failures = _check_installed(sys.argv[2], sys.argv[3:])
        for failure in failures:
            print(failure, file=sys.stderr)
        sys.exit(int(bool(failures)))
    sys.exit(main())
