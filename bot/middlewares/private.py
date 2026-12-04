from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery


class PrivateOnly(BaseMiddleware):
    async def __call__(self, handler, event, data):
        message = event.message if isinstance(event, CallbackQuery) else event
        if getattr(getattr(message, "chat", None), "type", None) != "private" or not event.from_user:
            if isinstance(event, CallbackQuery):
                await event.answer("Откройте личный чат с ботом.")
            return
        return await handler(event, data)
