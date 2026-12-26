__lazy_modules__ = ["collections.abc", "hypercorn.typing", "os", "pytilpack._encrypted_transport", "quart"]

import collections.abc
import os

import hypercorn.typing
import quart

from pytilpack._encrypted_transport import middleware

__all__ = ["EncryptedTransport"]


class EncryptedTransport(middleware.EncryptedTransportMiddleware):
    def __init__(
        self,
        quartapp: quart.Quart,
        exclude_paths: collections.abc.Iterable[str] = (),
        service_worker_script: str | None = None,
        service_worker_script_file: str | os.PathLike[str] | None = None,
        uninstall: bool = False,
        allow_cross_site_paths: collections.abc.Iterable[str] = (),
        proxy_headers: collections.abc.Iterable[str] = (),
    ) -> None:
        self.quartapp = quartapp

        def get_max_body_size() -> int | None:
            limit = quartapp.config.get("MAX_CONTENT_LENGTH")
            return None if limit is None else int(limit) + int(limit) // 1024 + 1024 * 1024

        super().__init__(
            quartapp.asgi_app,
            get_secret=lambda: quartapp.secret_key,
            exclude_paths=exclude_paths,
            allow_cross_site_paths=allow_cross_site_paths,
            proxy_headers=proxy_headers,
            service_worker_script=service_worker_script,
            service_worker_script_file=service_worker_script_file,
            uninstall=uninstall,
            get_max_body_size=get_max_body_size,
            get_body_timeout=lambda: quartapp.config.get("BODY_TIMEOUT"),
        )

    async def __call__(
        self,
        scope: hypercorn.typing.Scope,
        receive: hypercorn.typing.ASGIReceiveCallable,
        send: hypercorn.typing.ASGISendCallable,
    ) -> None:
        await super().__call__(scope, receive, send)
