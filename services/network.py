"""Shared host-side network route for the Bot API and MTProto."""

from urllib.parse import urlsplit
from urllib.request import getproxies

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError
from aiohttp_socks import ProxyConnectionError, ProxyError, ProxyTimeoutError
from aiohttp_socks.utils import parse_proxy_url


class RouteError(ValueError):
    """Messages of this type are safe to show without credentials."""


def resolve_route(route):
    if route == "direct":
        return None
    if route == "system":
        configured = getproxies()
        route = next((configured[k] for k in ("https", "all", "http", "socks") if configured.get(k)), "")
        if not route:
            raise RouteError(
                "Системный прокси не найден. Для VPN в режиме TUN выберите «Прямое / VPN». Для локального прокси введите адрес из приложения VPN."
            )
    if route.lower().startswith("socks5h://"):
        route = "socks5://" + route.split("://", 1)[1]
    try:
        parts = urlsplit(route)
        if (
            parts.scheme not in {"socks5", "socks4", "http"}
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
            or any(ch.isspace() for ch in route)
        ):
            raise ValueError
        _, host, port, _, _ = parse_proxy_url(route)
        if not host or not 1 <= port <= 65535 or (parts.username is None) != (parts.password is None):
            raise ValueError
    except ValueError:
        raise RouteError(
            "Введите адрес вида socks5://хост:порт или http://хост:порт. При авторизации используйте логин:пароль@хост. Ссылки t.me/proxy сюда не подходят."
        ) from None
    return route


def mt_proxy(route):
    url = resolve_route(route)
    if url is None:
        return None
    protocol, host, port, username, password = parse_proxy_url(url)
    return dict(
        proxy_type=protocol.name.lower(),
        addr=host,
        port=port,
        rdns=True,
        username=username or None,
        password=password or None,
    )


class ProxySession(AiohttpSession):
    async def make_request(self, bot, method, timeout=None):
        try:
            return await super().make_request(bot, method, timeout)
        except (ProxyConnectionError, ProxyTimeoutError, ProxyError) as exc:
            raise TelegramNetworkError(
                method=method, message="Ошибка прокси: " + type(exc).__name__
            ) from None


def make_bot(token, route):
    proxy = resolve_route(route)
    return Bot(token, session=ProxySession(proxy=proxy) if proxy else AiohttpSession())
