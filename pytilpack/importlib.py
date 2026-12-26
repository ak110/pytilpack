__lazy_modules__ = ["importlib", "logging", "pathlib"]

import importlib
import logging
import pathlib

logger = logging.getLogger(__name__)


def import_all(
    path: pathlib.Path, base_path: pathlib.Path | None = None, ignore_test: bool = True, quiet: bool = False
) -> None:
    if base_path is None:
        base_path = path

    imported_count = 0
    for item in sorted(path.rglob("*.py")):
        if ignore_test and (item.name.startswith("test_") or item.name.endswith("_test.py")):
            continue
        import_path = item.parent if item.name == "__init__.py" else item.with_suffix("")
        module_name = ".".join(import_path.relative_to(base_path).parts)
        if not module_name:
            continue
        if not quiet and logger.isEnabledFor(logging.DEBUG):
            logger.debug(f"Importing module: {module_name}")
        importlib.import_module(module_name)
        imported_count += 1

    if logger.isEnabledFor(logging.DEBUG):
        logger.debug(f"Imported {imported_count} modules from {path}")
