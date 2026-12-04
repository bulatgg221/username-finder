import asyncio
import os
import sys

from aiogram import Dispatcher
from aiogram.types import BotCommand
from filelock import FileLock, Timeout

from bot.handlers.interface import Interface
from config import DATA, Config
from core.checker import Checker
from database.repository import Store
from services.network import RouteError, make_bot
from services.notifications import sender
from services.telegram import attach_mt, make_client


async def serve():
    config = Config.load()
    bot = make_bot(config.token.get_secret_value(), config.route.get_secret_value())
    db = Store(DATA / "finder.sqlite3")
    await db.open()
    mt = None
    workers = []
    try:
        checker = Checker(db, bot)
        if config.session.get_secret_value() and config.api_id and config.api_hash.get_secret_value():
            mt = make_client(config)
            workers.append(asyncio.create_task(attach_mt(db, checker, mt)))
        app = Interface(db, bot, checker, config.owner)
        dp = Dispatcher()
        dp.include_router(app.router)
        await bot.delete_webhook(drop_pending_updates=False)
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Главное меню"),
                BotCommand(command="help", description="Справка"),
            ]
        )
        workers.extend(
            asyncio.create_task(task)
            for task in (app.scheduler.run(), sender(db, bot), app.progress_updates())
        )
        print("Username Finder запущен. Откройте вашего бота в Telegram и нажмите /start.", flush=True)
        await dp.start_polling(
            bot, allowed_updates=["message", "callback_query"], close_bot_session=False
        )
    finally:
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        if mt:
            await mt.disconnect()
        await bot.session.close()
        await db.engine.dispose()


async def supervise():
    from aiogram.exceptions import (
        TelegramNetworkError,
        TelegramRetryAfter,
        TelegramServerError,
    )

    while True:
        try:
            await serve()
            return
        except (
            TelegramNetworkError,
            TelegramServerError,
            OSError,
            TimeoutError,
            ConnectionError,
            TelegramRetryAfter,
        ) as exc:
            print(
                "Telegram временно недоступен. Повторю подключение. Проверьте соединение сервера с Telegram.",
                flush=True,
            )
            await asyncio.sleep(max(15, getattr(exc, "retry_after", 0) + 1))


if __name__ == "__main__":
    if os.name != "nt":
        os.umask(0o077)
    DATA.mkdir(parents=True, mode=0o700, exist_ok=True)
    try:
        with FileLock(str(DATA / "finder.lock"), timeout=0):
            asyncio.run(supervise())
    except Timeout:
        sys.exit("Бот уже запущен с этой базой.")
    except KeyboardInterrupt:
        pass
    except RouteError as exc:
        sys.exit(str(exc) + " Откройте settings.bat для смены подключения.")
    except (ValueError, RuntimeError):
        sys.exit("Не удалось загрузить конфигурацию. Проверьте параметры подключения в окружении или в мастере настройки.")
