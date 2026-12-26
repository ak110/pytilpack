__lazy_modules__ = ["base64", "dataclasses", "typing", "urllib.parse"]

import base64
import dataclasses
import typing
import urllib.parse


@dataclasses.dataclass
class DataURL:
    data: bytes
    mime_type: str = ""
    encoding: typing.Literal["base64", "plain"] = "base64"

    def to_url(self) -> str:
        if self.encoding == "base64":
            return create(self.mime_type, self.data)
        else:
            encoded_data = urllib.parse.quote_from_bytes(self.data)
            return f"data:{self.mime_type},{encoded_data}"


def create(mime_type: str, data: bytes) -> str:
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime_type};base64,{b64}"


def parse(data_url: str) -> DataURL:
    if not data_url.startswith("data:") or "," not in data_url:
        raise ValueError(
            "Invalid data URL: "
            + data_url[:32]
            + ("" if len(data_url) <= 32 else "...")
            + " (expected format: data:[<mediatype>][;base64],<data>)"
        )
    prefix, content = data_url.split(",", 1)
    prefix = prefix.removeprefix("data:")
    encoding: typing.Literal["base64", "plain"]
    if prefix.endswith(";base64"):
        mime_type = prefix.removesuffix(";base64")
        encoding = "base64"
        data = base64.b64decode(urllib.parse.unquote(content))
    else:
        mime_type = prefix
        encoding = "plain"
        data = urllib.parse.unquote_to_bytes(content)
    if mime_type == "":
        mime_type = "text/plain"
    return DataURL(mime_type=mime_type, encoding=encoding, data=data)


def get_base64_data(data_url: str) -> str:
    header, body = data_url.split(",", 1)
    if header.endswith(";base64"):
        return urllib.parse.unquote(body)
    return base64.b64encode(urllib.parse.unquote_to_bytes(body)).decode("ascii")
