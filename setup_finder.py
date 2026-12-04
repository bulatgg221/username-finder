"""One-time host setup. Credentials are entered only on the machine running the bot."""

import argparse
import asyncio
import getpass
import os
import secrets
import sys
import time
import webbrowser

from aiogram.exceptions import TelegramNetworkError
from filelock import FileLock, Timeout
from telethon import TelegramClient, errors
from telethon.sessions import StringSession

from config import DATA
from services.network import RouteError, make_bot, mt_proxy
from services.vault import load, save


class Cancel(Exception):
    pass


class Dialog:
    def __init__(self, desktop):
        self.root = None
        if desktop:
            import tkinter as tk

            self.root = tk.Tk()
            self.root.withdraw()
            self.root.attributes("-topmost", True)

    def ask(self, prompt, secret=False):
        if self.root:
            from tkinter.simpledialog import askstring

            answer = askstring("Username Finder", prompt, parent=self.root, show="*" if secret else None)
        else:
            answer = (getpass.getpass if secret else input)(prompt + " ")
        if answer is None:
            raise Cancel()
        return answer.strip()

    def yes(self, prompt):
        if self.root:
            from tkinter.messagebox import askyesno

            return askyesno("Username Finder", prompt, parent=self.root)
        return input(prompt + " [д/Н] ").strip().lower() in ("д", "да", "y", "yes")

    def info(self, message):
        if self.root:
            from tkinter.messagebox import showinfo

            showinfo("Username Finder", message, parent=self.root)
        else:
            print(message, flush=True)

    def choose_route(self, current):
        choices = [
            ("Прямое / VPN", "direct"),
            ("Системный прокси", "system"),
            ("Указать прокси", "manual"),
        ]
        initial = current if current in ("direct", "system") else "manual"
        if not self.root:
            while True:
                raw = self.ask(
                    "Подключение: 1 — прямое / VPN, 2 — системный прокси, 3 — указать прокси. Enter — сохранить текущее."
                )
                if not raw:
                    return current
                if raw in ("1", "2"):
                    return choices[int(raw) - 1][1]
                if raw == "3":
                    return self.ask("URL прокси (socks5:// или http://)", True)
        import tkinter as tk
        from tkinter import ttk

        win = tk.Toplevel(self.root)
        win.title("Username Finder · Подключение")
        win.resizable(False, False)
        frame = ttk.Frame(win, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Как подключаться к Telegram?", font=("Segoe UI", 12, "bold")).pack(
            anchor="w"
        )
        mode = tk.StringVar(master=win, value=initial)
        address = tk.StringVar(master=win, value=current if initial == "manual" else "")
        for label, value in choices:
            ttk.Radiobutton(frame, text=label, value=value, variable=mode).pack(anchor="w", pady=2)
        ttk.Label(
            frame,
            text="Для ручного режима вставьте адрес из настроек VPN.\nФормат: socks5://хост:порт или http://хост:порт.",
        ).pack(anchor="w", pady=(8, 4))
        entry = ttk.Entry(frame, width=52, textvariable=address, show="*")
        entry.pack(fill="x")

        def toggle(*_):
            entry.configure(state="normal" if mode.get() == "manual" else "disabled")
            if mode.get() == "manual":
                entry.focus_set()

        mode.trace_add("write", toggle)
        toggle()
        result = []

        def accept(*_):
            result.append(address.get().strip() if mode.get() == "manual" else mode.get())
            win.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(anchor="e", pady=(14, 0))
        ttk.Button(buttons, text="Отмена", command=win.destroy).pack(side="left", padx=6)
        ttk.Button(buttons, text="Проверить подключение", command=accept).pack(side="left")
        win.bind("<Return>", accept)
        win.bind("<Escape>", lambda _: win.destroy())
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.grab_set()
        win.focus_force()
        self.root.wait_window(win)
        if not result:
            raise Cancel()
        return result[0]

    def pair_link(self, url):
        if self.root:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.root.update()
            webbrowser.open(url)
            self.info(
                "Ссылка привязки скопирована и открыта. Нажмите «Запустить» в Telegram от своего аккаунта, затем нажмите OK. Ссылка действует пять минут."
            )
        else:
            self.info(
                "Откройте ссылку со своего аккаунта и нажмите «Запустить». Ссылка действует пять минут.\n"
                + url
            )


async def pair(bot, username, ui):
    nonce = secrets.token_urlsafe(20)
    until = time.monotonic() + 300
    ui.pair_link("https://t.me/" + username + "?start=" + nonce)
    offset = None
    while time.monotonic() < until:
        updates = await bot.get_updates(offset=offset, timeout=5, allowed_updates=["message"])
        for update in updates:
            offset = update.update_id + 1
            m = update.message
            if m and m.chat.type == "private" and m.from_user and m.text == "/start " + nonce:
                # Confirm this one-time update so the normal bot does not reopen it later.
                await bot.get_updates(offset=offset, limit=1, timeout=0)
                return m.from_user.id
    raise ValueError("Время привязки истекло. Запустите мастер снова.")


async def authorize_mt(ui, values):
    api_id = int(ui.ask("Введите api_id с my.telegram.org → API development tools"))
    api_hash = ui.ask("Введите api_hash", True)
    client = TelegramClient(
        StringSession(),
        api_id,
        api_hash,
        receive_updates=False,
        flood_sleep_threshold=0,
        request_retries=0,
        proxy=mt_proxy(values.get("route", "direct")),
        connection_retries=1,
        timeout=12,
    )
    try:
        await client.connect()
        phone = ui.ask("Номер личного аккаунта Telegram в международном формате")
        sent = await client.send_code_request(phone)
        code = ui.ask("Одноразовый код входа из Telegram", True)
        try:
            await client.sign_in(phone, code, phone_code_hash=sent.phone_code_hash)
        except errors.SessionPasswordNeededError:
            await client.sign_in(password=ui.ask("Пароль двухэтапной аутентификации", True))
        me = await client.get_me()
        if not me or me.bot:
            raise ValueError("Нужен личный аккаунт Telegram.")
        values.update(api_id=api_id, api_hash=api_hash, session=client.session.save())
    finally:
        await client.disconnect()


async def verified_connection(ui, token, current):
    while True:
        route = ui.choose_route(current)
        try:
            bot = make_bot(token, route)
        except RouteError as exc:
            ui.info(str(exc))
            continue
        try:
            me = await bot.get_me(request_timeout=12)
            return bot, me, route
        except (TelegramNetworkError, TimeoutError, OSError):
            await bot.session.close()
            hint = (
                "Включите VPN для всей Windows (TUN), либо выберите системный или ручной прокси."
                if route == "direct"
                else "Проверьте, что прокси запущен, а его протокол, адрес и порт указаны верно."
            )
            ui.info(
                "За 12 секунд мастер не смог получить ответ от Telegram Bot API. "
                + hint
                + "\nМожно выбрать подключение ещё раз без повторного ввода токена."
            )
            current = route
        except BaseException:
            await bot.session.close()
            raise


async def configure(ui):
    values = load()
    if not values.get("token") or ui.yes("Заменить токен существующего бота?"):
        token = ui.ask("Токен бота от @BotFather (команда /newbot)", True)
        if token != values.get("token"):
            values.pop("owner", None)
        values["token"] = token
    bot, me, values["route"] = await verified_connection(
        ui, values["token"], values.get("route", "direct")
    )
    async with bot:
        if not values.get("owner") or ui.yes("Заново привязать владельца /admin?"):
            if ui.yes(
                "Вы знаете свой числовой Telegram ID? Выберите «Нет» для привязки кнопкой в Telegram."
            ):
                uid = int(ui.ask("Ваш числовой Telegram ID (личный аккаунт)"))
                if not 0 < uid <= 2**63 - 1:
                    raise ValueError("Введите положительный Telegram ID.")
            else:
                hook = await bot.get_webhook_info()
                if hook.url:
                    raise ValueError(
                        "У бота настроен webhook. Для привязки укажите числовой ID или используйте нового бота."
                    )
                uid = await pair(bot, me.username, ui)
            values["owner"] = uid
    save(values)
    if ui.yes(
        "Подключить личную сессию MTProto для подтверждения свободных имён? В режиме Bot API достаточно уже введённого токена."
    ):
        await authorize_mt(ui, values)
        save(values)
    elif values.get("session") and ui.yes("Удалить сохранённую сессию MTProto с этого устройства?"):
        for k in ("api_id", "api_hash", "session"):
            values.pop(k, None)
        save(values)
    ui.info("Готово. Запустите бота и откройте @" + me.username + " → /start.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gui", action="store_true")
    args = parser.parse_args()
    if os.name != "nt":
        os.umask(0o077)
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    ui = Dialog(args.gui)
    try:
        with FileLock(str(DATA / "finder.lock"), timeout=0):
            asyncio.run(configure(ui))
    except Cancel:
        sys.exit(1)
    except Timeout:
        ui.info("Остановите запущенный экземпляр бота перед настройкой.")
        sys.exit(1)
    except Exception as exc:
        details = {
            "TelegramNetworkError": "Связь с Telegram прервалась. Проверьте VPN или прокси и повторите настройку.",
            "ConnectionError": "Нет соединения с дата-центром Telegram. Проверьте, пропускает ли VPN или прокси подключения MTProto.",
            "TelegramUnauthorizedError": "Токен отклонён Telegram.",
            "TokenValidationError": "Проверьте формат токена.",
            "PhoneCodeInvalidError": "Telegram отклонил код входа.",
            "PasswordHashInvalidError": "Неверный пароль 2FA.",
        }
        msg = details.get(type(exc).__name__, "Проверьте подключение и введённые данные.")
        if isinstance(exc, errors.FloodWaitError):
            msg = f"Telegram запросил паузу {exc.seconds} сек."
        ui.info(msg + "\nТип ошибки: " + type(exc).__name__)
        sys.exit(1)
