"""Игривая мафия 18+ в BDSM-стиле. aiogram 3.x

Запуск:
    pip install aiogram
    export BOT_TOKEN="токен_от_BotFather"
    python mafia_bot.py

Команды: /game (лобби), /begin (старт), /stop (выйти из игры/лобби), /cancel (отмена игры).
Важно: каждый игрок должен хотя бы раз написать боту в личку (/start), иначе роль не придёт.
"""
import asyncio
import os
import random
from collections import Counter

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)

bot = Bot(os.environ["BOT_TOKEN"])
dp = Dispatcher()
games: dict[int, "Game"] = {}

NIGHT_SEC, DAY_SEC = 45, 60
ROLE_NAME = {
    "dom": "💋 Доминатриса",
    "obs": "🔍 Наблюдатель",
    "guard": "🛡 Страж стоп-слова",
    "sub": "🎀 Сабмиссив",
}

# ---- Тексты игры: правьте под себя ----
NIGHT_INTRO = "🌙 Наступила ночь. Свет приглушён, в клубе шуршат плётки и интриги... Кто-то уже строит коварные планы 😏"
KILL_LINES = [
    "😈 Утром выяснилось: {name} была выведена из игры. Говорят, ушла красиво и с хлопком двери.",
    "🔗 {name} попала в немилость к Доминатрисам и покидает вечеринку.",
    "💥 {name} слишком громко шутила — и вот результат. Выбывает!",
]
SAVE_LINE = "🛡 Ночью кого-то пытались вывести из игры, но Страж вовремя сказал стоп-слово. Все живы!"
DAY_INTRO = "☀️ Утро в клубе. Кофе, подозрения и подколки. Обсуждайте и голосуйте: кого изгнать? 👇"


class Game:
    def __init__(self, chat_id: int):
        self.chat_id = chat_id
        self.players: dict[int, str] = {}
        self.roles: dict[int, str] = {}
        self.alive: set[int] = set()
        self.phase = "lobby"
        self.actions: dict[int, int] = {}
        self.pending: set[int] = set()
        self.votes: dict[int, int] = {}
        self.ev = asyncio.Event()
        self.task: asyncio.Task | None = None

    def kb(self, prefix: str, targets) -> InlineKeyboardMarkup:
        rows = [[InlineKeyboardButton(text=self.players[t],
                                      callback_data=f"{prefix}:{self.chat_id}:{t}")]
                for t in targets]
        return InlineKeyboardMarkup(inline_keyboard=rows)

    def winner(self) -> str | None:
        doms = sum(1 for u in self.alive if self.roles[u] == "dom")
        others = len(self.alive) - doms
        if doms == 0:
            return "🎀 Победили Сабмиссивы! Доминатрис разоблачили, клуб спасён."
        if doms >= others:
            return "💋 Победили Доминатрисы! Клубом теперь правят они."
        return None


# ---------- Лобби ----------
@dp.message(Command("start"), F.chat.type == "private")
async def start_dm(m: Message):
    await m.answer("Привет! Теперь я могу присылать тебе тайную роль. Возвращайся в групповой чат 😉")


@dp.message(Command("game"), F.chat.type.in_({"group", "supergroup"}))
async def cmd_game(m: Message):
    if m.chat.id in games:
        return await m.answer("Игра уже идёт или собирается лобби.")
    games[m.chat.id] = Game(m.chat.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔞 Мне есть 18, я в игре", callback_data="join")]])
    await m.answer(
        "🔞 Мафия «Клуб без стоп-слов». Только для совершеннолетних!\n"
        "Нажимая кнопку, ты подтверждаешь, что тебе 18+ и тебе комфортен такой стиль.\n"
        "Выйти можно в любой момент командой /stop. Минимум 4 игрока, старт — /begin.",
        reply_markup=kb)


@dp.callback_query(F.data == "join")
async def cb_join(c: CallbackQuery):
    g = games.get(c.message.chat.id)
    if not g or g.phase != "lobby":
        return await c.answer("Лобби закрыто", show_alert=True)
    g.players[c.from_user.id] = c.from_user.first_name
    await c.answer("Ты в игре!")
    await c.message.answer(f"✅ {c.from_user.first_name} в игре. Всего: {len(g.players)}")


@dp.message(Command("begin"), F.chat.type.in_({"group", "supergroup"}))
async def cmd_begin(m: Message):
    g = games.get(m.chat.id)
    if not g or g.phase != "lobby":
        return await m.answer("Сначала /game")
    if len(g.players) < 4:
        return await m.answer("Нужно минимум 4 игрока.")
    ids = list(g.players)
    random.shuffle(ids)
    n = len(ids)
    doms = max(1, n // 3)
    roles = ["dom"] * doms + ["obs"] + (["guard"] if n >= 5 else [])
    roles += ["sub"] * (n - len(roles))
    g.roles = dict(zip(ids, roles))
    g.alive = set(ids)
    failed = []
    for uid, r in g.roles.items():
        try:
            await bot.send_message(uid, f"Твоя роль: {ROLE_NAME[r]}\nТсс, никому не говори 🤫")
        except Exception:
            failed.append(g.players[uid])
    if failed:
        del games[m.chat.id]
        return await m.answer("Не могу написать в личку: " + ", ".join(failed) +
                              ". Пусть откроют бота и нажмут /start, затем /game заново.")
    await m.answer(f"🎭 Роли розданы! Доминатрис: {doms}. Игра начинается...")
    g.task = asyncio.create_task(run_game(g))


@dp.message(Command("stop"), F.chat.type.in_({"group", "supergroup"}))
async def cmd_stop(m: Message):
    g = games.get(m.chat.id)
    uid = m.from_user.id
    if not g or uid not in g.players:
        return
    g.players.pop(uid) if g.phase == "lobby" else g.alive.discard(uid)
    await m.answer(f"🛑 {m.from_user.first_name} сказал(а) стоп-слово и выходит из игры. Уважаем!")
    g.pending.discard(uid)
    g.ev.set()


@dp.message(Command("cancel"), F.chat.type.in_({"group", "supergroup"}))
async def cmd_cancel(m: Message):
    g = games.pop(m.chat.id, None)
    if g and g.task:
        g.task.cancel()
    await m.answer("Игра отменена.")


# ---------- Ход игры ----------
async def run_game(g: Game):
    try:
        while True:
            await night(g)
            if (w := g.winner()):
                break
            await day(g)
            if (w := g.winner()):
                break
        reveal = "\n".join(f"{g.players[u]} — {ROLE_NAME[r]}" for u, r in g.roles.items())
        await bot.send_message(g.chat_id, f"{w}\n\nРоли:\n{reveal}")
    finally:
        games.pop(g.chat_id, None)


async def night(g: Game):
    g.phase = "night"
    g.actions, g.pending = {}, set()
    await bot.send_message(g.chat_id, NIGHT_INTRO)
    for uid in g.alive:
        r = g.roles[uid]
        if r == "sub":
            continue
        if r == "dom":
            targets = [t for t in g.alive if g.roles[t] != "dom"]
            text = "Кого выводим из игры этой ночью? 😈"
        elif r == "obs":
            targets = [t for t in g.alive if t != uid]
            text = "Чью роль хочешь проверить? 🔍"
        else:
            targets = list(g.alive)
            text = "Кого защитить стоп-словом? (можно себя) 🛡"
        try:
            await bot.send_message(uid, text, reply_markup=g.kb("n", targets))
            g.pending.add(uid)
        except Exception:
            pass
    g.ev = asyncio.Event()
    if not g.pending:
        g.ev.set()
    try:
        await asyncio.wait_for(g.ev.wait(), NIGHT_SEC)
    except asyncio.TimeoutError:
        pass

    kills = Counter(t for u, t in g.actions.items() if g.roles[u] == "dom" and t in g.alive)
    saved = next((t for u, t in g.actions.items() if g.roles[u] == "guard"), None)
    for u, t in g.actions.items():
        if g.roles[u] == "obs" and t in g.roles:
            try:
                await bot.send_message(u, f"{g.players[t]} — {ROLE_NAME[g.roles[t]]}")
            except Exception:
                pass
    if kills:
        victim = kills.most_common(1)[0][0]
        if victim == saved:
            await bot.send_message(g.chat_id, SAVE_LINE)
        else:
            g.alive.discard(victim)
            await bot.send_message(g.chat_id, random.choice(KILL_LINES).format(name=g.players[victim]))
    else:
        await bot.send_message(g.chat_id, "Ночь прошла тихо... подозрительно тихо 🤨")


async def day(g: Game):
    g.phase, g.votes = "day", {}
    names = "\n".join(f"• {g.players[u]}" for u in g.alive)
    await bot.send_message(g.chat_id, f"{DAY_INTRO}\n\nВ игре:\n{names}",
                           reply_markup=g.kb("v", g.alive))
    g.ev = asyncio.Event()
    try:
        await asyncio.wait_for(g.ev.wait(), DAY_SEC)
    except asyncio.TimeoutError:
        pass
    g.phase = "resolve"
    top = Counter(g.votes.values()).most_common(2)
    if not top or (len(top) > 1 and top[0][1] == top[1][1]):
        await bot.send_message(g.chat_id, "🤷 Мнения разделились — сегодня никого не изгоняем.")
    else:
        out = top[0][0]
        g.alive.discard(out)
        await bot.send_message(
            g.chat_id, f"🚪 {g.players[out]} изгнан(а) из клуба. Роль: {ROLE_NAME[g.roles[out]]}")


@dp.callback_query(F.data.startswith("n:"))
async def cb_night(c: CallbackQuery):
    _, chat, target = c.data.split(":")
    g = games.get(int(chat))
    uid = c.from_user.id
    if not g or g.phase != "night" or uid not in g.pending:
        return await c.answer("Не сейчас", show_alert=True)
    g.actions[uid] = int(target)
    g.pending.discard(uid)
    await c.message.edit_text("Выбор принят ✅")
    if not g.pending:
        g.ev.set()


@dp.callback_query(F.data.startswith("v:"))
async def cb_vote(c: CallbackQuery):
    _, chat, target = c.data.split(":")
    g = games.get(int(chat))
    uid = c.from_user.id
    if not g or g.phase != "day" or uid not in g.alive:
        return await c.answer("Голосовать могут только живые игроки", show_alert=True)
    g.votes[uid] = int(target)
    await c.answer("Голос принят")
    if len(g.votes) >= len(g.alive):
        g.ev.set()


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
