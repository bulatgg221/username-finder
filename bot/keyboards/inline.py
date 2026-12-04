from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

HOME = ("⌂ Главное меню", "home")


def kb(rows):
    def button(pair):
        label, target = pair
        if target.startswith("https://"):
            return InlineKeyboardButton(text=label, url=target)
        return InlineKeyboardButton(text=label, callback_data=target)

    return InlineKeyboardMarkup(inline_keyboard=[[button(b) for b in row] for row in rows if row])


def grid(items, width=2):
    return [items[i : i + width] for i in range(0, len(items), width)]


def pages(base, page, more):
    return ([("‹ Назад", f"{base}:{page - 1}")] if page else []) + (
        [("Далее ›", f"{base}:{page + 1}")] if more else []
    )
