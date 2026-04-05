import asyncio
import io
import time
import datetime
import pytz
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message, BufferedInputFile
import aiosqlite

TOKEN = "8731417811:AAHNODm11-lRSPN1FYdOmmP-8yNlWGi_lSY"
DB_PATH = "countries.db"
OWNER_ID = 7463430831  # ← вставь свой Telegram ID
MSK = pytz.timezone("Europe/Moscow")

bot = Bot(token=TOKEN)
dp = Dispatcher()

autoupdate_task = None
autoupdate_interval = None
year_task = None


# ══════════════════════════════════════════════
#  БД
# ══════════════════════════════════════════════

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        # Миграция старых БД
        for col, definition in [
            ("population", "BIGINT DEFAULT 0"),
            ("snapshot_budget", "BIGINT DEFAULT 0"),
            ("snapshot_army", "INTEGER DEFAULT 0"),
            ("snapshot_population", "BIGINT DEFAULT 0"),
        ]:
            try:
                await db.execute(f"ALTER TABLE countries ADD COLUMN {col} {definition}")
                await db.commit()
            except Exception:
                pass

        await db.execute("""
            CREATE TABLE IF NOT EXISTS countries (
                user_id             INTEGER PRIMARY KEY,
                username            TEXT,
                country_name        TEXT NOT NULL,
                budget              BIGINT DEFAULT 0,
                army                INTEGER DEFAULT 0,
                population          BIGINT DEFAULT 0,
                alliance            TEXT DEFAULT 'Нет',
                snapshot_budget     BIGINT DEFAULT 0,
                snapshot_army       INTEGER DEFAULT 0,
                snapshot_population BIGINT DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS moderators (
                user_id  INTEGER PRIMARY KEY,
                username TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id      INTEGER,
                recorded_at  INTEGER,
                budget       BIGINT DEFAULT 0,
                army         INTEGER DEFAULT 0,
                population   BIGINT DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS alliances (
                name        TEXT PRIMARY KEY,
                creator_id  INTEGER,
                ally_type   TEXT DEFAULT 'Не указан',
                created_at  INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS ally_history (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                ally_name TEXT,
                username  TEXT,
                country   TEXT,
                joined_at INTEGER
            )
        """)

        for tbl_col in [
            ("alliances", "ally_type",  "TEXT DEFAULT 'Не указан'"),
            ("alliances", "created_at", "INTEGER DEFAULT 0"),
            ("countries", "alliance2",  "TEXT DEFAULT 'Нет'"),
            ("countries", "corruption", "INTEGER DEFAULT 0"),
        ]:
            try:
                await db.execute(f"ALTER TABLE {tbl_col[0]} ADD COLUMN {tbl_col[1]} {tbl_col[2]}")
                await db.commit()
            except Exception:
                pass
        await db.execute("""
            CREATE TABLE IF NOT EXISTS game_settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        # Дефолтные настройки
        await db.execute("""
            INSERT OR IGNORE INTO game_settings (key, value) VALUES
            ('current_year', '1'),
            ('year_hours', '24'),
            ('year_start_ts', '0'),
            ('admin_chat_id', '0')
        """)
        await db.commit()


# ── Настройки ─────────────────────────────────

async def get_setting(key: str) -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT value FROM game_settings WHERE key=?", (key,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else ""


async def set_setting(key: str, value: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO game_settings (key,value) VALUES (?,?)", (key, value))
        await db.commit()


# ── Страны ────────────────────────────────────

async def get_by_username(username: str):
    username = username.lstrip("@").lower()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM countries WHERE LOWER(username)=?", (username,)) as cur:
            return await cur.fetchone()


async def get_all_by_budget():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM countries ORDER BY budget DESC") as cur:
            return await cur.fetchall()


async def get_all_by_army():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM countries ORDER BY army DESC") as cur:
            return await cur.fetchall()


async def get_all_by_population():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM countries ORDER BY population DESC") as cur:
            return await cur.fetchall()


async def get_ranks(user_id: int):
    budget_rows = await get_all_by_budget()
    army_rows   = await get_all_by_army()
    pop_rows    = await get_all_by_population()
    total       = len(budget_rows)
    budget_rank = next((i+1 for i,r in enumerate(budget_rows) if r["user_id"]==user_id), 0)
    army_rank   = next((i+1 for i,r in enumerate(army_rows)   if r["user_id"]==user_id), 0)
    pop_rank    = next((i+1 for i,r in enumerate(pop_rows)    if r["user_id"]==user_id), 0)
    return budget_rank, army_rank, pop_rank, total


async def is_moderator(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT 1 FROM moderators WHERE user_id=?", (user_id,)) as cur:
            return await cur.fetchone() is not None


def is_owner(message: Message) -> bool:
    return message.from_user.id == OWNER_ID


async def has_access(message: Message) -> bool:
    return is_owner(message) or await is_moderator(message.from_user.id)


async def is_admin_chat(chat_id: int) -> bool:
    admin_chat = await get_setting("admin_chat_id")
    return str(chat_id) == admin_chat and admin_chat != "0"


def fmt(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def fmt_short(n: int) -> str:
    if n >= 1_000_000_000: return f"{n/1_000_000_000:.1f}B"
    if n >= 1_000_000:     return f"{n/1_000_000:.1f}M"
    if n >= 1_000:         return f"{n/1_000:.1f}K"
    return str(n)


# ══════════════════════════════════════════════
#  СНИМОК (snapshot) — данные на начало года
# ══════════════════════════════════════════════

async def take_snapshot():
    """Копирует текущие данные в snapshot_ поля — фиксирует начало нового года."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE countries SET
                snapshot_budget=budget,
                snapshot_army=army,
                snapshot_population=population
        """)
        await db.commit()


# ══════════════════════════════════════════════
#  ИСТОРИЯ
# ══════════════════════════════════════════════

async def record_history(user_id: int, budget: int, army: int, population: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO history (user_id, recorded_at, budget, army, population) VALUES (?,?,?,?,?)",
            (user_id, now, budget, army, population)
        )
        await db.commit()


async def record_all_history():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM countries") as cur:
            rows = await cur.fetchall()
    for r in rows:
        await record_history(r["user_id"], r["budget"], r["army"], r["population"])


# ══════════════════════════════════════════════
#  НОВЫЙ ГОД
# ══════════════════════════════════════════════

async def do_new_year():
    """Логика нового года: снимок, +1 к году, оповещение."""
    await record_all_history()
    await take_snapshot()

    current_year = int(await get_setting("current_year")) + 1
    year_hours   = await get_setting("year_hours")
    await set_setting("current_year", str(current_year))

    # Новое время старта
    now_ts = int(time.time())
    await set_setting("year_start_ts", str(now_ts))

    text = (
        f"🎉 <b>Наступил новый год!</b>\n\n"
        f"📅 Текущий год: <b>{current_year}</b>\n"
        f"⏱ Один год длится: <b>{year_hours} ч.</b>\n\n"
        f"Топы и статистика обновлены!"
    )

    # Оповещение в админ-чат
    admin_chat = await get_setting("admin_chat_id")
    if admin_chat and admin_chat != "0":
        try:
            await bot.send_message(int(admin_chat), text, parse_mode="HTML")
        except Exception:
            pass


async def year_loop():
    """Фоновая задача — ждёт до 00:00 МСК через N часов."""
    while True:
        year_hours = float(await get_setting("year_hours"))
        year_start_ts = int(await get_setting("year_start_ts"))

        if year_start_ts == 0:
            # Первый запуск — ставим старт на сегодня 00:00 МСК
            now_msk = datetime.datetime.now(MSK)
            midnight = now_msk.replace(hour=0, minute=0, second=0, microsecond=0)
            year_start_ts = int(midnight.timestamp())
            await set_setting("year_start_ts", str(year_start_ts))

        next_year_ts = year_start_ts + int(year_hours * 3600)
        now_ts = int(time.time())
        wait = next_year_ts - now_ts

        if wait > 0:
            await asyncio.sleep(wait)

        await do_new_year()


def seconds_until(ts: int) -> str:
    diff = ts - int(time.time())
    if diff <= 0:
        return "скоро"
    h = diff // 3600
    m = (diff % 3600) // 60
    return f"{h}ч {m}м"


# ══════════════════════════════════════════════
#  ГРАФИК
# ══════════════════════════════════════════════

def make_budget_chart(rows) -> bytes:
    top    = list(rows[:10])
    names  = [r["country_name"] for r in reversed(top)]
    values = [r["budget"]       for r in reversed(top)]

    fig, ax = plt.subplots(figsize=(11, max(4, len(names) * 0.75 + 1.5)))
    fig.patch.set_facecolor("#0d1117")
    ax.set_facecolor("#0d1117")

    n = len(names)
    colors = []
    for i in range(n):
        rank = n - 1 - i
        if rank == 0:   colors.append("#FFD700")
        elif rank == 1: colors.append("#C0C0C0")
        elif rank == 2: colors.append("#CD7F32")
        else:           colors.append("#2563eb")

    bars = ax.barh(names, values, color=colors, height=0.55, edgecolor="none")
    max_v = max(values) if values else 1
    for bar, val in zip(bars, values):
        ax.text(bar.get_width() + max_v*0.012, bar.get_y()+bar.get_height()/2,
                f"{fmt(val)} $", va="center", ha="left",
                color="white", fontsize=9, fontweight="bold")

    ax.set_xlabel("Госбюджет ($)", color="#888", fontsize=10)
    ax.set_title("💰 ТОП-10 СТРАН ПО БЮДЖЕТУ", color="white",
                 fontsize=13, fontweight="bold", pad=16)
    ax.tick_params(colors="white", labelsize=9)
    for spine in ax.spines.values():
        spine.set_color("#2a2a2a")
    ax.set_xlim(0, max_v*1.28)
    plt.tight_layout()
    buf = io.BytesIO()
    plt.savefig(buf, format="png", dpi=130, facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return buf.read()


# ══════════════════════════════════════════════
#  HELP TEXT
# ══════════════════════════════════════════════

HELP_TEXT = (
    "🌍 <b>Военно-политическая стратегия</b>\n\n"
    "<b>👤 Игрок:</b>\n"
    "/stat @username — статистика страны\n"
    "/history @username — динамика изменений за год\n"
    "/top_money — топ стран по госбюджету\n"
    "/top_army — топ стран по армии\n"
    "/top_pop — топ стран по населению\n"
    "/myid — посмотреть свой Telegram ID\n"
    "/myid @username — посмотреть ID игрока\n"
    "/current_year — текущий год и время до следующего\n\n"
    "<b>🤝 Альянсы:(НЕ РАБОТАЕТ!!)</b>\n"
    "/ally create [название] — создать альянс\n"
    "/ally join [название] — вступить в альянс\n"
    "/ally leave — покинуть альянс\n"
    "/ally delete [название] — удалить альянс\n"
    "/ally stats [название] — состав альянса\n"
    "/ally_top — топ альянсов по участникам\n"
    "/ally_history [название] — история вступлений\n"
    "/ally create [тип] [название] — создать альянс\n"
    "  (типы: Экономический, Политический, Военный, Культурный)\n\n"
    "<b>🛡 Модератор:</b>\n"
    "/set_corruption @username [0-100] — установить уровень коррупции\n"
    "/add_user [страна] [бюджет] [армия] [нас.] — добавить (reply)\n"
    "/add_user @username [страна] [бюджет] [армия] [нас.]\n"
    "/add_user [id] @username [страна] [бюджет] [армия] [нас.]\n"
    "/set_field @username [поле] [значение] — изменить поле страны\n"
    "/set_corruption @username [0-100] — установить уровень коррупции\n"
    "/del_country @username — удалить страну\n"
    "/list_all — список всех стран\n"
    "/reset_top @username — обнулить статистику страны\n\n"
    "<i>Поля для /set_field: budget, army, population, alliance, country_name</i>\n\n"
    "<b>👑 Владелец:</b>\n"
    "/add_mod [id] @username — назначить модератора\n"
    "/del_mod @username — снять модератора\n"
    "/list_mods — список модераторов\n"
    "/set_year [год] [часов] — настроить год (напр. /set_year 1945 48)\n"
    "/set_admin_chat — отметить этот чат как админский\n"
    "/autoupdate on [часы] — автозапись истории\n"
    "/autoupdate off / status\n\n"
)


# ══════════════════════════════════════════════
#  КОМАНДЫ ИГРОКА
# ══════════════════════════════════════════════

@dp.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer(
        "🌍 <b>Добро пожаловать!</b>\n\nЭто бот военно-политической стратегии.\nНапиши /help чтобы увидеть все команды.",
        parse_mode="HTML"
    )


@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(HELP_TEXT, parse_mode="HTML")


@dp.message(Command("myid"))
async def cmd_myid(message: Message):
    parts = message.text.split()
    if message.reply_to_message:
        u = message.reply_to_message.from_user
        await message.answer(
            f"👤 <b>Данные пользователя:</b>\n"
            f"ID: <code>{u.id}</code>\n"
            f"Username: @{u.username or 'не установлен'}",
            parse_mode="HTML"
        )
        return
    if len(parts) >= 2 and parts[1].startswith("@"):
        row = await get_by_username(parts[1])
        if not row:
            await message.answer(f"❌ {parts[1]} не найден в базе данных.")
            return
        await message.answer(
            f"👤 <b>Данные {parts[1]}:</b>\n"
            f"ID: <code>{row['user_id']}</code>\n"
            f"Username: @{row['username']}",
            parse_mode="HTML"
        )
        return
    u = message.from_user
    await message.answer(
        f"👤 <b>Твои данные:</b>\n"
        f"ID: <code>{u.id}</code>\n"
        f"Username: @{u.username or 'не установлен'}",
        parse_mode="HTML"
    )


@dp.message(Command("current_year"))
async def cmd_current_year(message: Message):
    current_year  = await get_setting("current_year")
    year_hours    = await get_setting("year_hours")
    year_start_ts = int(await get_setting("year_start_ts"))
    next_year_ts  = year_start_ts + int(float(year_hours) * 3600)

    await message.answer(
        f"📅 <b>Текущий год: {current_year}</b>\n"
        f"⏱ Один год длится: <b>{year_hours} ч.</b>\n"
        f"⏳ До следующего года: <b>{seconds_until(next_year_ts)}</b>",
        parse_mode="HTML"
    )


def _corruption_line(value: int) -> str:
    if value == 0:
        return "🏛 Коррупция: ✅ <b>0/100</b> — Нет коррупции"
    elif value <= 25:
        return f"🏛 Коррупция: 🟡 <b>{value}/100</b> — Низкая"
    elif value <= 50:
        return f"🏛 Коррупция: 🟠 <b>{value}/100</b> — Умеренная"
    elif value <= 75:
        return f"🏛 Коррупция: 🔴 <b>{value}/100</b> — Высокая"
    else:
        return f"🏛 Коррупция: ☠️ <b>{value}/100</b> — Критическая"


@dp.message(Command("stat"))
async def cmd_stat(message: Message):
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("❌ Укажите юзернейм: /stat @username")
        return

    row = await get_by_username(parts[1])
    if not row:
        await message.answer(f"❌ Игрок {parts[1]} не найден в базе данных.")
        return

    is_admin = await is_admin_chat(message.chat.id)
    current_year = await get_setting("current_year")

    if is_admin:
        # Актуальные данные
        budget = row["budget"]
        army   = row["army"]
        pop    = row["population"]
    else:
        # Данные на начало года (snapshot), если snap == 0 — начальные данные
        budget = row["snapshot_budget"] if row["snapshot_budget"] else row["budget"]
        army   = row["snapshot_army"]   if row["snapshot_army"]   else row["army"]
        pop    = row["snapshot_population"] if row["snapshot_population"] else row["population"]

    budget_rank, army_rank, pop_rank, total = await get_ranks(row["user_id"])

    await message.answer(
        f"📊 <b>Статистика страны</b> (год {current_year})\n\n"
        f"👑 Владелец: @{row['username']}\n"
        f"🏛️ Страна: <b>{row['country_name']}</b>\n"
        f"👥 Население: <b>{fmt(pop)} чел.</b>\n"
        f"💰 Госбюджет: <b>{fmt(budget)} $</b>\n"
        f"⚔️ Армия: <b>{fmt(army)} чел.</b>\n"
        f"🤝 Альянс: <b>{row['alliance']}</b>\n\n"
        f"🏆 Место по бюджету: <b>{budget_rank} из {total}</b>\n"
        f"⚔️ Место по армии: <b>{army_rank} из {total}</b>\n"
        f"👥 Место по населению: <b>{pop_rank} из {total}</b>\n\n"
        + _corruption_line(row['corruption'] if row['corruption'] else 0),
        parse_mode="HTML"
    )


@dp.message(Command("history"))
async def cmd_history(message: Message):
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("❌ Укажите юзернейм: /history @username")
        return

    row = await get_by_username(parts[1])
    if not row:
        await message.answer(f"❌ Игрок {parts[1]} не найден.")
        return

    current_year = await get_setting("current_year")
    year_start_ts = int(await get_setting("year_start_ts"))

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM history WHERE user_id=? AND recorded_at>=? ORDER BY recorded_at ASC",
            (row["user_id"], year_start_ts)
        ) as cur:
            records = await cur.fetchall()

    # Берём snapshot как начало года
    snap_budget = row["snapshot_budget"] if row["snapshot_budget"] else row["budget"]
    snap_army   = row["snapshot_army"]   if row["snapshot_army"]   else row["army"]
    snap_pop    = row["snapshot_population"] if row["snapshot_population"] else row["population"]

    cur_budget = row["budget"]
    cur_army   = row["army"]
    cur_pop    = row["population"]

    def diff_str(new, old):
        d = new - old
        if d > 0: return f"+{fmt_short(d)}"
        if d < 0: return f"-{fmt_short(abs(d))}"
        return "без изменений"

    await message.answer(
        f"📈 <b>Динамика {row['country_name']} за год {current_year}</b>\n\n"
        f"💰 Бюджет: {fmt_short(snap_budget)} → {fmt_short(cur_budget)} ({diff_str(cur_budget, snap_budget)})\n"
        f"⚔️ Армия: {fmt_short(snap_army)} → {fmt_short(cur_army)} ({diff_str(cur_army, snap_army)})\n"
        f"👥 Население: {fmt_short(snap_pop)} → {fmt_short(cur_pop)} ({diff_str(cur_pop, snap_pop)})",
        parse_mode="HTML"
    )


@dp.message(Command("top_money"))
async def cmd_top_money(message: Message):
    rows = await get_all_by_budget()
    if not rows:
        await message.answer("📭 Нет зарегистрированных стран.")
        return

    is_admin = await is_admin_chat(message.chat.id)

    if is_admin:
        display = rows
    else:
        # Используем snapshot
        display = [{**dict(r), "budget": r["snapshot_budget"] if r["snapshot_budget"] else r["budget"]}
                   for r in rows]
        display.sort(key=lambda x: x["budget"], reverse=True)

    chart = make_budget_chart(display)
    await message.answer_photo(photo=BufferedInputFile(chart, filename="top_money.png"))

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    current_year = await get_setting("current_year")
    lines = [f"📋 <b>Рейтинг по бюджету (год {current_year}):</b>\n"]
    for i, r in enumerate(display, 1):
        prefix = medals.get(i, f"{i}.")
        budget = r["budget"] if isinstance(r, dict) else r["budget"]
        name   = r["country_name"] if isinstance(r, dict) else r["country_name"]
        lines.append(f"{prefix} <b>{name}</b> — {fmt(budget)} $")

    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("top_army"))
async def cmd_top_army(message: Message):
    rows = await get_all_by_army()
    if not rows:
        await message.answer("📭 Нет зарегистрированных стран.")
        return

    is_admin = await is_admin_chat(message.chat.id)
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    current_year = await get_setting("current_year")
    lines = [f"⚔️ <b>Рейтинг армий (год {current_year}):</b>\n"]

    if is_admin:
        display = rows
    else:
        display = sorted(rows, key=lambda r: r["snapshot_army"] if r["snapshot_army"] else r["army"], reverse=True)

    for i, r in enumerate(display, 1):
        army = r["army"] if is_admin else (r["snapshot_army"] if r["snapshot_army"] else r["army"])
        prefix = medals.get(i, f"{i}.")
        lines.append(f"{prefix} <b>{r['country_name']}</b> — {fmt(army)} солдат")

    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("top_pop"))
async def cmd_top_pop(message: Message):
    rows = await get_all_by_population()
    if not rows:
        await message.answer("📭 Нет зарегистрированных стран.")
        return

    is_admin = await is_admin_chat(message.chat.id)
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    current_year = await get_setting("current_year")
    lines = [f"👥 <b>Рейтинг по населению (год {current_year}):</b>\n"]

    if is_admin:
        display = rows
    else:
        display = sorted(rows, key=lambda r: r["snapshot_population"] if r["snapshot_population"] else r["population"], reverse=True)

    for i, r in enumerate(display, 1):
        pop = r["population"] if is_admin else (r["snapshot_population"] if r["snapshot_population"] else r["population"])
        prefix = medals.get(i, f"{i}.")
        lines.append(f"{prefix} <b>{r['country_name']}</b> — {fmt(pop)} чел.")

    await message.answer("\n".join(lines), parse_mode="HTML")


# ══════════════════════════════════════════════
#  АЛЬЯНСЫ
# ══════════════════════════════════════════════

# ══════════════════════════════════════════════
#  МОДЕРАТОРСКИЕ КОМАНДЫ
# ══════════════════════════════════════════════

async def _clamp(n: int) -> int:
    """SQLite INTEGER максимум — 8 байт со знаком."""
    MAX = 9_223_372_036_854_775_807
    return min(max(int(n), 0), MAX)


async def _save_country(message, uid, username, cname, budget, army, population):
    budget     = await _clamp(budget)
    army       = await _clamp(army)
    population = await _clamp(population)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO countries (user_id, username, country_name, budget, army, population,
                                   snapshot_budget, snapshot_army, snapshot_population)
            VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                country_name=excluded.country_name,
                budget=excluded.budget,
                army=excluded.army,
                population=excluded.population,
                snapshot_budget=excluded.snapshot_budget,
                snapshot_army=excluded.snapshot_army,
                snapshot_population=excluded.snapshot_population
        """, (uid, username, cname, budget, army, population, budget, army, population))
        await db.commit()
    await record_history(uid, budget, army, population)
    await message.answer(
        f"✅ Страна <b>{cname}</b> для @{username} (ID: <code>{uid}</code>) добавлена.",
        parse_mode="HTML"
    )


@dp.message(Command("add_user"))
async def cmd_add_user(message: Message):
    if not await has_access(message):
        await message.answer("❌ Нет прав.")
        return

    parts = message.text.split(maxsplit=6)

    if message.reply_to_message:
        target = message.reply_to_message.from_user
        uid = target.id
        username = target.username or str(target.id)
        if len(parts) < 2:
            await message.answer("❌ Укажи название: /add_user Россия [бюджет] [армия] [нас.]")
            return
        cname      = parts[1]
        budget     = int(parts[2]) if len(parts) > 2 else 0
        army       = int(parts[3]) if len(parts) > 3 else 0
        population = int(parts[4]) if len(parts) > 4 else 0
        await _save_country(message, uid, username, cname, budget, army, population)
        return

    if len(parts) >= 2 and parts[1].startswith("@"):
        username = parts[1].lstrip("@")
        existing = await get_by_username(username)
        if not existing:
            await message.answer(f"❌ @{username} не найден. Попроси написать /myid или используй reply.")
            return
        uid        = existing["user_id"]
        cname      = parts[2] if len(parts) > 2 else existing["country_name"]
        budget     = int(parts[3]) if len(parts) > 3 else existing["budget"]
        army       = int(parts[4]) if len(parts) > 4 else existing["army"]
        population = int(parts[5]) if len(parts) > 5 else existing["population"]
        await _save_country(message, uid, username, cname, budget, army, population)
        return

    if len(parts) >= 2:
        try:
            uid = int(parts[1])
        except ValueError:
            await message.answer(
                "❌ Формат:\n"
                "• Reply + /add_user Страна [бюджет] [армия] [нас.]\n"
                "• /add_user @username Страна [бюджет] [армия] [нас.]\n"
                "• /add_user 123456789 @username Страна [бюджет] [армия] [нас.]"
            )
            return
        if len(parts) < 4:
            await message.answer("❌ Формат с ID: /add_user 123456789 @username Страна [бюджет] [армия] [нас.]")
            return
        username   = parts[2].lstrip("@")
        cname      = parts[3]
        budget     = int(parts[4]) if len(parts) > 4 else 0
        army       = int(parts[5]) if len(parts) > 5 else 0
        population = int(parts[6]) if len(parts) > 6 else 0
        await _save_country(message, uid, username, cname, budget, army, population)
        return

    await message.answer(
        "❌ Формат:\n"
        "• Reply + /add_user Страна [бюджет] [армия] [нас.]\n"
        "• /add_user @username Страна [бюджет] [армия] [нас.]\n"
        "• /add_user 123456789 @username Страна [бюджет] [армия] [нас.]"
    )


@dp.message(Command("set_field"))
async def cmd_set_field(message: Message):
    if not await has_access(message):
        await message.answer("❌ Нет прав.")
        return

    parts = message.text.split(maxsplit=3)
    if len(parts) < 4:
        await message.answer(
            "❌ Формат: /set_field @username [поле] [значение]\n"
            "Поля: budget, army, population, alliance, country_name"
        )
        return

    username = parts[1].lstrip("@")
    field    = parts[2].lower()
    value    = parts[3]

    allowed = {"budget", "army", "population", "alliance", "country_name"}
    if field not in allowed:
        await message.answer(f"❌ Недопустимое поле. Доступные: {', '.join(allowed)}")
        return

    if field in ("budget", "army", "population"):
        try:
            value = int(value)
        except ValueError:
            await message.answer("❌ Значение должно быть числом.")
            return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            f"UPDATE countries SET {field}=? WHERE LOWER(username)=?",
            (value, username.lower())
        )
        await db.commit()

    await message.answer(f"✅ @{username}: поле <b>{field}</b> → <b>{value}</b>", parse_mode="HTML")


@dp.message(Command("del_country"))
async def cmd_del_country(message: Message):
    if not await has_access(message):
        await message.answer("❌ Нет прав.")
        return
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("❌ Формат: /del_country @username")
        return
    username = parts[1].lstrip("@")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM countries WHERE LOWER(username)=?", (username.lower(),))
        await db.commit()
    await message.answer(f"🗑 Страна @{username} удалена.")


@dp.message(Command("list_all"))
async def cmd_list_all(message: Message):
    if not await has_access(message):
        await message.answer("❌ Нет прав.")
        return
    rows = await get_all_by_budget()
    if not rows:
        await message.answer("База данных пуста.")
        return
    lines = ["📋 <b>Все страны:</b>\n"]
    for i, r in enumerate(rows, 1):
        lines.append(
            f"{i}. <b>{r['country_name']}</b> @{r['username']}\n"
            f"   💰 {fmt(r['budget'])} $ | ⚔️ {fmt(r['army'])} | 👥 {fmt(r['population'])} | 🤝 {r['alliance']}"
        )
    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("reset_top"))
async def cmd_reset_top(message: Message):
    if not await has_access(message):
        await message.answer("❌ Нет прав.")
        return
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("❌ Формат: /reset_top @username")
        return
    username = parts[1].lstrip("@")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE countries SET budget=0, army=0, population=0, snapshot_budget=0, snapshot_army=0, snapshot_population=0 WHERE LOWER(username)=?",
            (username.lower(),)
        )
        await db.commit()
    await message.answer(f"🔄 Статистика @{username} обнулена.")


# ══════════════════════════════════════════════
#  КОРРУПЦИЯ
# ══════════════════════════════════════════════

@dp.message(Command("set_corruption"))
async def cmd_set_corruption(message: Message):
    if not await has_access(message):
        await message.answer("❌ Нет прав.")
        return

    parts = message.text.split()
    if len(parts) < 3:
        await message.answer(
            "❌ Формат: /set_corruption @username [0-100]\n"
            "Пример: /set_corruption @ivanov 45"
        )
        return

    username = parts[1].lstrip("@")
    try:
        value = int(parts[2])
    except ValueError:
        await message.answer("❌ Уровень коррупции должен быть числом от 0 до 100.")
        return

    if not 0 <= value <= 100:
        await message.answer("❌ Уровень коррупции должен быть от 0 до 100.")
        return

    row = await get_by_username(username)
    if not row:
        await message.answer(f"❌ Игрок @{username} не найден.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE countries SET corruption=? WHERE LOWER(username)=?",
            (value, username.lower())
        )
        await db.commit()

    if value == 0:
        emoji = "✅"
        label = "Нет коррупции"
    elif value <= 25:
        emoji = "🟡"
        label = "Низкая"
    elif value <= 50:
        emoji = "🟠"
        label = "Умеренная"
    elif value <= 75:
        emoji = "🔴"
        label = "Высокая"
    else:
        emoji = "☠️"
        label = "Критическая"

    await message.answer(
        f"{emoji} <b>{row['country_name']}</b>\n"
        f"Уровень коррупции: <b>{value}/100</b> — {label}",
        parse_mode="HTML"
    )


# ══════════════════════════════════════════════
#  ТОЛЬКО ВЛАДЕЛЕЦ
# ══════════════════════════════════════════════

@dp.message(Command("add_mod"))
async def cmd_add_mod(message: Message):
    if not is_owner(message):
        await message.answer("❌ Только владелец.")
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 3:
        await message.answer("❌ Формат: /add_mod [user_id] @username")
        return
    try:
        mod_id = int(parts[1])
    except ValueError:
        await message.answer("❌ user_id должен быть числом.")
        return
    mod_username = parts[2].lstrip("@")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO moderators (user_id, username) VALUES (?,?)", (mod_id, mod_username))
        await db.commit()
    await message.answer(f"✅ @{mod_username} (ID: <code>{mod_id}</code>) назначен модератором.", parse_mode="HTML")


@dp.message(Command("del_mod"))
async def cmd_del_mod(message: Message):
    if not is_owner(message):
        await message.answer("❌ Только владелец.")
        return
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("❌ Формат: /del_mod @username")
        return
    username = parts[1].lstrip("@")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM moderators WHERE LOWER(username)=?", (username.lower(),))
        await db.commit()
    await message.answer(f"🗑 @{username} лишён прав модератора.")


@dp.message(Command("list_mods"))
async def cmd_list_mods(message: Message):
    if not is_owner(message):
        await message.answer("❌ Только владелец.")
        return
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM moderators") as cur:
            rows = await cur.fetchall()
    if not rows:
        await message.answer("👮 Модераторов пока нет.")
        return
    lines = ["👮 <b>Список модераторов:</b>\n"]
    for i, r in enumerate(rows, 1):
        lines.append(f"{i}. @{r['username']} — ID: <code>{r['user_id']}</code>")
    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("set_admin_chat"))
async def cmd_set_admin_chat(message: Message):
    if not is_owner(message):
        await message.answer("❌ Только владелец.")
        return
    await set_setting("admin_chat_id", str(message.chat.id))
    await message.answer(
        f"✅ Этот чат отмечен как <b>админский</b>.\n"
        f"ID чата: <code>{message.chat.id}</code>\n\n"
        f"Здесь топы и /stat показывают актуальные данные.",
        parse_mode="HTML"
    )


@dp.message(Command("set_year"))
async def cmd_set_year(message: Message):
    if not is_owner(message):
        await message.answer("❌ Только владелец.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("❌ Формат: /set_year [год] [часов]\nПример: /set_year 1945 48")
        return
    try:
        year  = int(parts[1])
        hours = float(parts[2])
    except ValueError:
        await message.answer("❌ Год и часы должны быть числами.")
        return

    global year_task
    await set_setting("current_year", str(year))
    await set_setting("year_hours", str(hours))

    # Считаем старт: сегодня 00:00 МСК
    now_msk = datetime.datetime.now(MSK)
    midnight = now_msk.replace(hour=0, minute=0, second=0, microsecond=0)
    await set_setting("year_start_ts", str(int(midnight.timestamp())))

    # Перезапускаем задачу года
    if year_task and not year_task.done():
        year_task.cancel()
    year_task = asyncio.create_task(year_loop())

    await message.answer(
        f"✅ Год установлен: <b>{year}</b>\n"
        f"⏱ Один год длится: <b>{hours} ч.</b>\n"
        f"📅 Отсчёт с 00:00 МСК сегодня.",
        parse_mode="HTML"
    )


@dp.message(Command("autoupdate"))
async def cmd_autoupdate(message: Message):
    global autoupdate_task, autoupdate_interval
    if not is_owner(message):
        await message.answer("❌ Только владелец.")
        return

    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("❌ Формат: /autoupdate on [часы] | off | status")
        return

    sub = parts[1].lower()
    if sub == "on":
        hours = float(parts[2]) if len(parts) > 2 else 24.0
        if autoupdate_task and not autoupdate_task.done():
            autoupdate_task.cancel()
        autoupdate_interval = hours
        autoupdate_task = asyncio.create_task(_autoupdate_loop(hours))
        await message.answer(f"✅ Автообновление включено каждые <b>{hours}ч</b>.", parse_mode="HTML")
    elif sub == "off":
        if autoupdate_task and not autoupdate_task.done():
            autoupdate_task.cancel()
            autoupdate_task = None
            autoupdate_interval = None
        await message.answer("🔴 Автообновление отключено.")
    elif sub == "status":
        if autoupdate_task and not autoupdate_task.done():
            await message.answer(f"🟢 Активно, интервал: <b>{autoupdate_interval}ч</b>.", parse_mode="HTML")
        else:
            await message.answer("🔴 Выключено.")
    else:
        await message.answer("❌ Используй: on [часы] | off | status")


async def _autoupdate_loop(hours: float):
    while True:
        await asyncio.sleep(hours * 3600)
        await record_all_history()


# ══════════════════════════════════════════════
#  ЗАПУСК
# ══════════════════════════════════════════════

async def main():
    global year_task
    await init_db()

    # Запускаем таймер года если настроен
    year_hours = await get_setting("year_hours")
    year_start = await get_setting("year_start_ts")
    if year_hours and year_start != "0":
        year_task = asyncio.create_task(year_loop())

    print("✅ Бот запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())


def ts_to_date(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=MSK).strftime("%d.%m.%Y")


def duration_str(start: int, end: int = 0) -> str:
    diff = (end if end else int(time.time())) - start
    days  = diff // 86400
    hours = (diff % 86400) // 3600
    if days > 0:
        return f"{days} д. {hours} ч."
    return f"{hours} ч."


# ══════════════════════════════════════════════
#  НОВЫЕ КОМАНДЫ АЛЬЯНСОВ
# ══════════════════════════════════════════════

@dp.message(Command("ally_top"))
async def cmd_ally_top(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT name, ally_type FROM alliances") as cur:
            alliances = await cur.fetchall()

    if not alliances:
        await message.answer("📭 Альянсов пока нет.")
        return

    counts = []
    async with aiosqlite.connect(DB_PATH) as db:
        for a in alliances:
            async with db.execute(
                "SELECT COUNT(*) FROM countries WHERE LOWER(alliance)=? OR LOWER(alliance2)=?",
                (a["name"].lower(), a["name"].lower())
            ) as cur:
                cnt = (await cur.fetchone())[0]
            counts.append((a["name"], a["ally_type"], cnt))

    counts.sort(key=lambda x: x[2], reverse=True)

    lines = ["🤝 <b>Топ альянсов по участникам:</b>\n"]
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    for i, (name, atype, cnt) in enumerate(counts, 1):
        prefix = medals.get(i, f"{i}.")
        lines.append(f"{prefix} <b>{name}</b> [{atype}] — {cnt} стран")

    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("ally_history"))
async def cmd_ally_history(message: Message):
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("❌ Формат: /ally_history [название]")
        return

    name = parts[1].strip()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM ally_history WHERE LOWER(ally_name)=? ORDER BY joined_at DESC LIMIT 20",
            (name.lower(),)
        ) as cur:
            rows = await cur.fetchall()

    if not rows:
        await message.answer(f"📭 Нет истории вступлений для альянса «{name}».")
        return

    lines = [f"📋 <b>Последние вступления в «{name}»:</b>\n"]
    for r in rows:
        lines.append(f"• <b>{r['country']}</b> @{r['username']} — {ts_to_date(r['joined_at'])}")

    await message.answer("\n".join(lines), parse_mode="HTML")


# ══════════════════════════════════════════════
#  ПЕРЕОПРЕДЕЛЯЕМ /ally (новые правила)
# ══════════════════════════════════════════════

# Удаляем старый обработчик — регистрируем новый поверх
@dp.message(Command("ally"))
async def cmd_ally_v2(message: Message):
    parts = message.text.split(maxsplit=3)
    if len(parts) < 2:
        await message.answer(
            "❌ Формат:\n"
            "/ally create [тип] [название] — создать альянс\n"
            "/ally join [название] — вступить (макс. 2)\n"
            "/ally leave [название] — покинуть\n"
            "/ally delete [название] — удалить (только модер)\n"
            "/ally stats [название] — состав"
        )
        return

    sub = parts[1].lower()
    arg = parts[2].strip() if len(parts) > 2 else ""
    arg2 = parts[3].strip() if len(parts) > 3 else ""

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM countries WHERE user_id=?", (message.from_user.id,)) as cur:
            me = await cur.fetchone()

    if sub == "stats":
        name = arg or arg2
        if not name:
            await message.answer("❌ Укажи название: /ally stats НАТО")
            return
        async with aiosqlite.connect(DB_PATH) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM alliances WHERE LOWER(name)=?", (name.lower(),)) as cur:
                ally_row = await cur.fetchone()
            if not ally_row:
                await message.answer(f"❌ Альянс «{name}» не найден.")
                return
            async with db.execute(
                "SELECT country_name, username FROM countries WHERE LOWER(alliance)=? OR LOWER(alliance2)=?",
                (name.lower(), name.lower())
            ) as cur:
                members = await cur.fetchall()
            # Имя создателя
            async with db.execute("SELECT username FROM countries WHERE user_id=?", (ally_row["creator_id"],)) as cur:
                creator_row = await cur.fetchone()

        creator_name = creator_row["username"] if creator_row else "неизвестен"
        created_at = ally_row["created_at"]

        # Прошло игровых лет
        current_year = int(await get_setting("current_year"))
        year_start_ts = int(await get_setting("year_start_ts"))
        year_hours = float(await get_setting("year_hours") or 24)
        if created_at and year_hours:
            years_passed = int((time.time() - created_at) / (year_hours * 3600))
        else:
            years_passed = 0

        creation_year = current_year - years_passed if current_year > years_passed else 1

        lines = [
            f"🤝 <b>Состав альянса {ally_row['name']}</b>\n",
            f"Тип: <b>{ally_row['ally_type']}</b>",
            f"Владелец: @{creator_name}",
            f"Дата создания: <b>{creation_year} год</b> ({years_passed} лет)\n",
        ]
        for i, m in enumerate(members, 1):
            lines.append(f"{i}. {m['country_name']}")

        await message.answer("\n".join(lines), parse_mode="HTML")
        return

    if sub == "delete":
        if not await has_access(message):
            await message.answer("❌ Удалять альянсы могут только модераторы.")
            return
        name = arg
        if not name:
            await message.answer("❌ Укажи название: /ally delete НАТО")
            return
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("DELETE FROM alliances WHERE LOWER(name)=?", (name.lower(),))
            await db.execute("UPDATE countries SET alliance='Нет' WHERE LOWER(alliance)=?", (name.lower(),))
            await db.execute("UPDATE countries SET alliance2='Нет' WHERE LOWER(alliance2)=?", (name.lower(),))
            await db.commit()
        await message.answer(f"🗑 Альянс <b>«{name}»</b> удалён.", parse_mode="HTML")
        return

    if not me:
        await message.answer("❌ У вас нет зарегистрированной страны.")
        return

    if sub == "create":
        # /ally create ТипАльянса НазваниеАльянса
        if not arg or not arg2:
            await message.answer(
                "❌ Формат: /ally create [тип] [название]\n"
                "Пример: /ally create Экономический НАТО\n"
                "Типы: Экономический, Политический, Военный, Культурный"
            )
            return
        ally_type = arg
        name = arg2
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT 1 FROM alliances WHERE LOWER(name)=?", (name.lower(),)) as cur:
                if await cur.fetchone():
                    await message.answer(f"❌ Альянс «{name}» уже существует.")
                    return
            now_ts = int(time.time())
            await db.execute(
                "INSERT INTO alliances (name, creator_id, ally_type, created_at) VALUES (?,?,?,?)",
                (name, message.from_user.id, ally_type, now_ts)
            )
            # Вступаем автоматически
            if me["alliance"] == "Нет" or not me["alliance"]:
                await db.execute("UPDATE countries SET alliance=? WHERE user_id=?", (name, message.from_user.id))
            elif me["alliance2"] == "Нет" or not me["alliance2"]:
                await db.execute("UPDATE countries SET alliance2=? WHERE user_id=?", (name, message.from_user.id))
            await db.execute(
                "INSERT INTO ally_history (ally_name, username, country, joined_at) VALUES (?,?,?,?)",
                (name, me["username"], me["country_name"], int(time.time()))
            )
            await db.commit()
        await message.answer(
            f"✅ Альянс <b>«{name}»</b> [{ally_type}] создан!\nВы автоматически вступили в него.",
            parse_mode="HTML"
        )

    elif sub == "join":
        name = arg
        if not name:
            await message.answer("❌ Укажи название: /ally join НАТО")
            return

        # Проверяем лимит 2 альянса
        ally1 = me["alliance"] if me["alliance"] and me["alliance"] != "Нет" else ""
        ally2 = me["alliance2"] if me["alliance2"] and me["alliance2"] != "Нет" else ""
        if ally1 and ally2:
            await message.answer(
                f"❌ Вы уже состоите в 2 альянсах: <b>{ally1}</b> и <b>{ally2}</b>.\n"
                "Покиньте один перед вступлением: /ally leave [название]",
                parse_mode="HTML"
            )
            return

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT name FROM alliances WHERE LOWER(name)=?", (name.lower(),)) as cur:
                real = await cur.fetchone()
            if not real:
                await message.answer(f"❌ Альянс «{name}» не найден.")
                return
            real_name = real[0]
            if not ally1:
                await db.execute("UPDATE countries SET alliance=? WHERE user_id=?", (real_name, message.from_user.id))
            else:
                await db.execute("UPDATE countries SET alliance2=? WHERE user_id=?", (real_name, message.from_user.id))
            await db.execute(
                "INSERT INTO ally_history (ally_name, username, country, joined_at) VALUES (?,?,?,?)",
                (real_name, me["username"], me["country_name"], int(time.time()))
            )
            await db.commit()
        await message.answer(
            f"✅ <b>{me['country_name']}</b> вступила в альянс <b>«{real_name}»</b>.",
            parse_mode="HTML"
        )

    elif sub == "leave":
        name = arg
        if not name:
            await message.answer("❌ Укажи название: /ally leave НАТО")
            return
        async with aiosqlite.connect(DB_PATH) as db:
            if me["alliance"] and me["alliance"].lower() == name.lower():
                await db.execute("UPDATE countries SET alliance='Нет' WHERE user_id=?", (message.from_user.id,))
            elif me["alliance2"] and me["alliance2"].lower() == name.lower():
                await db.execute("UPDATE countries SET alliance2='Нет' WHERE user_id=?", (message.from_user.id,))
            else:
                await message.answer(f"❌ Вы не состоите в альянсе «{name}».")
                return
            await db.commit()
        await message.answer(f"✅ <b>{me['country_name']}</b> покинула альянс <b>«{name}»</b>.", parse_mode="HTML")

    else:
        await message.answer("❌ Неизвестная подкоманда. Используй: create / join / leave / delete / stats")


# ══════════════════════════════════════════════
#  ОБНОВЛЕНИЕ HELP_TEXT (добавляем новые команды)
# ══════════════════════════════════════════════

HELP_WAR_ADDON = (
    "\n<b>⚔️ Война (модератор):</b>\n"
    "/war @user1 @user2 — объявить войну\n"
    "/war stat — все войны (идущие и завершённые)\n"
    "/war_stat [номер] — детали войны\n"
    "/war_top — рейтинг побед и агрессоров\n"
    "/end_war [id] [@победитель|draw] [потери...] — завершить войну\n\n"
    "<b>🤝 Новые команды альянсов:</b>\n"
    "/ally_top — топ альянсов по участникам\n"
    "/ally_history [название] — история вступлений\n"
    "/ally create [тип] [название] — создать альянс\n"
    "  (типы: Экономический, Политический, Военный, Культурный)\n"
)

