import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetMe
from aiogram.types import BotFullInfo

import setup_finder
from config import Config
from services.network import RouteError, make_bot, mt_proxy, resolve_route
from services.telegram import make_client


def test_system_route_and_auth(monkeypatch):
    url = "socks5h://alice:p%40ss@127.0.0.1:1086"
    monkeypatch.setattr("services.network.getproxies", lambda: {"all": url})
    assert resolve_route("system").startswith("socks5://")
    proxy = mt_proxy("system")
    assert proxy == dict(
        proxy_type="socks5", addr="127.0.0.1", port=1086, username="alice", password="p@ss", rdns=True
    )
    cfg = Config(token="12345:example", owner=1, route=url, api_id=1, api_hash="local")
    assert make_client(cfg)._proxy == proxy
    assert resolve_route("direct") is None


@pytest.mark.parametrize(
    "route",
    [
        "http://localhost",
        "https://t.me/proxy?secret=test",
        "socks5://a:secret@host:99999",
        "http://host:0",
        "file:///tmp/something",
        "",
    ],
)
def test_invalid_route_hides_secrets(route):
    with pytest.raises(RouteError) as err:
        resolve_route(route)
    assert "secret" not in str(err.value)


def test_system_missing_does_not_connect_directly(monkeypatch):
    monkeypatch.setattr("services.network.getproxies", lambda: {})
    with pytest.raises(RouteError, match="не найден"):
        resolve_route("system")


async def test_wizard_retries_without_asking_for_token(monkeypatch):
    first = MagicMock()
    first.session.close = AsyncMock()
    first.get_me = AsyncMock(side_effect=TelegramNetworkError(method=GetMe(), message="timeout"))
    second = MagicMock()
    me = SimpleNamespace(username="tester")
    second.get_me = AsyncMock(return_value=me)
    factory = MagicMock(side_effect=[first, second])
    monkeypatch.setattr(setup_finder, "make_bot", factory)
    ui = MagicMock()
    ui.choose_route.side_effect = ["direct", "system"]
    bot, result, route = await setup_finder.verified_connection(ui, "12345:local", "direct")
    assert (bot, result, route) == (second, me, "system")
    first.session.close.assert_awaited_once()
    assert [call.args[0] for call in factory.call_args_list] == ["12345:local"] * 2


async def test_get_me_really_uses_http_proxy():
    # A loopback-only proxy fixture terminates the tunnel locally.
    # The synthetic host has no DNS entry and must appear in CONNECT.
    requests = []

    async def proxy(reader, writer):
        try:
            connect = await reader.readuntil(b"\r\n\r\n")
            requests.append(connect.split(b"\r\n")[0])
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            post = await reader.readuntil(b"\r\n\r\n")
            requests.append(post.split(b"\r\n")[0])
            fields = {
                k: False
                for k, v in BotFullInfo.model_fields.items()
                if v.is_required() and v.annotation is bool
            }
            fields.update(id=12345, is_bot=True, first_name="test", username="testbot")
            payload = json.dumps({"ok": True, "result": fields}).encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
                + str(len(payload)).encode()
                + b"\r\n\r\n"
                + payload
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(proxy, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with make_bot("12345:local", f"http://127.0.0.1:{port}") as bot:
            bot.session.api = TelegramAPIServer.from_base("http://bot-api.invalid:8123")
            assert (await bot.get_me(request_timeout=3)).username == "testbot"
    assert requests[0] == b"CONNECT bot-api.invalid:8123 HTTP/1.1"
    assert requests[1].startswith(b"POST /bot12345:local/getMe ")


async def test_closed_socks_proxy_is_a_recoverable_network_error():
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    async with make_bot("12345:local", f"socks5://127.0.0.1:{port}") as bot:
        bot.session.api = TelegramAPIServer.from_base("http://bot-api.invalid:8123")
        with pytest.raises(TelegramNetworkError):
            await bot.get_me(request_timeout=2)
