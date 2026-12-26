__lazy_modules__ = ["bleach", "bleach.css_sanitizer", "markdown", "re", "typing"]

import re
import typing

import bleach
import bleach.css_sanitizer
import markdown

ALLOWED_TAGS = {
    "a",
    "abbr",
    "acronym",
    "address",
    "area",
    "article",
    "aside",
    "b",
    "base",
    "basefont",
    "bdi",
    "bdo",
    "big",
    "blink",
    "blockquote",
    "br",
    "button",
    "caption",
    "center",
    "cite",
    "code",
    "col",
    "colgroup",
    "command",
    "content",
    "data",
    "datalist",
    "dd",
    "del",
    "details",
    "dfn",
    "dialog",
    "dir",
    "div",
    "dl",
    "dt",
    "element",
    "em",
    "fieldset",
    "figcaption",
    "figure",
    "font",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hgroup",
    "hr",
    "i",
    "image",
    "img",
    "input",
    "ins",
    "isindex",
    "kbd",
    "keygen",
    "label",
    "legend",
    "li",
    "listing",
    "main",
    "map",
    "mark",
    "marquee",
    "menu",
    "menuitem",
    "meter",
    "multicol",
    "nav",
    "nobr",
    "noembed",
    "noframes",
    "noscript",
    "ol",
    "optgroup",
    "option",
    "output",
    "p",
    "picture",
    "plaintext",
    "pre",
    "progress",
    "q",
    "rp",
    "s",
    "samp",
    "section",
    "select",
    "shadow",
    "small",
    "spacer",
    "span",
    "strike",
    "strong",
    "sub",
    "summary",
    "sup",
    "table",
    "tbody",
    "td",
    "template",
    "textarea",
    "tfoot",
    "th",
    "thead",
    "time",
    "tr",
    "tt",
    "u",
    "ul",
    "var",
    "wbr",
}

ALLOWED_ATTRIBUTES = {
    "*": ["id", "title", "class", "style"],
    "a": ["href", "alt", "title", "target", "rel"],
    "details": ["open"],
    "img": ["src", "alt", "title", "width", "height"],
    "td": ["colspan", "rowspan"],
    "th": ["colspan", "rowspan"],
    "tr": ["rowspan"],
}

ALLOWED_PROTOCOLS = {"http", "https", "mailto"}

_MARKDOWN_ESCAPE_PATTERN = re.compile(r"([-<#+*_`\.!{}\[\]()])")


def escape(text: str) -> str:
    text = text.replace("\\", "\\\\")
    return _MARKDOWN_ESCAPE_PATTERN.sub(r"\\\1", text)


def inline_code(text: str) -> str:
    max_backticks = max((len(m.group()) for m in re.finditer(r"`+", text)), default=0)
    delimiter = "`" * (max_backticks + 1)
    # pyfltr: allow-comment CommonMarkは、両端が空白で全体が空白だけでないコードスパンから、両端の空白を1文字ずつ除く。
    # pyfltr: allow-comment https://spec.commonmark.org/0.31.2/#code-spans
    loses_spaces = text.startswith(" ") and text.endswith(" ") and text.strip(" ") != ""
    if text.startswith("`") or text.endswith("`") or loses_spaces:
        return f"{delimiter} {text} {delimiter}"
    return f"{delimiter}{text}{delimiter}"


def markdownfy(
    text: str,
    extensions: typing.Sequence[str | markdown.Extension] | None = None,
    extension_configs: (typing.Mapping[str, typing.Mapping[str, typing.Any]] | None) = None,
    tab_length: int | None = 2,
    sanitize: bool = True,
    allow_tags: typing.Iterable[str] | None = None,
    allow_attributes: typing.Mapping[str, typing.Iterable[str]] | None = None,
    allow_protocols: typing.Iterable[str] | None = None,
    strip: bool = False,
    strip_comments: bool = True,
    css_sanitizer: bleach.css_sanitizer.CSSSanitizer | None = None,
    **kwargs,
) -> str:
    if extensions is None:
        extensions = ["markdown.extensions.extra", "markdown.extensions.toc"]
    if extension_configs is None:
        extension_configs = {"toc": {"title": "目次", "permalink": True}}
    html = markdown.markdown(
        text,
        extensions=extensions,
        extension_configs=extension_configs,
        tab_length=tab_length,
        **kwargs,
    )

    if sanitize:
        if allow_tags is None:
            allow_tags = ALLOWED_TAGS
        if allow_attributes is None:
            allow_attributes = ALLOWED_ATTRIBUTES
        if allow_protocols is None:
            allow_protocols = ALLOWED_PROTOCOLS
        if css_sanitizer is None:
            css_sanitizer = bleach.css_sanitizer.CSSSanitizer()
        html = bleach.clean(
            html,
            tags=allow_tags,
            attributes={k: list(v) for k, v in allow_attributes.items()},
            protocols=allow_protocols,
            strip=strip,
            strip_comments=strip_comments,
            css_sanitizer=css_sanitizer,
        )

    return html
