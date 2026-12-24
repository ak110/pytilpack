import json
import pathlib

import flask
import pytest
import werkzeug.wrappers

import pytilpack.flask
import pytilpack.functools
import pytilpack.htmlrag
from pytilpack.cli.main import main

_HTML = "<html><body><header>見出し</header><main><h1>ローカル応答</h1><p>取得する本文</p></main></body></html>"


def _app() -> flask.Flask:
    app = flask.Flask(__name__)

    @app.get("/")
    def page() -> str:
        return _HTML

    @app.get("/moved")
    def moved() -> werkzeug.wrappers.Response:
        return flask.redirect("/")

    @app.get("/headers")
    def headers() -> flask.Response:
        return flask.jsonify({name: flask.request.headers.get(name) for name in ("Accept", "User-Agent")})

    @app.get("/csv")
    def csv() -> flask.Response:
        return flask.Response("a,b\n1,2\n", content_type="text/csv")

    @app.get("/bin")
    def binary() -> flask.Response:
        return flask.Response(b"\x00\x01", content_type="application/octet-stream")

    return app


def test_fetch_cli(capsys: pytest.CaptureFixture[str]) -> None:
    with pytilpack.flask.run(_app(), port=0) as port:
        main(["fetch", f"http://127.0.0.1:{port}/moved"])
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


@pytest.mark.parametrize(
    ("options", "accept", "user_agent"),
    [
        ([], pytilpack.htmlrag.DEFAULT_ACCEPT, pytilpack.htmlrag.get_default_user_agent()),
        (["--accept=application/json", "--user-agent=test-agent"], "application/json", "test-agent"),
    ],
)
def test_fetch_cli_request_headers(
    capsys: pytest.CaptureFixture[str], options: list[str], accept: str, user_agent: str
) -> None:
    with pytilpack.flask.run(_app(), port=0) as port:
        main(["fetch", *options, f"http://127.0.0.1:{port}/headers"])
    assert json.loads(capsys.readouterr().out) == {"Accept": accept, "User-Agent": user_agent}


def test_fetch_cli_certificate_verification(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, self_signed_url: str
) -> None:
    monkeypatch.setattr(pytilpack.functools.time, "sleep", lambda seconds: None)
    with pytest.raises(SystemExit) as exc_info:
        main(["fetch", self_signed_url])
    assert exc_info.value.code == 1
    assert "CERTIFICATE_VERIFY_FAILED" in capsys.readouterr().err

    main(["fetch", "--no-verify", self_signed_url])
    assert capsys.readouterr().out == "self-signed page\n"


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
