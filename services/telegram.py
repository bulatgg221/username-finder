import asyncio
import time

from telethon import TelegramClient, errors
from telethon.sessions import StringSession

from database.repository import record_error, set_value, setting
from services.network import mt_proxy


def make_client(config):
    return TelegramClient(
        StringSession(config.session.get_secret_value()),
        config.api_id,
        config.api_hash.get_secret_value(),
        flood_sleep_threshold=0,
        request_retries=0,
        receive_updates=False,
        proxy=mt_proxy(config.route.get_secret_value()),
        connection_retries=1,
        timeout=12,
    )


async def attach_mt(db, checker, client):
    """Connect independently so a user-session outage leaves the bot UI available."""
    while True:
        async with db.tx() as s:
            until = await setting(s, "mt_connect_after", 0)
        if until > time.time():
            await asyncio.sleep(min(60, until - time.time()))
            continue
        try:
            await client.connect()
            me = await client.get_me()
            if not me or me.bot:
                raise ValueError("Требуется повторная авторизация")
            checker.scopes["mt"] = f"mt:{me.id}"
            checker.own_names = {
                name.lower()
                for name in [me.username, *[u.username for u in (me.usernames or []) if u.active]]
                if name
            }
            checker.mt = client
            return
        except Exception as exc:
            await record_error(db, "Подключение MTProto", exc)
            if isinstance(exc, errors.FloodWaitError):
                delay = exc.seconds + 1
            elif isinstance(exc, (ValueError, errors.UnauthorizedError)):
                delay = 600
            else:
                delay = 30
            async with db.tx() as s:
                await set_value(s, "mt_connect_after", time.time() + delay)
            await client.disconnect()
