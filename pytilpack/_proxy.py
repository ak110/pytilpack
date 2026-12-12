__lazy_modules__ = ["logging", "pytilpack.web", "typing"]

import logging
import typing

import pytilpack.web


def trusted_host(value: str, trusted_hosts: typing.Iterable[str] | None, logger: logging.Logger) -> str | None:
    host = pytilpack.web.validate_forwarded_host(value)
    if host is None:
        logger.warning(
            "X-Forwarded-Hostに不正な値が含まれています。"
            "このヘッダーを無視して処理を続ける。プロキシが送るX-Forwarded-Hostの設定を見直す"
        )
        return None
    if trusted_hosts is not None and not pytilpack.web.is_host_in_trusted(host, trusted_hosts):
        logger.warning(
            "X-Forwarded-Hostが許可リスト外です。"
            "このヘッダーを無視して処理を続ける。正当なホストならProxyFixのtrusted_hostsへ追加する"
        )
        return None
    return host
