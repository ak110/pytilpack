import base64
import typing

import pytest

import pytilpack.data_url


def test_data_url() -> None:
    assert pytilpack.data_url.create("text/plain", b"Hello, World!") == "data:text/plain;base64,SGVsbG8sIFdvcmxkIQ=="

    assert pytilpack.data_url.DataURL(data=b"Hello, World!", encoding="plain").to_url() == "data:,Hello%2C%20World%21"
    assert pytilpack.data_url.DataURL(data=b"Hello, World!").to_url() == "data:;base64,SGVsbG8sIFdvcmxkIQ=="

    assert pytilpack.data_url.parse("data:,Hello%2C%20World%21") == pytilpack.data_url.DataURL(
        mime_type="text/plain", encoding="plain", data=b"Hello, World!"
    )
    assert pytilpack.data_url.parse("data:text/plain;base64,SGVsbG8sIFdvcmxkIQ==") == pytilpack.data_url.DataURL(
        mime_type="text/plain", encoding="base64", data=b"Hello, World!"
    )

    assert pytilpack.data_url.get_base64_data("data:,Hello%2C%20World%21") == "SGVsbG8sIFdvcmxkIQ=="
    assert pytilpack.data_url.get_base64_data("data:text/plain;base64,SGVsbG8sIFdvcmxkIQ==") == "SGVsbG8sIFdvcmxkIQ=="


@pytest.mark.parametrize("url", ["http://example.com/,hello", "data:text/plain"])
def test_parse_invalid(url: str) -> None:
    with pytest.raises(ValueError):
        pytilpack.data_url.parse(url)


@pytest.mark.parametrize("encoding", ["base64", "plain"])
@pytest.mark.parametrize("data", [bytes(range(256)), b"%FF", b"%25", "日本語".encode(), b""])
def test_round_trip(encoding: typing.Literal["base64", "plain"], data: bytes) -> None:
    data_url = pytilpack.data_url.DataURL(data=data, mime_type="application/octet-stream", encoding=encoding)
    url = data_url.to_url()
    assert pytilpack.data_url.parse(url) == data_url
    assert base64.b64decode(pytilpack.data_url.get_base64_data(url), validate=True) == data


@pytest.mark.parametrize(
    "url,data,base64_data",
    [
        ("data:application/octet-stream,%FF", b"\xff", "/w=="),
        ("data:application/octet-stream;base64,%2Fw%3D%3D", b"\xff", "/w=="),
        ("data:application/octet-stream;base64,+/+/", b"\xfb\xff\xbf", "+/+/"),
        ("data:,%25FF", b"%FF", "JUZG"),
        ("data:,日本", "日本".encode(), "5pel5pys"),
    ],
)
def test_percent_encoded(url: str, data: bytes, base64_data: str) -> None:
    assert pytilpack.data_url.parse(url).data == data
    assert pytilpack.data_url.get_base64_data(url) == base64_data
