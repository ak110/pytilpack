import pathlib

import flask
import pytest

import pytilpack._htmlrag_sites as htmlrag_sites
import pytilpack.flask
import pytilpack.htmlrag
from pytilpack.cli.main import main

_HTML = "<html><body><header>見出し</header><main><h1>ローカル応答</h1><p>取得する本文</p></main></body></html>"


def _app() -> flask.Flask:
    app = flask.Flask(__name__)

    @app.get("/")
    def page() -> str:
        return _HTML

    @app.get("/csv")
    def csv() -> flask.Response:
        return flask.Response("a,b\n1,2\n", content_type="text/csv")

    @app.get("/bin")
    def binary() -> flask.Response:
        return flask.Response(b"\x00\x01", content_type="application/octet-stream")

    return app


def test_fetch_cli(capsys: pytest.CaptureFixture[str]) -> None:
    with pytilpack.flask.run(_app(), port=0) as port:
        main(["fetch", f"http://127.0.0.1:{port}/"])
    captured = capsys.readouterr()
    assert "ローカル応答" in captured.out
    assert "取得する本文" in captured.out
    assert "見出し" not in captured.out
    assert "HTTP Request" not in captured.err


def test_fetch_cli_raw_output_document(tmp_path: pathlib.Path) -> None:
    output = tmp_path / "out.html"
    with pytilpack.flask.run(_app(), port=0) as port:
        main(["fetch", "--raw", "-O", str(output), f"http://127.0.0.1:{port}/"])
    assert output.read_text(encoding="utf-8") == _HTML


def test_fetch_cli_text(capsys: pytest.CaptureFixture[str]) -> None:
    with pytilpack.flask.run(_app(), port=0) as port:
        main(["fetch", f"http://127.0.0.1:{port}/csv"])
    assert capsys.readouterr().out == "a,b\n1,2\n\n"


def test_fetch_cli_unsupported(capsys: pytest.CaptureFixture[str]) -> None:
    with pytilpack.flask.run(_app(), port=0) as port, pytest.raises(SystemExit) as exc_info:
        main(["fetch", f"http://127.0.0.1:{port}/bin"])
    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert "Content-Type: application/octet-stream" in err
    assert len(err.strip().splitlines()) == 1


@pytest.fixture(name="site_calls")
def _site_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def fetch(url: str, **kwargs) -> str:
        del kwargs
        calls.append(url)
        return "専用の取得先の本文"

    monkeypatch.setattr(htmlrag_sites, "fetch", fetch)
    return calls


@pytest.mark.parametrize(
    ("options", "site_used"),
    [
        ([], True),
        (["--accept", pytilpack.htmlrag.DEFAULT_ACCEPT], True),
        (["--raw"], False),
        (["--accept=text/html"], False),
    ],
)
def test_fetch_cli_site_conditions(
    capsys: pytest.CaptureFixture[str], site_calls: list[str], options: list[str], site_used: bool
) -> None:
    with pytilpack.flask.run(_app(), port=0) as port:
        url = f"http://127.0.0.1:{port}/"
        main(["fetch", *options, url])
    out = capsys.readouterr().out
    assert ("専用の取得先の本文" in out) == site_used
    assert ("取得する本文" in out) != site_used
    assert site_calls == ([url] if site_used else [])


def test_fetch_cli_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["fetch", "--help"])
    out = "".join(capsys.readouterr().out.split())
    description = out[out.index("主に") :]
    assert description.startswith("主にAIエージェントが外部の資料を読むためのwget・curlの代わり")
    for name in ("ChatGPT", "Gemini", "StackOverflow", "GitHub", "GitLab", "npm", "YouTube"):
        assert name in description
    assert "専用の取得先から本文を取得" in description
    assert "GitLabのファイル" in description
    assert "GitLabのファイルやIssue" not in description
    assert "--rawの指定時と、--acceptが既定値と異なる時を除く" in description
