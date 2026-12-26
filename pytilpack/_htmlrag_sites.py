__lazy_modules__ = [
    "collections.abc",
    "html",
    "httpx",
    "json",
    "pytilpack.functools",
    "pytilpack.http",
    "re",
    "typing",
    "urllib.parse",
]

import collections.abc
import html
import json
import re
import typing
import urllib.parse

import httpx

import pytilpack.functools
import pytilpack.http

RETRY_STATUS_CODES = (408, 429, 500, 502, 503, 504, 529)

_BLUESKY_REPLY_DEPTH = 2

_BLUESKY_REPLY_LIMIT = 20

_GITHUB_COMMENTS_PER_PAGE = 100

_GITHUB_RESERVED_OWNERS = frozenset(
    {
        "about",
        "apps",
        "collections",
        "enterprise",
        "explore",
        "features",
        "login",
        "marketplace",
        "notifications",
        "orgs",
        "pricing",
        "search",
        "settings",
        "sponsors",
        "topics",
        "users",
    }
)

_STACK_EXCHANGE_SITES = {
    "stackoverflow.com": "stackoverflow",
    "ja.stackoverflow.com": "ja.stackoverflow",
    "superuser.com": "superuser",
    "serverfault.com": "serverfault",
    "askubuntu.com": "askubuntu",
}


class SiteFetchError(RuntimeError):
    pass


def _should_retry(exc: Exception) -> bool:
    retry_after = pytilpack.http.get_retry_after_from_exception(exc)
    # pyfltr: allow-comment 1回の待機を既定の再試行の合計時間（1秒、2秒、4秒）までにする。
    return retry_after is None or retry_after <= 7


@pytilpack.functools.retry(
    includes=(httpx.TransportError, httpx.HTTPStatusError),
    excludes=(httpx.UnsupportedProtocol,),
    retry_status_codes=RETRY_STATUS_CODES,
    should_retry=_should_retry,
)
def request(
    method: typing.Literal["GET", "POST"],
    url: str,
    headers: dict[str, str],
    verify: bool,
    data: dict[str, str] | None = None,
) -> httpx.Response:
    if method == "GET":
        r = httpx.get(url, headers=headers, verify=verify, follow_redirects=True)
    else:
        r = httpx.post(url, headers=headers, data=data, verify=verify, follow_redirects=True)
    if r.status_code in RETRY_STATUS_CODES:
        r.raise_for_status()
    return r


def _media_type(content_type: str) -> str:
    return content_type.partition(";")[0].strip().lower()


def is_html_content_type(content_type: str) -> bool:
    return "html" in _media_type(content_type)


def is_text_content_type(content_type: str) -> bool:
    media_type = _media_type(content_type)
    return (
        "html" in media_type
        or media_type.startswith("text/")
        or "application/xml" in media_type
        or "application/json" in media_type
        or media_type.endswith(("+json", "+xml"))
    )


class _Context:
    def __init__(self, user_agent: str, verify: bool, clean_html: collections.abc.Callable[[str], str]) -> None:
        self.user_agent = user_agent
        self.verify = verify
        self.clean_html = clean_html

    def get(self, url: str, accept: str = "*/*") -> httpx.Response:
        r = request("GET", url, headers={"Accept": accept, "User-Agent": self.user_agent}, verify=self.verify)
        return self._check_status(url, r)

    def post(self, url: str, data: dict[str, str]) -> httpx.Response:
        r = request("POST", url, headers={"Accept": "*/*", "User-Agent": self.user_agent}, verify=self.verify, data=data)
        return self._check_status(url, r)

    def get_text(self, url: str, accept: str = "*/*", allowed_content_types: tuple[str, ...] = ()) -> str:
        r = self.get(url, accept=accept)
        content_type = r.headers.get("Content-Type", "")
        if not (is_text_content_type(content_type) or _media_type(content_type).startswith(allowed_content_types)):
            raise SiteFetchError(f"{url} は扱えない形式を返しました。Content-Type: {content_type}")
        return r.text

    def get_html(self, url: str) -> str:
        r = self.get(url, accept="text/html")
        content_type = r.headers.get("Content-Type", "")
        if not is_html_content_type(content_type):
            raise SiteFetchError(f"{url} はHTML以外を返しました。Content-Type: {content_type}")
        return self.clean_html(r.text)

    def get_json(self, url: str, accept: str = "application/json") -> typing.Any:
        r = self.get(url, accept=accept)
        content_type = r.headers.get("Content-Type", "")
        if "json" not in _media_type(content_type):
            raise SiteFetchError(f"{url} はJSON以外を返しました。Content-Type: {content_type}")
        return r.json()

    @staticmethod
    def _check_status(url: str, r: httpx.Response) -> httpx.Response:
        if r.status_code != 200:
            raise SiteFetchError(f"{url} の取得に失敗しました。Status: {r.status_code}")
        return r


type _Handler = collections.abc.Callable[[_Context, urllib.parse.SplitResult, list[str]], str | None]


def fetch(url: str, user_agent: str, verify: bool, clean_html: collections.abc.Callable[[str], str]) -> str | None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        return None
    segments = [urllib.parse.unquote(s) for s in parsed.path.split("/") if s != ""]
    context = _Context(user_agent=user_agent, verify=verify, clean_html=clean_html)
    for handler in _HANDLERS:
        result = handler(context, parsed, segments)
        if result is not None:
            return result
    return None


def _host(parsed: urllib.parse.SplitResult) -> str:
    return (parsed.hostname or "").lower()


def _quote_path(segments: collections.abc.Iterable[str]) -> str:
    return "/".join(urllib.parse.quote(s, safe="@") for s in segments)


def _require_str(value: typing.Any, name: str) -> str:
    if not isinstance(value, str):
        raise SiteFetchError(f"{name}が文字列ではありません: {type(value).__name__}")
    return value


def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _chatgpt(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) not in ("chatgpt.com", "chat.openai.com") or len(segments) != 2 or segments[0] != "share":
        return None
    data = context.get_json(f"https://chatgpt.com/backend-api/share/{urllib.parse.quote(segments[1])}")
    return format_chatgpt_share(data)


def format_chatgpt_share(data: typing.Any) -> str:
    title = _require_str(data["title"], "title")
    mapping = data["mapping"]
    node_id = data["current_node"]
    chain: list[typing.Any] = []
    visited: set[str] = set()
    while node_id is not None:
        if node_id in visited:
            raise SiteFetchError("会話の親子関係が循環しています")
        visited.add(node_id)
        node = mapping[node_id]
        chain.append(node)
        node_id = node.get("parent")
    chain.reverse()

    lines = [f"# {title}"]
    for node in chain:
        message = node.get("message")
        if message is None:
            continue
        role = message["author"]["role"]
        content = message["content"]
        if role not in ("user", "assistant") or content.get("content_type") != "text":
            continue
        if message.get("recipient", "all") != "all":
            continue
        if (message.get("metadata") or {}).get("is_visually_hidden_from_conversation"):
            continue
        text = "".join(part for part in content.get("parts") or [] if isinstance(part, str)).strip()
        if text == "":
            continue
        speaker = "ユーザー" if role == "user" else "ChatGPT"
        lines.append(f"## {speaker}\n\n{text}")
    if len(lines) == 1:
        raise SiteFetchError("会話の発言が見つかりません")
    return "\n\n".join(lines) + "\n"


_GEMINI_BATCHEXECUTE_URL = "https://gemini.google.com/_/BardChatUi/data/batchexecute?rpcids=ujx1Bf&rt=c"


def _gemini_share_id(parsed: urllib.parse.SplitResult) -> str | None:
    if _host(parsed) != "gemini.google.com":
        return None
    segments = [s for s in parsed.path.split("/") if s != ""]
    if segments[:1] == ["social_preview"]:
        segments = segments[1:]
    if len(segments) == 2 and segments[0] == "share" and re.fullmatch(r"[0-9A-Za-z_-]+", segments[1]):
        return segments[1]
    return None


def _gemini(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) == "share.gemini.google" and len(segments) == 1:
        r = context.get(parsed.geturl(), accept="text/html")
        share_id = _gemini_share_id(urllib.parse.urlsplit(str(r.url)))
        if share_id is None:
            raise SiteFetchError(f"短縮形の転送先から共有IDを得られません: {r.url}")
    else:
        share_id = _gemini_share_id(parsed)
        if share_id is None:
            return None
    r = context.post(_GEMINI_BATCHEXECUTE_URL, data={"f.req": gemini_request_body(share_id)})
    return format_gemini_share(r.text)


def gemini_request_body(share_id: str) -> str:
    inner = json.dumps([None, share_id, [4]], separators=(",", ":"))
    return json.dumps([[["ujx1Bf", inner, None, "generic"]]], separators=(",", ":"))


def format_gemini_share(response_text: str) -> str:
    payload: typing.Any = None
    for line in response_text.removeprefix(")]}'").splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if not isinstance(value, list):
            continue
        for item in value:
            if isinstance(item, list) and len(item) >= 3 and item[:2] == ["wrb.fr", "ujx1Bf"]:
                payload = json.loads(_require_str(item[2], "ujx1Bfの応答"))
                break
        if payload is not None:
            break
    if payload is None:
        raise SiteFetchError("Geminiの応答に会話のデータが見つかりません")

    conversation = payload[0]
    title = _require_str(conversation[2][1], "会話のタイトル")
    lines = [f"# {title}"]
    for turn in conversation[1]:
        question = _require_str(turn[2][0][0], "質問")
        answer = _require_str(turn[3][0][0][1][0], "回答")
        lines.append(f"## ユーザー\n\n{question.strip()}")
        lines.append(f"## Gemini\n\n{answer.strip()}")
    if len(lines) == 1:
        raise SiteFetchError("Geminiの会話の往復が見つかりません")
    return "\n\n".join(lines) + "\n"


def _stack_exchange_site(host: str) -> str | None:
    if host in _STACK_EXCHANGE_SITES:
        return _STACK_EXCHANGE_SITES[host]
    if (m := re.fullmatch(r"([a-z0-9-]+)\.stackexchange\.com", host)) is not None and m[1] not in ("api", "meta", "www"):
        return m[1]
    return None


def _stack_exchange(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    site = _stack_exchange_site(_host(parsed))
    if site is None or len(segments) < 2 or segments[0] != "questions" or not segments[1].isdigit():
        return None
    question_id = segments[1]
    base = f"https://api.stackexchange.com/2.3/questions/{question_id}"
    query = urllib.parse.urlencode({"site": site, "filter": "withbody"})
    question = context.get_json(f"{base}?{query}")["items"][0]
    answers_query = urllib.parse.urlencode({"site": site, "filter": "withbody", "sort": "votes", "order": "desc"})
    answers = context.get_json(f"{base}/answers?{answers_query}")["items"]

    lines = [
        f"# {html.unescape(_require_str(question['title'], 'title'))}",
        f"スコア: {question['score']}",
        context.clean_html(_require_str(question["body"], "body")),
    ]
    for index, answer in enumerate(answers, start=1):
        accepted = "、採用" if answer.get("is_accepted") else ""
        lines.append(f"## 回答{index}（スコア: {answer['score']}{accepted}）")
        lines.append(context.clean_html(_require_str(answer["body"], "body")))
    return "\n\n".join(lines) + "\n"


def _github(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) not in ("github.com", "www.github.com") or len(segments) < 2:
        return None
    owner, repo = segments[0], segments[1]
    if owner.lower() in _GITHUB_RESERVED_OWNERS:
        return None
    repo_path = _quote_path([owner, repo])
    if len(segments) == 2:
        return context.get_text(
            f"https://api.github.com/repos/{repo_path}/readme",
            accept="application/vnd.github.raw",
            allowed_content_types=("application/vnd.github.raw",),
        )
    if len(segments) >= 5 and segments[2] == "blob":
        return context.get_text(f"https://raw.githubusercontent.com/{repo_path}/{_quote_path(segments[3:])}")
    if len(segments) >= 4 and segments[2] in ("issues", "pull") and segments[3].isdigit():
        number = segments[3]
        api = f"https://api.github.com/repos/{repo_path}/issues/{number}"
        accept = "application/vnd.github+json"
        issue = context.get_json(api, accept=accept)
        comments = context.get_json(f"{api}/comments?per_page={_GITHUB_COMMENTS_PER_PAGE}", accept=accept)
        return format_github_issue(issue, comments)
    return None


def format_github_issue(issue: typing.Any, comments: list[typing.Any]) -> str:
    is_pull = "pull_request" in issue
    lines = [
        f"# {_require_str(issue['title'], 'title')} (#{issue['number']})",
        "\n".join(
            [
                f"- 種別: {'Pull Request' if is_pull else 'Issue'}",
                f"- 状態: {issue['state']}",
                f"- 作成者: {issue['user']['login']}",
                f"- 作成日時: {issue['created_at']}",
            ]
        ),
    ]
    if body := (issue.get("body") or "").strip():
        lines.append(body)
    if len(comments) > 0:
        lines.append("## コメント")
    for comment in comments:
        lines.append(f"### {comment['user']['login']}（{comment['created_at']}）")
        lines.append((comment.get("body") or "").strip())

    total = issue.get("comments", len(comments))
    scope = f"取得範囲: 会話のコメント{len(comments)}件"
    if isinstance(total, int) and len(comments) < total:
        scope += f"（全{total}件のうち先頭{len(comments)}件までで打ち切った）"
    if is_pull:
        scope += "。行単位のレビューコメントは含まない"
    lines.append(f"---\n\n{scope}。")
    return "\n\n".join(lines) + "\n"


def _gist(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) != "gist.github.com" or len(segments) != 2:
        return None
    data = context.get_json(f"https://api.github.com/gists/{urllib.parse.quote(segments[1])}")
    files = data["files"]
    if not isinstance(files, dict) or len(files) == 0:
        raise SiteFetchError("Gistにファイルがありません")
    lines: list[str] = []
    if description := (data.get("description") or "").strip():
        lines.append(f"# {description}")
    for name, file in files.items():
        if file.get("truncated"):
            content = context.get_text(_require_str(file["raw_url"], "raw_url"))
        else:
            content = _require_str(file["content"], "content")
        fence = _fence(content)
        lines.append(f"## {name}\n\n{fence}\n{content.rstrip()}\n{fence}")
    return "\n\n".join(lines) + "\n"


def _gitlab(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) != "gitlab.com" or len(segments) < 2:
        return None
    if "-" not in segments:
        project = "/".join(segments)
        data = context.get_json(f"https://gitlab.com/api/v4/projects/{urllib.parse.quote(project, safe='')}")
        readme_url = _require_str(data.get("readme_url"), "readme_url")
        if "/-/blob/" not in readme_url:
            raise SiteFetchError(f"readme_urlの形式が想定と違います: {readme_url}")
        readme = context.get_text(readme_url.replace("/-/blob/", "/-/raw/", 1))
        description = (data.get("description") or "").strip()
        return _join_description(data.get("path_with_namespace") or project, description, readme)
    dash = segments.index("-")
    if dash >= 2 and len(segments) >= dash + 4 and segments[dash + 1] == "blob":
        raw_path = _quote_path([*segments[:dash], "-", "raw", *segments[dash + 2 :]])
        return context.get_text(f"https://gitlab.com/{raw_path}")
    return None


def _join_description(name: str, description: str, readme: str) -> str:
    lines = [f"# {name}"]
    if description != "":
        lines.append(description)
    if readme != "":
        lines.append(readme.strip())
    return "\n\n".join(lines) + "\n"


def _bitbucket(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) != "bitbucket.org" or len(segments) < 2:
        return None
    repo_path = _quote_path(segments[:2])
    if len(segments) == 2:
        data = context.get_json(f"https://api.bitbucket.org/2.0/repositories/{repo_path}")
        description = (data.get("description") or "").strip()
        readme = ""
        main_branch = (data.get("mainbranch") or {}).get("name")
        if isinstance(main_branch, str):
            try:
                readme = context.get_text(
                    f"https://bitbucket.org/{repo_path}/raw/{urllib.parse.quote(main_branch, safe='')}/README.md"
                )
            except Exception:
                readme = ""
        return _join_description(data.get("full_name") or "/".join(segments[:2]), description, readme)
    if len(segments) >= 5 and segments[2] == "src":
        return context.get_text(f"https://bitbucket.org/{repo_path}/raw/{_quote_path(segments[3:])}")
    return None


def _hugging_face(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) != "huggingface.co" or "blob" not in segments:
        return None
    blob = segments.index("blob")
    repo = segments[1:blob] if segments[0] in ("datasets", "spaces") else segments[:blob]
    if len(repo) not in (1, 2) or len(segments) < blob + 3:
        return None
    raw_path = _quote_path([*segments[:blob], "raw", *segments[blob + 1 :]])
    return context.get_text(f"https://huggingface.co/{raw_path}")


def _codeberg(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if (
        _host(parsed) != "codeberg.org"
        or len(segments) < 6
        or segments[2] != "src"
        or segments[3] not in ("branch", "commit", "tag")
    ):
        return None
    raw_path = _quote_path([*segments[:2], "raw", *segments[3:]])
    return context.get_text(f"https://codeberg.org/{raw_path}")


def _qiita(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) != "qiita.com" or len(segments) != 3 or segments[1] != "items":
        return None
    return context.get_text(f"https://qiita.com/{_quote_path(segments)}.md")


ARXIV_ABSTRACT_NOTICE = "（arXivのHTML版を取得できなかったため、論文本文ではなく概要ページを返す）"


def _arxiv(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) != "arxiv.org" or len(segments) < 2 or segments[0] != "pdf":
        return None
    paper_id = "/".join(segments[1:]).removesuffix(".pdf")
    if not re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?|[a-z-]+(\.[A-Z]{2})?/\d{7}(v\d+)?", paper_id):
        return None
    try:
        return context.get_html(f"https://arxiv.org/html/{paper_id}")
    except Exception:
        abstract = context.get_html(f"https://arxiv.org/abs/{paper_id}")
        return f"{ARXIV_ABSTRACT_NOTICE}\n{abstract}"


def _bluesky(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) != "bsky.app" or len(segments) != 4 or segments[0] != "profile" or segments[2] != "post":
        return None
    uri = f"at://{segments[1]}/app.bsky.feed.post/{segments[3]}"
    query = urllib.parse.urlencode({"uri": uri, "depth": _BLUESKY_REPLY_DEPTH, "parentHeight": 0})
    data = context.get_json(f"https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread?{query}")
    thread = data["thread"]
    if "post" not in thread:
        raise SiteFetchError(f"Blueskyの投稿を取得できません: {thread.get('$type')}")
    lines = [_format_bluesky_post(thread["post"], heading="#")]
    replies = _bluesky_replies(thread, depth=1)
    if len(replies) > 0:
        lines.append("## 返信")
        lines.extend(replies)
    return "\n\n".join(lines) + "\n"


def _format_bluesky_post(post: typing.Any, heading: str) -> str:
    author = post["author"]
    name = author.get("displayName") or author["handle"]
    record = post["record"]
    text = _require_str(record.get("text", ""), "text").strip()
    return f"{heading} {name}（@{author['handle']}、{record.get('createdAt', '')}）\n\n{text}"


def _bluesky_replies(thread: typing.Any, depth: int) -> list[str]:
    lines: list[str] = []
    if depth > _BLUESKY_REPLY_DEPTH:
        return lines
    for reply in (thread.get("replies") or [])[:_BLUESKY_REPLY_LIMIT]:
        if "post" not in reply:
            continue
        lines.append(_format_bluesky_post(reply["post"], heading="#" * (2 + depth)))
        lines.extend(_bluesky_replies(reply, depth + 1))
    return lines


def _npm(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) not in ("www.npmjs.com", "npmjs.com") or len(segments) < 2 or segments[0] != "package":
        return None
    if segments[1].startswith("@"):
        if len(segments) != 3:
            return None
        name = f"{segments[1]}/{segments[2]}"
    elif len(segments) == 2:
        name = segments[1]
    else:
        return None
    data = context.get_json(f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@/')}/latest")
    version = _require_str(data["version"], "version")
    readme = ""
    try:
        readme = context.get_text(f"https://cdn.jsdelivr.net/npm/{urllib.parse.quote(name, safe='@/')}@{version}/README.md")
    except Exception:
        readme = ""
    return _join_description(f"{data.get('name') or name} {version}", (data.get("description") or "").strip(), readme)


def _crates_io(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    if _host(parsed) != "crates.io" or len(segments) != 2 or segments[0] != "crates":
        return None
    name = urllib.parse.quote(segments[1], safe="")
    crate = context.get_json(f"https://crates.io/api/v1/crates/{name}")["crate"]
    version = _require_str(crate.get("max_stable_version"), "max_stable_version")
    readme = context.get_html(f"https://crates.io/api/v1/crates/{name}/{urllib.parse.quote(version, safe='')}/readme")
    return _join_description(f"{crate['name']} {version}", (crate.get("description") or "").strip(), readme)


def _youtube(context: _Context, parsed: urllib.parse.SplitResult, segments: list[str]) -> str | None:
    host = _host(parsed)
    if host in ("www.youtube.com", "youtube.com", "m.youtube.com"):
        query = urllib.parse.parse_qs(parsed.query)
        if segments == ["watch"] and "v" in query:
            video_id = query["v"][0]
        elif len(segments) == 2 and segments[0] == "shorts":
            video_id = segments[1]
        else:
            return None
    elif host == "youtu.be" and len(segments) == 1:
        video_id = segments[0]
    else:
        return None
    if not re.fullmatch(r"[0-9A-Za-z_-]+", video_id):
        return None
    r = context.get(f"https://www.youtube.com/watch?v={video_id}", accept="text/html")
    return format_youtube_page(r.text)


def format_youtube_page(page: str) -> str:
    m = re.search(r"ytInitialPlayerResponse\s*=\s*", page)
    if m is None:
        raise SiteFetchError("ytInitialPlayerResponseが見つかりません")
    player, _ = json.JSONDecoder().raw_decode(page, m.end())
    details = player["videoDetails"]
    title = _require_str(details["title"], "title")
    author = _require_str(details["author"], "author")
    description = _require_str(details.get("shortDescription", ""), "shortDescription").strip()
    lines = [f"# {title}", f"チャンネル: {author}"]
    if description != "":
        lines.append(f"## 概要欄\n\n{description}")
    return "\n\n".join(lines) + "\n"


_HANDLERS: tuple[_Handler, ...] = (
    _chatgpt,
    _gemini,
    _stack_exchange,
    _github,
    _gist,
    _gitlab,
    _bitbucket,
    _hugging_face,
    _codeberg,
    _qiita,
    _arxiv,
    _bluesky,
    _npm,
    _crates_io,
    _youtube,
)
