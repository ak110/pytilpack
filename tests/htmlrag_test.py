import contextlib
import itertools
import json
import typing
import urllib.parse

import flask
import httpx
import pytest

import pytilpack._htmlrag_sites as htmlrag_sites
import pytilpack.flask
import pytilpack.functools
import pytilpack.htmlrag


def test_htmlrag_clean():
    html = """
<html>
<head>
<h1>Bellagio Hotel in Las</h1>
</head>
<body>
<p class="class0">The Bellagio is a luxury hotel and casino located
 on the Las Vegas Strip in Paradise, Nevada. It was built in 1998.</p>
</body>
<div>
<div>
<p>Some other text</p>
<p>Some other text</p>
</div>
</div>
<p class="class1"></p>
<a href="/docs"><span>資料</span></a>
<!-- Some comment -->
<script type="text/javascript">
document.write("Hello World!");
</script>
</html>
"""
    simplified_html = pytilpack.htmlrag.clean_html(html, aggressive=False, keep_title=True, keep_href=False)
    assert (
        simplified_html
        == """<html>
<h1>Bellagio Hotel in Las</h1>
<p>The Bellagio is a luxury hotel and casino located
 on the Las Vegas Strip in Paradise, Nevada. It was built in 1998.</p>
<div>
<p>Some other text</p>
<p>Some other text</p>
</div>
<span>資料</span>
</html>"""
    )


def test_htmlrag_clean_aggressive():
    html = """
<html>
<head>
<title>タイトル</title>
</head>
<body>
<nav>めにゅー</nav>
<h1>見出し</h1>
<div>
<div>
<p>Some other text</p>
<p><a href="./a.txt">link to a.txt</a></p>
<p><a href="/docs" class="link"><span>資料</span></a></p>
<aside>関連記事！</aside>
</div>
</div>
</body>
</html>
"""
    simplified_html = pytilpack.htmlrag.clean_html(html, aggressive=True, keep_title=False, keep_href=True)
    assert (
        simplified_html
        == """<h1>見出し</h1>
<p>Some other text</p>
<a href="./a.txt">link to a.txt</a>
<a href="/docs">資料</a>"""
    )


def test_htmlrag_clean_bytes():
    html = """<html><meta charset="Shift_JIS">バイナリデータ</html>""".encode("cp932")
    simplified_html = pytilpack.htmlrag.clean_html(html, aggressive=True)
    assert simplified_html == "バイナリデータ"


@contextlib.contextmanager
def _serve(status: int, content_type: str | None, text: str, unavailable_count: int = 0) -> typing.Generator[str, None, None]:
    app = flask.Flask(__name__)
    remaining = itertools.repeat(503, unavailable_count)

    @app.get("/")
    def page() -> flask.Response:
        if next(remaining, None) is not None:
            return flask.Response(status=503, headers={"Retry-After": "0"})
        response = flask.Response(text, status=status)
        if content_type is None:
            del response.headers["Content-Type"]
        else:
            response.headers["Content-Type"] = content_type
        return response

    with pytilpack.flask.run(app, port=0) as port:
        yield f"http://127.0.0.1:{port}/"


@pytest.mark.parametrize(
    "content_type", [None, "text/html; charset=utf-8", "TEXT/HTML; charset=utf-8", "Application/XHTML+XML"]
)
def test_fetch_url_html(content_type: str | None) -> None:
    html = (
        "<html><head><title>T</title></head><body><header>H</header><p>本文</p>"
        '<a href="/a">A</a><a href="/b"><span>B</span></a></body></html>'
    )
    with _serve(200, content_type, html) as url:
        assert pytilpack.htmlrag.fetch_url(url) == '<title>T</title><p>本文</p><a href="/a">A</a><a href="/b">B</a>'


@pytest.mark.parametrize(
    "content_type",
    [
        "text/markdown",
        "text/plain; charset=utf-8",
        "text/xml",
        "application/xml",
        "application/json",
        "TEXT/PLAIN; charset=utf-8",
        "Application/JSON",
        "application/problem+json",
        "application/atom+xml; charset=utf-8",
    ],
)
def test_fetch_url_passthrough(content_type: str) -> None:
    text = "<header>raw</header><p>body</p>"
    with _serve(200, content_type, text) as url:
        assert pytilpack.htmlrag.fetch_url(url) == text


def test_fetch_url_status_error() -> None:
    with _serve(404, "text/html", "not found") as url, pytest.raises(RuntimeError, match="Status: 404"):
        pytilpack.htmlrag.fetch_url(url)


@pytest.mark.parametrize("retry_after", ["1", "7", "8", "86400", "99999999", "9" * 400])
def test_fetch_url_retry_after(retry_after: str, monkeypatch: pytest.MonkeyPatch) -> None:
    app = flask.Flask(__name__)
    waits: list[float] = []

    @app.get("/")
    def page() -> flask.Response:
        if not waits:
            return flask.Response(status=429, headers={"Retry-After": retry_after})
        return flask.Response("ok", mimetype="text/plain")

    with pytilpack.flask.run(app, port=0) as port:
        monkeypatch.setattr(pytilpack.functools.time, "sleep", waits.append)
        url = f"http://127.0.0.1:{port}/"
        if retry_after in ("1", "7"):
            assert pytilpack.htmlrag.fetch_url(url) == "ok"
            assert waits == [float(retry_after)]
        else:
            with pytest.raises(RuntimeError, match="Status: 429"):
                pytilpack.htmlrag.fetch_url(url)
            assert not waits


def test_fetch_url_retry() -> None:
    with _serve(200, "text/plain", "ok", unavailable_count=1) as url:
        assert pytilpack.htmlrag.fetch_url(url) == "ok"


class _Router:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], tuple[int, str | None, bytes, str]] = {}
        self.requests: list[tuple[str, str, dict]] = []

    def add(
        self,
        url: str,
        body: str | bytes | object,
        content_type: str | None = "text/plain; charset=utf-8",
        status: int = 200,
        method: str = "GET",
        final_url: str | None = None,
    ) -> None:
        if isinstance(body, str):
            content = body.encode()
        elif isinstance(body, bytes):
            content = body
        else:
            content = json.dumps(body).encode()
            if content_type == "text/plain; charset=utf-8":
                content_type = "application/json"
        self.routes[(method, url)] = (status, content_type, content, final_url or url)

    def urls(self) -> list[str]:
        return [url for _, url, _ in self.requests]

    def respond(self, method: str, url: str, **kwargs) -> httpx.Response:
        self.requests.append((method, url, kwargs))
        status, content_type, content, final_url = self.routes.get((method, url), (404, "text/plain", b"not found", url))
        headers = {} if content_type is None else {"Content-Type": content_type}
        return httpx.Response(status, headers=headers, content=content, request=httpx.Request(method, final_url))


@pytest.fixture(name="router")
def _router(monkeypatch: pytest.MonkeyPatch) -> _Router:
    router = _Router()
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: router.respond("GET", url, **kwargs))
    monkeypatch.setattr(httpx, "post", lambda url, **kwargs: router.respond("POST", url, **kwargs))
    monkeypatch.setattr(pytilpack.functools.time, "sleep", lambda seconds: None)
    return router


@pytest.mark.parametrize(
    ("url", "target"),
    [
        (
            "https://github.com/owner/repo/blob/main/docs/a.md",
            "https://raw.githubusercontent.com/owner/repo/main/docs/a.md",
        ),
        ("https://qiita.com/user/items/0123abcd", "https://qiita.com/user/items/0123abcd.md"),
        (
            "https://gitlab.com/group/sub/project/-/blob/main/README.md",
            "https://gitlab.com/group/sub/project/-/raw/main/README.md",
        ),
        (
            "https://bitbucket.org/ws/repo/src/master/dir/README.md",
            "https://bitbucket.org/ws/repo/raw/master/dir/README.md",
        ),
        ("https://huggingface.co/org/model/blob/main/README.md", "https://huggingface.co/org/model/raw/main/README.md"),
        ("https://huggingface.co/gpt2/blob/main/config.json", "https://huggingface.co/gpt2/raw/main/config.json"),
        (
            "https://huggingface.co/datasets/org/data/blob/main/README.md",
            "https://huggingface.co/datasets/org/data/raw/main/README.md",
        ),
        (
            "https://huggingface.co/spaces/org/app/blob/main/app.py",
            "https://huggingface.co/spaces/org/app/raw/main/app.py",
        ),
        (
            "https://codeberg.org/owner/repo/src/branch/main/README.md",
            "https://codeberg.org/owner/repo/raw/branch/main/README.md",
        ),
    ],
)
def test_fetch_url_site_raw_source(router: _Router, url: str, target: str) -> None:
    router.add(target, "# 原文\n")
    assert pytilpack.htmlrag.fetch_url(url) == "# 原文\n"
    assert router.urls() == [target]
    assert router.requests[0][2]["verify"] is True


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/",
        "https://github.com/owner",
        "https://github.com/orgs/owner/repositories",
        "https://github.com/owner/repo/tree/main/docs",
        "https://chatgpt.com/",
        "https://chatgpt.com/c/0000",
        "https://huggingface.co/org/model",
        "https://claude.ai/share/00000000-0000-0000-0000-000000000000",
        "https://x.com/user/status/1",
        "https://en.wikipedia.org/wiki/Python",
        "https://qiita.com/user",
        "https://stackoverflow.com/users/1",
        "https://arxiv.org/abs/2001.00001",
        "https://www.youtube.com/",
        "https://www.npmjs.com/search?q=x",
    ],
)
def test_fetch_url_site_not_target(router: _Router, url: str) -> None:
    router.add(url, "<html><body><p>通常の本文</p></body></html>", content_type="text/html")
    assert pytilpack.htmlrag.fetch_url(url) == "<p>通常の本文</p>"
    assert router.urls() == [url]


def _chatgpt_node(node_id: str, parent: str | None, role: str | None, text: str = "", **message) -> dict:
    node: dict = {"id": node_id, "parent": parent, "children": []}
    if role is not None:
        content_type = message.pop("content_type", "text")
        node["message"] = {
            "author": {"role": role},
            "content": {"content_type": content_type, "parts": [text]},
            "metadata": message.pop("metadata", {}),
            **message,
        }
    return node


def test_fetch_url_chatgpt_share(router: _Router) -> None:
    nodes = [
        _chatgpt_node("root", None, None),
        _chatgpt_node("sys", "root", "system", "システム発言"),
        _chatgpt_node("u1", "sys", "user", "最初の質問"),
        _chatgpt_node("a1", "u1", "assistant", "思考", content_type="thoughts"),
        _chatgpt_node("a2", "a1", "assistant", "最初の回答", recipient="all"),
        _chatgpt_node("u2-old", "a2", "user", "破棄した分岐の質問"),
        _chatgpt_node("a3-old", "u2-old", "assistant", "破棄した分岐の回答"),
        _chatgpt_node("u2", "a2", "user", "次の質問"),
        _chatgpt_node("call", "u2", "assistant", '{"q": "検索"}', recipient="web.run"),
        _chatgpt_node("tool", "call", "tool", "ツールの出力"),
        _chatgpt_node("hidden", "tool", "assistant", "隠れた発言", metadata={"is_visually_hidden_from_conversation": True}),
        _chatgpt_node("empty", "hidden", "assistant", "  "),
        _chatgpt_node("a4", "empty", "assistant", "次の回答"),
    ]
    data = {"title": "合成の会話", "current_node": "a4", "mapping": {n["id"]: n for n in nodes}}
    router.add("https://chatgpt.com/backend-api/share/abc-123", data)
    expected = (
        "# 合成の会話\n\n## ユーザー\n\n最初の質問\n\n## ChatGPT\n\n最初の回答\n\n"
        "## ユーザー\n\n次の質問\n\n## ChatGPT\n\n次の回答\n"
    )
    assert pytilpack.htmlrag.fetch_url("https://chatgpt.com/share/abc-123") == expected
    assert pytilpack.htmlrag.fetch_url("https://chat.openai.com/share/abc-123") == expected


_GEMINI_URL = "https://gemini.google.com/_/BardChatUi/data/batchexecute?rpcids=ujx1Bf&rt=c"


def _gemini_response(title: str, turns: list[tuple[str, str]]) -> str:
    conversation = [None, [[None, None, [[q]], [[[None, [a]]]]] for q, a in turns], [None, title]]
    chunk = json.dumps([["wrb.fr", "ujx1Bf", json.dumps([conversation]), None, None, None, "generic"]])
    other = json.dumps([["di", 100], ["af.httprm", 99, "0", 1]])
    return f")]}}'\n\n{len(chunk)}\n{chunk}\n{len(other)}\n{other}\n"


@pytest.mark.parametrize(
    ("url", "redirect"),
    [
        ("https://gemini.google.com/share/0123abcd", None),
        ("https://share.gemini.google/Code123", "https://gemini.google.com/share/0123abcd?skid=x"),
        ("https://share.gemini.google/Code123", "https://gemini.google.com/social_preview/share/0123abcd?skid=x"),
    ],
)
def test_fetch_url_gemini_share(router: _Router, url: str, redirect: str | None) -> None:
    if redirect is not None:
        router.add(url, "<html></html>", content_type="text/html", final_url=redirect)
    response = _gemini_response("合成のタイトル", [("質問1", "**回答1**"), ("質問2", "回答2")])
    router.add(_GEMINI_URL, response, content_type="application/json; charset=utf-8", method="POST")
    assert pytilpack.htmlrag.fetch_url(url) == (
        "# 合成のタイトル\n\n## ユーザー\n\n質問1\n\n## Gemini\n\n**回答1**\n\n## ユーザー\n\n質問2\n\n## Gemini\n\n回答2\n"
    )
    method, post_url, kwargs = router.requests[-1]
    assert (method, post_url) == ("POST", _GEMINI_URL)
    assert kwargs["verify"] is True
    assert kwargs["data"] == {"f.req": '[[["ujx1Bf","[null,\\"0123abcd\\",[4]]",null,"generic"]]]'}
    assert json.loads(json.loads(kwargs["data"]["f.req"])[0][0][1]) == [None, "0123abcd", [4]]


def test_fetch_url_stack_exchange(router: _Router) -> None:
    base = "https://api.stackexchange.com/2.3/questions/42"
    router.add(
        f"{base}?site=superuser&filter=withbody",
        {"items": [{"title": "Q &amp; A", "score": 3, "body": "<p>質問本文</p>"}]},
    )
    router.add(
        f"{base}/answers?site=superuser&filter=withbody&sort=votes&order=desc",
        {"items": [{"score": 5, "is_accepted": True, "body": "<p>回答A</p>"}, {"score": 1, "body": "<p>回答B</p>"}]},
    )
    assert pytilpack.htmlrag.fetch_url("https://superuser.com/questions/42/title-slug") == (
        "# Q & A\n\nスコア: 3\n\n<p>質問本文</p>\n\n## 回答1（スコア: 5、採用）\n\n<p>回答A</p>\n\n"
        "## 回答2（スコア: 1）\n\n<p>回答B</p>\n"
    )
    router.add(f"{base}?site=math&filter=withbody", {"items": [{"title": "T", "score": 0, "body": "<p>B</p>"}]})
    router.add(f"{base}/answers?site=math&filter=withbody&sort=votes&order=desc", {"items": []})
    assert pytilpack.htmlrag.fetch_url("https://math.stackexchange.com/questions/42") == "# T\n\nスコア: 0\n\n<p>B</p>\n"


@pytest.mark.parametrize(
    ("pdf_url", "paper_id"),
    [
        ("https://arxiv.org/pdf/2001.00001", "2001.00001"),
        ("https://arxiv.org/pdf/2001.00001v2.pdf", "2001.00001v2"),
        ("https://arxiv.org/pdf/hep-th/9901001", "hep-th/9901001"),
    ],
)
def test_fetch_url_arxiv_html(router: _Router, pdf_url: str, paper_id: str) -> None:
    router.add(f"https://arxiv.org/html/{paper_id}", "<html><body><p>論文本文</p></body></html>", content_type="text/html")
    assert pytilpack.htmlrag.fetch_url(pdf_url) == "<p>論文本文</p>"


def test_fetch_url_arxiv_abstract(router: _Router) -> None:
    router.add("https://arxiv.org/abs/2001.00001", "<html><body><p>概要</p></body></html>", content_type="text/html")
    result = pytilpack.htmlrag.fetch_url("https://arxiv.org/pdf/2001.00001")
    assert result.splitlines()[0] == htmlrag_sites.ARXIV_ABSTRACT_NOTICE
    assert result.splitlines()[1:] == ["<p>概要</p>"]
    assert router.urls() == ["https://arxiv.org/html/2001.00001", "https://arxiv.org/abs/2001.00001"]


def test_fetch_url_arxiv_fallback(router: _Router) -> None:
    router.add("https://arxiv.org/pdf/2001.00001", b"%PDF", content_type="application/pdf")
    with pytest.raises(RuntimeError, match="Content-Type: application/pdf"):
        pytilpack.htmlrag.fetch_url("https://arxiv.org/pdf/2001.00001")
    assert router.urls()[-1] == "https://arxiv.org/pdf/2001.00001"


@pytest.mark.parametrize(
    ("site_status", "site_body"),
    [(403, {"title": "x"}), (500, {"title": "x"}), (200, {"unexpected": True}), (200, "<html>not json</html>")],
)
def test_fetch_url_site_failure_fallback(
    router: _Router, caplog: pytest.LogCaptureFixture, site_status: int, site_body: object
) -> None:
    url = "https://chatgpt.com/share/abc"
    content_type = "text/html" if isinstance(site_body, str) else "application/json"
    router.add("https://chatgpt.com/backend-api/share/abc", site_body, content_type=content_type, status=site_status)
    router.add(url, "<html><body><p>殻のページ</p></body></html>", content_type="text/html")
    with caplog.at_level("WARNING", logger="pytilpack.htmlrag"):
        assert pytilpack.htmlrag.fetch_url(url) == "<p>殻のページ</p>"
    assert "通常の取得に戻る" in caplog.text


def test_fetch_url_site_unsupported_type_fallback(router: _Router) -> None:
    url = "https://github.com/owner/repo/blob/main/favicon.ico"
    router.add("https://raw.githubusercontent.com/owner/repo/main/favicon.ico", b"\x00\x01", content_type="image/x-icon")
    router.add(url, "<html><body><p>表示ページ</p></body></html>", content_type="text/html")
    assert pytilpack.htmlrag.fetch_url(url) == "<p>表示ページ</p>"


@pytest.mark.parametrize(
    ("kwargs", "site_used"),
    [
        ({}, True),
        ({"accept": pytilpack.htmlrag.DEFAULT_ACCEPT}, True),
        ({"raw": True}, False),
        ({"accept": "text/html"}, False),
    ],
)
def test_fetch_url_site_conditions(router: _Router, kwargs: dict, site_used: bool) -> None:
    url = "https://github.com/owner/repo/blob/main/a.txt"
    router.add("https://raw.githubusercontent.com/owner/repo/main/a.txt", "原文")
    router.add(url, "<html><body><p>表示ページ</p></body></html>", content_type="text/html")
    result = pytilpack.htmlrag.fetch_url(url, **kwargs)
    if site_used:
        assert result == "原文"
    else:
        assert router.urls() == [url]
        assert router.requests[0][2]["headers"]["Accept"] == kwargs.get("accept", pytilpack.htmlrag.DEFAULT_ACCEPT)


def test_fetch_url_site_inherits_options(router: _Router) -> None:
    router.add("https://raw.githubusercontent.com/o/r/main/a.txt", "原文")
    pytilpack.htmlrag.fetch_url("https://github.com/o/r/blob/main/a.txt", no_verify=True, user_agent="test-agent")
    assert router.requests[0][2]["verify"] is False
    assert router.requests[0][2]["headers"]["User-Agent"] == "test-agent"


def test_fetch_url_site_retry_post(router: _Router) -> None:
    responses = [httpx.Response(503, request=httpx.Request("POST", _GEMINI_URL))]
    original = router.respond

    def respond(method: str, url: str, **kwargs) -> httpx.Response:
        if method == "POST" and responses:
            router.requests.append((method, url, kwargs))
            return responses.pop()
        return original(method, url, **kwargs)

    router.respond = respond  # type: ignore[method-assign]
    router.add(_GEMINI_URL, _gemini_response("T", [("Q", "A")]), content_type="application/json", method="POST")
    assert pytilpack.htmlrag.fetch_url("https://gemini.google.com/share/0123abcd").startswith("# T\n")
    assert [m for m, _, _ in router.requests] == ["POST", "POST"]


@pytest.mark.parametrize(
    "content_type",
    ["application/vnd.github.raw; charset=utf-8", "Application/Vnd.GitHub.Raw", "TEXT/PLAIN", "application/ld+json"],
)
def test_fetch_url_github_readme(router: _Router, content_type: str) -> None:
    router.add("https://api.github.com/repos/o/r/readme", "# README\n", content_type=content_type)
    assert pytilpack.htmlrag.fetch_url("https://github.com/o/r") == "# README\n"
    assert router.requests[0][2]["headers"]["Accept"] == "application/vnd.github.raw"


def _github_issue(comments: int, pull: bool) -> dict:
    issue = {
        "title": "合成のIssue",
        "number": 7,
        "state": "open",
        "user": {"login": "alice"},
        "created_at": "2026-01-01T00:00:00Z",
        "body": "本文",
        "comments": comments,
    }
    if pull:
        issue["pull_request"] = {"url": "x"}
    return issue


@pytest.mark.parametrize("kind", ["issues", "pull"])
def test_fetch_url_github_issue(router: _Router, kind: str) -> None:
    api = "https://api.github.com/repos/o/r/issues/7"
    router.add(api, _github_issue(comments=150, pull=kind == "pull"))
    router.add(f"{api}/comments?per_page=100", [{"user": {"login": "bob"}, "created_at": "2026-01-02T00:00:00Z", "body": "c"}])
    result = pytilpack.htmlrag.fetch_url(f"https://github.com/o/r/{kind}/7")
    assert result.startswith("# 合成のIssue (#7)\n")
    assert "### bob（2026-01-02T00:00:00Z）\n\nc" in result
    last = result.strip().splitlines()[-1]
    assert "会話のコメント1件" in last
    assert "全150件" in last
    assert ("行単位のレビューコメントは含まない" in last) == (kind == "pull")


def test_fetch_url_github_issue_complete(router: _Router) -> None:
    api = "https://api.github.com/repos/o/r/issues/7"
    router.add(api, _github_issue(comments=0, pull=False))
    router.add(f"{api}/comments?per_page=100", [])
    result = pytilpack.htmlrag.fetch_url("https://github.com/o/r/issues/7")
    assert result.strip().splitlines()[-1] == "取得範囲: 会話のコメント0件。"


def test_fetch_url_gist(router: _Router) -> None:
    router.add(
        "https://api.github.com/gists/abc",
        {
            "description": "合成のGist",
            "files": {
                "a.py": {"content": "print(1)\n", "truncated": False},
                "big.txt": {"content": "途中", "truncated": True, "raw_url": "https://gist.githubusercontent.com/raw/big"},
            },
        },
    )
    router.add("https://gist.githubusercontent.com/raw/big", "全文")
    assert pytilpack.htmlrag.fetch_url("https://gist.github.com/user/abc") == (
        "# 合成のGist\n\n## a.py\n\n```\nprint(1)\n```\n\n## big.txt\n\n```\n全文\n```\n"
    )


def test_fetch_url_gitlab_project(router: _Router) -> None:
    router.add(
        "https://gitlab.com/api/v4/projects/group%2Fproject",
        {
            "path_with_namespace": "group/project",
            "description": "説明",
            "readme_url": "https://gitlab.com/group/project/-/blob/main/README.md",
        },
    )
    router.add("https://gitlab.com/group/project/-/raw/main/README.md", "# README")
    assert pytilpack.htmlrag.fetch_url("https://gitlab.com/group/project") == "# group/project\n\n説明\n\n# README\n"


@pytest.mark.parametrize("readme_ok", [True, False])
def test_fetch_url_bitbucket_repository(router: _Router, readme_ok: bool) -> None:
    router.add(
        "https://api.bitbucket.org/2.0/repositories/ws/repo",
        {"full_name": "ws/repo", "description": "説明", "mainbranch": {"name": "dev"}},
    )
    if readme_ok:
        router.add("https://bitbucket.org/ws/repo/raw/dev/README.md", "# README")
    expected = "# ws/repo\n\n説明\n\n# README\n" if readme_ok else "# ws/repo\n\n説明\n"
    assert pytilpack.htmlrag.fetch_url("https://bitbucket.org/ws/repo") == expected


def test_fetch_url_bluesky(router: _Router) -> None:
    def post(handle: str, text: str) -> dict:
        return {"author": {"handle": handle, "displayName": handle.upper()}, "record": {"text": text, "createdAt": "2026"}}

    deep = {"post": post("d.test", "深すぎる返信"), "replies": []}
    replies: list[dict] = [
        {"post": post("r.test", "返信"), "replies": [{"post": post("s.test", "返信の返信"), "replies": [deep]}]}
    ]
    replies += [{"$type": "app.bsky.feed.defs#notFoundPost"}]
    replies += [{"post": post(f"n{i}.test", "多数"), "replies": []} for i in range(30)]
    query = urllib.parse.urlencode({"uri": "at://a.test/app.bsky.feed.post/rkey1", "depth": 2, "parentHeight": 0})
    router.add(
        f"https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread?{query}",
        {"thread": {"post": post("a.test", "投稿本文"), "replies": replies}},
    )
    result = pytilpack.htmlrag.fetch_url("https://bsky.app/profile/a.test/post/rkey1")
    assert result.startswith(
        "# A.TEST（@a.test、2026）\n\n投稿本文\n\n## 返信\n\n### R.TEST（@r.test、2026）\n\n返信\n\n#### S.TEST"
    )
    assert "深すぎる返信" not in result
    assert result.count("多数") == 18


@pytest.mark.parametrize(("name", "path"), [("react", "react"), ("@scope/pkg", "@scope/pkg")])
def test_fetch_url_npm(router: _Router, name: str, path: str) -> None:
    router.add(f"https://registry.npmjs.org/{path}/latest", {"name": name, "version": "1.2.3", "description": "説明"})
    router.add(f"https://cdn.jsdelivr.net/npm/{path}@1.2.3/README.md", "# README", content_type="text/markdown")
    assert pytilpack.htmlrag.fetch_url(f"https://www.npmjs.com/package/{name}") == f"# {name} 1.2.3\n\n説明\n\n# README\n"


def test_fetch_url_npm_without_readme(router: _Router) -> None:
    router.add("https://registry.npmjs.org/pkg/latest", {"name": "pkg", "version": "1.2.3", "description": "説明"})
    router.add("https://cdn.jsdelivr.net/npm/pkg/README.md", "# 別の版のREADME", content_type="text/markdown")
    assert pytilpack.htmlrag.fetch_url("https://www.npmjs.com/package/pkg") == "# pkg 1.2.3\n\n説明\n"
    assert router.urls() == ["https://registry.npmjs.org/pkg/latest", "https://cdn.jsdelivr.net/npm/pkg@1.2.3/README.md"]


@pytest.mark.parametrize(
    ("json_type", "html_type"),
    [("application/json", "text/html"), ("Application/JSON; charset=utf-8", "TEXT/HTML; charset=utf-8")],
)
def test_fetch_url_crates_io(router: _Router, json_type: str, html_type: str) -> None:
    router.add(
        "https://crates.io/api/v1/crates/demo",
        {"crate": {"name": "demo", "description": "説明", "max_stable_version": "1.0.0", "max_version": "2.0.0-rc"}},
        content_type=json_type,
    )
    router.add("https://crates.io/api/v1/crates/demo/1.0.0/readme", "<p>README</p>", content_type=html_type)
    assert pytilpack.htmlrag.fetch_url("https://crates.io/crates/demo") == "# demo 1.0.0\n\n説明\n\n<p>README</p>\n"


@pytest.mark.parametrize(
    "url",
    ["https://www.youtube.com/watch?v=vid_01&t=3", "https://youtu.be/vid_01", "https://www.youtube.com/shorts/vid_01"],
)
def test_fetch_url_youtube(router: _Router, url: str) -> None:
    player = {"videoDetails": {"title": "動画", "author": "チャンネル", "shortDescription": "概要\n2行目"}}
    page = f"<html><script>var ytInitialPlayerResponse = {json.dumps(player)};var x = {{}};</script></html>"
    router.add("https://www.youtube.com/watch?v=vid_01", page, content_type="text/html")
    assert pytilpack.htmlrag.fetch_url(url) == "# 動画\n\nチャンネル: チャンネル\n\n## 概要欄\n\n概要\n2行目\n"


@pytest.mark.parametrize(
    ("url", "routes"),
    [
        (
            "https://gitlab.com/group/project",
            {"https://gitlab.com/api/v4/projects/group%2Fproject": {"description": "説明", "readme_url": None}},
        ),
        (
            "https://crates.io/crates/demo",
            {
                "https://crates.io/api/v1/crates/demo": {
                    "crate": {"name": "demo", "description": "説明", "max_stable_version": "1.0.0", "max_version": "1.0.0"}
                }
            },
        ),
        (
            "https://crates.io/crates/demo",
            {
                "https://crates.io/api/v1/crates/demo": {
                    "crate": {"name": "demo", "description": "説明", "max_stable_version": None, "max_version": "0.1.0-rc"}
                }
            },
        ),
    ],
)
def test_fetch_url_site_missing_readme_fallback(router: _Router, url: str, routes: dict[str, object]) -> None:
    for route, body in routes.items():
        router.add(route, body)
    router.add(url, "<html><body><p>元のページ</p></body></html>", content_type="text/html")
    assert pytilpack.htmlrag.fetch_url(url) == "<p>元のページ</p>"
    assert router.urls()[-1] == url
