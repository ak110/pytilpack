import pathlib

import babel.messages.mofile
import babel.messages.pofile
import pytest

import pytilpack.pytest

TESTS_DIR = pathlib.Path(__file__).parent


@pytest.fixture(autouse=True, scope="session")
def _pytilpack_basetmp(tmp_path_factory: pytest.TempPathFactory) -> None:  # type: ignore[misc]
    pytilpack.pytest.register_basetmp(tmp_path_factory)


@pytest.fixture(name="locales_dir", scope="session")
def _locales_dir(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    source_dir = TESTS_DIR / "fixtures" / "locales"
    output_dir = tmp_path_factory.mktemp("locales")
    for po_path in sorted(source_dir.glob("**/*.po")):
        with po_path.open("rb") as f:
            catalog = babel.messages.pofile.read_po(f)
        mo_path = output_dir / po_path.relative_to(source_dir).with_suffix(".mo")
        mo_path.parent.mkdir(parents=True, exist_ok=True)
        with mo_path.open("wb") as f:
            babel.messages.mofile.write_mo(f, catalog)
    return output_dir


@pytest.fixture
def data_dir():
    yield TESTS_DIR / "data"
