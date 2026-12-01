import jdatetime
import os
import json
import requests
from datetime import datetime, timedelta
import sqlite3
import telebot
from telebot import types
from dotenv import load_dotenv


import time
import datetime as _sl_datetime
import threading

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

_HTTP_CACHE = {}
_HTTP_CACHE_LOCK = threading.Lock()
_ORIGINAL_REQUESTS_GET = requests.get

def _fast_cached_get(*args, **kwargs):
    cache_key = repr((args, sorted(kwargs.items())))
    with _HTTP_CACHE_LOCK:
        cached = _HTTP_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] < 15:
            return cached[1]
    response = _ORIGINAL_REQUESTS_GET(*args, **kwargs)
    if response.ok:
        with _HTTP_CACHE_LOCK:
            _HTTP_CACHE[cache_key] = (time.monotonic(), response)
    return response

requests.get = _fast_cached_get


load_dotenv(dotenv_path=os.path.join(BASE_DIR, ".env"), override=False)

# === SPORTLIVE GROQ AI ASSISTANT ===
AI_CHAT_USERS = set()
AI_CHAT_HISTORY = {}
GROQ_MODEL = "openai/gpt-oss-20b"


TOKEN = os.getenv("BOT_TOKEN")
SPORTAPI_KEY = os.getenv("SPORTAPI_KEY")
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
LIVE_API_PORT = int(os.getenv("PORT", os.getenv("LIVE_API_PORT", "8081")) or "8081")
LIVE_API_CORS_ORIGIN = os.getenv("LIVE_API_CORS_ORIGIN", "").strip().rstrip("/")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "").strip().lstrip("@")
VIP_PAYMENT_INFO = os.getenv("VIP_PAYMENT_INFO", "").strip()
VIP_PRICE = os.getenv("VIP_PRICE", "").strip()
try:
    VIP_DURATION_DAYS = max(1, int(os.getenv("VIP_DURATION_DAYS", "30") or "30"))
except ValueError:
    VIP_DURATION_DAYS = 30

if not TOKEN:
    raise ValueError("توکن تلگرام تنظیم نشده است!")

bot = telebot.TeleBot(TOKEN)

DB = os.path.join(BASE_DIR, "sportlive.db")

TEAMS = [
    "سپاهان",
    "پرسپولیس",
    "فولاد",
    "استقلال",
    "تراکتور",
    "آلومینیوم اراک",
    "چادرملو اردکان",
    "فجر سپاسی",
    "گل گهر",
    "خیبر خرم آباد",
    "ذوب آهن",
    "پیکان",
    "استقلال خوزستان",
    "نساجی مازندران",
    "صنعت نفت آبادان",
    "ملوان",
    "شمس آذر قزوین",
    "مس شهر بابک"
]


def init_db():
    """ایجاد جدول‌ها و سازگاری با دیتابیس نسخه‌های قبلی."""
    conn = sqlite3.connect(DB)
    try:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                team TEXT
            )
        """)

        # اگر دیتابیس قدیمی ستون telegram_id داشته باشد، داده‌ها حفظ می‌شوند.
        cur.execute("PRAGMA table_info(users)")
        columns = {row[1] for row in cur.fetchall()}

        if "user_id" not in columns:
            cur.execute("ALTER TABLE users ADD COLUMN user_id INTEGER")
            if "telegram_id" in columns:
                cur.execute(
                    "UPDATE users SET user_id = telegram_id "
                    "WHERE user_id IS NULL"
                )

        if "team" not in columns:
            cur.execute("ALTER TABLE users ADD COLUMN team TEXT")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS team_honours (
                team TEXT PRIMARY KEY,
                honours TEXT NOT NULL DEFAULT ''
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS vip_subscriptions (
                user_id INTEGER PRIMARY KEY,
                expires_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS vip_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                file_id TEXT,
                note TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS user_states (
                user_id INTEGER PRIMARY KEY,
                state TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS support_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        conn.commit()
    finally:
        conn.close()


def save_team(user_id, team):
    conn = sqlite3.connect(DB)
    try:
        cur = conn.cursor()
        cur.execute("SELECT rowid FROM users WHERE user_id = ? LIMIT 1", (user_id,))
        existing = cur.fetchone()
        if existing:
            cur.execute(
                "UPDATE users SET team = ? WHERE user_id = ?",
                (team, user_id)
            )
        else:
            cur.execute("PRAGMA table_info(users)")
            columns = {row[1] for row in cur.fetchall()}
            if "telegram_id" in columns:
                cur.execute(
                    "INSERT INTO users (user_id, telegram_id, team) VALUES (?, ?, ?)",
                    (user_id, user_id, team)
                )
            else:
                cur.execute(
                    "INSERT INTO users (user_id, team) VALUES (?, ?)",
                    (user_id, team)
                )
        conn.commit()
    finally:
        conn.close()


def get_team(user_id):
    conn = sqlite3.connect(DB)
    try:
        cur = conn.cursor()
        cur.execute("SELECT team FROM users WHERE user_id = ? LIMIT 1", (user_id,))
        result = cur.fetchone()
        return result[0] if result else None
    finally:
        conn.close()


def _utc_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def is_admin(user_id):
    return int(user_id) in ADMIN_IDS


def set_user_state(user_id, state):
    conn = sqlite3.connect(DB)
    try:
        conn.execute(
            "INSERT INTO user_states(user_id, state, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at",
            (int(user_id), state, _utc_now().isoformat())
        )
        conn.commit()
    finally:
        conn.close()


def get_user_state(user_id):
    conn = sqlite3.connect(DB)
    try:
        row = conn.execute(
            "SELECT state FROM user_states WHERE user_id = ?", (int(user_id),)
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def clear_user_state(user_id):
    conn = sqlite3.connect(DB)
    try:
        conn.execute("DELETE FROM user_states WHERE user_id = ?", (int(user_id),))
        conn.commit()
    finally:
        conn.close()


def get_vip_expiry(user_id):
    conn = sqlite3.connect(DB)
    try:
        row = conn.execute(
            "SELECT expires_at FROM vip_subscriptions WHERE user_id = ?",
            (int(user_id),)
        ).fetchone()
        if not row:
            return None
        from datetime import datetime, timezone
        expiry = datetime.fromisoformat(row[0])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return expiry if expiry > _utc_now() else None
    finally:
        conn.close()


def grant_vip(user_id, days=None):
    from datetime import timedelta
    days = max(1, int(days or VIP_DURATION_DAYS))
    current = get_vip_expiry(user_id)
    start = current if current and current > _utc_now() else _utc_now()
    expiry = start + timedelta(days=days)
    conn = sqlite3.connect(DB)
    try:
        conn.execute(
            "INSERT INTO vip_subscriptions(user_id, expires_at, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET expires_at=excluded.expires_at, updated_at=excluded.updated_at",
            (int(user_id), expiry.isoformat(), _utc_now().isoformat())
        )
        conn.commit()
    finally:
        conn.close()
    return expiry


def notify_admins(text, reply_markup=None):
    if not ADMIN_IDS:
        print("ADMIN_IDS is not configured; admin notification skipped.", flush=True)
        return
    for admin_id in ADMIN_IDS:
        try:
            bot.send_message(admin_id, text, reply_markup=reply_markup)
        except Exception as exc:
            print("Admin notification error:", exc, flush=True)


def user_label(user):
    username = f"@{user.username}" if getattr(user, "username", None) else "بدون‌نام‌کاربری"
    full_name = " ".join(filter(None, [getattr(user, "first_name", None), getattr(user, "last_name", None)]))
    return f"{full_name or 'کاربر'} ({username}) | ID: {user.id}"


def register_user(user):
    conn = sqlite3.connect(DB)
    try:
        cur = conn.cursor()
        cur.execute("SELECT rowid FROM users WHERE user_id = ? LIMIT 1", (int(user.id),))
        if not cur.fetchone():
            cur.execute("PRAGMA table_info(users)")
            columns = {row[1] for row in cur.fetchall()}
            if "telegram_id" in columns:
                cur.execute(
                    "INSERT INTO users(user_id, telegram_id, team) VALUES (?, ?, NULL)",
                    (int(user.id), int(user.id))
                )
            else:
                cur.execute("INSERT INTO users(user_id, team) VALUES (?, NULL)", (int(user.id),))
        conn.commit()
    finally:
        conn.close()


def main_menu(chat_id):
    team = get_team(chat_id)
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)

    # Compact, grouped keyboard: all callback/text labels remain unchanged.
    markup.row("⭐ انتخاب تیم من", "🔄 تغییر تیم")
    markup.row("📊 نتایج تیم من", "⚽ مسابقات امروز")
    markup.row("👤 صفحه اختصاصی تیم من", "🔄 نقل‌وانتقالات تیم من")
    markup.row("📰 اخبار تیم من", "🎥 ویدئوهای تیم من")
    markup.row("📸 گالری تصاویر تیم من", "⚔️ مقایسه دو تیم")
    markup.row("🏆 افتخارات تیم من", "🏆 لیگ‌های فوتبال")
    markup.row("📊 جدول لیگ برتر ایران", "📈 آمار بازیکنان")
    markup.row("⏳ روزشمار بازی‌های آینده", "🌏 مسابقات آینده آسیا")
    markup.row("🌏 پخش رایگان آسیا", "📺 پخش زنده")
    markup.row("🤖 دستیار هوشمند")
    markup.row("👑 اشتراک VIP", "📞 پشتیبانی")

    text = "⚽ SPORTLIVE | مرکز فوتبال\n━━━━━━━━━━━━━━"
    if team:
        text += f"\n❤️ تیم محبوب شما: {team}\n\nاز منوی زیر اخبار، نتایج، آمار و مسابقات تیم خودت رو دنبال کن."
    else:
        text += "\n\nبه دنیای فوتبال خوش اومدی!\nبرای شروع، تیم محبوبت رو انتخاب کن تا اخبار، نتایج و اطلاعات اختصاصی اون رو ببینی."

    bot.send_message(chat_id, text, reply_markup=markup)
    if WEBAPP_URL.startswith("https://"):
        try:
            webapp_markup = types.InlineKeyboardMarkup()
            webapp_markup.add(types.InlineKeyboardButton(
                "🔴 ورود به پخش زنده داخل SportLive",
                web_app=types.WebAppInfo(url=WEBAPP_URL)
            ))
            bot.send_message(chat_id, "پخش مسابقات درون مینی‌اپ SportLive:", reply_markup=webapp_markup)
        except Exception as exc:
            print("WebApp launch button setup warning:", str(exc), flush=True)


def show_teams(chat_id):
    markup = types.InlineKeyboardMarkup(row_width=2)

    buttons = [
        types.InlineKeyboardButton(
            "⚽ " + team,
            callback_data="team_" + team
        )
        for team in TEAMS
    ]

    markup.add(*buttons)

    bot.send_message(
        chat_id,
        "❤️ تیم محبوبت رو انتخاب کن:",
        reply_markup=markup
    )


@bot.message_handler(commands=["start"])
def start(message):
    register_user(message.from_user)
    main_menu(message.chat.id)


@bot.message_handler(func=lambda m: m.text == "🌏 پخش رایگان آسیا")
def free_asian_streams(message):
    from datetime import timezone, timedelta

    if not SPORTAPI_KEY:
        bot.send_message(message.chat.id, "کلید SportAPI تنظیم نشده است.")
        return

    sent = bot.send_message(
        message.chat.id,
        "🌏 در حال دریافت مسابقات فوتبال آسیا..."
    )

    headers = {"X-Api-Key": SPORTAPI_KEY}
    asian_ids = {68084, 68085}
    league_names = {
        68084: "لیگ نخبگان آسیا",
        68085: "لیگ قهرمانان آسیا ۲"
    }

    live_games = []
    upcoming_games = []
    seen = set()
    now = datetime.now(timezone.utc)

    def is_asian_game(game):
        league = game.get("league") or {}
        candidates = [
            game.get("league_id"),
            game.get("competition_id"),
            league.get("id") if isinstance(league, dict) else None
        ]
        for value in candidates:
            try:
                if int(value) in asian_ids:
                    return True
            except (TypeError, ValueError):
                pass

        name = str(
            game.get("league_name")
            or (league.get("name", "") if isinstance(league, dict) else "")
        ).lower()

        return "afc" in name or "asian" in name

    def parse_time(value):
        if not value:
            return None
        try:
            return datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )
        except (ValueError, TypeError):
            return None

    try:
        # دریافت مسابقات زنده از برنامه روزانه API
        for offset in (-1, 0, 1):
            day = (now.date() + timedelta(days=offset)).isoformat()
            url = f"https://sportapi.ai/api/fixtures/date/{day}"

            response = requests.get(
                url, headers=headers, timeout=20
            )
            response.raise_for_status()
            result = response.json()

            if not result.get("success"):
                continue

            for game in result.get("data", []):
                if not is_asian_game(game):
                    continue

                status = str(game.get("status", "")).strip().upper()
                minute = game.get("minute")

                finished = {
                    "FT", "AET", "PEN", "FINISHED",
                    "FULL TIME", "CANCELLED", "POSTPONED"
                }
                live_statuses = {
                    "1H", "2H", "HT", "ET", "LIVE",
                    "IN PLAY", "INPLAY", "BREAK"
                }

                if status in finished:
                    continue

                if status in live_statuses or (
                    minute is not None and status != "SCHEDULED"
                ):
                    game_id = game.get("id") or (
                        str(game.get("home_team")) +
                        str(game.get("away_team"))
                    )
                    if game_id not in seen:
                        seen.add(game_id)
                        live_games.append(game)

        # دریافت مسابقات آینده از دو لیگ آسیایی
        for league_id in asian_ids:
            response = requests.get(
                f"https://sportapi.ai/api/leagues/{league_id}",
                headers=headers,
                timeout=20
            )
            response.raise_for_status()
            result = response.json()

            if not result.get("success"):
                continue

            for game in result.get("upcoming_fixtures", []):
                kickoff = (
                    game.get("kickoff_utc")
                    or game.get("datetime")
                )
                match_time = parse_time(kickoff)

                if match_time is None:
                    continue

                if match_time.tzinfo is None:
                    match_time = match_time.replace(tzinfo=timezone.utc)

                if match_time <= now:
                    continue

                game_id = game.get("id") or (
                    str(game.get("home_team")) +
                    str(game.get("away_team")) +
                    str(kickoff)
                )

                if game_id in seen:
                    continue

                seen.add(game_id)
                game["_asian_league_name"] = league_names[league_id]
                upcoming_games.append((match_time, game))

        lines = ["🌏 SPORTLIVE | فوتبال آسیا", ""]

        if live_games:
            lines.append("🔴 مسابقات زنده آسیا")
            lines.append("")

            for game in live_games[:15]:
                home = persian_team_name(
                    game.get("home_team", "نامشخص")
                )
                away = persian_team_name(
                    game.get("away_team", "نامشخص")
                )
                hs = game.get("home_score")
                aws = game.get("away_score")
                score = (
                    f"{hs} - {aws}"
                    if hs is not None and aws is not None
                    else "- "
                )
                league = game.get("league_name", "مسابقات آسیایی")
                minute = game.get("minute")
                status = game.get("status", "در جریان")

                lines.append(
                    f"🏆 {league}\n"
                    f"⚽ {home}  {score}  {away}\n"
                    f"🔴 {status}"
                    f"{' | دقیقه ' + str(minute) if minute is not None else ''}\n"
                    "📡 لینک پخش رایگان تأییدشده موجود نیست.\n"
                )
        else:
            lines.append("🔴 در حال حاضر مسابقه زنده آسیایی پیدا نشد.")
            lines.append("")

        upcoming_games.sort(key=lambda item: item[0])

        if upcoming_games:
            lines.append("📅 مسابقات آینده آسیا")
            lines.append("")

            for match_time, game in upcoming_games[:15]:
                home = persian_team_name(
                    game.get("home_team", "نامشخص")
                )
                away = persian_team_name(
                    game.get("away_team", "نامشخص")
                )
                league = game.get(
                    "_asian_league_name",
                    "مسابقات آسیایی"
                )
                kickoff = game.get("datetime", "")
                time_text = (
                    kickoff[-8:-3]
                    if len(kickoff) >= 16
                    else match_time.strftime("%H:%M")
                )

                lines.append(
                    f"🏆 {league}\n"
                    f"⚽ {home} - {away}\n"
                    f"📅 {match_time.strftime('%Y-%m-%d')}"
                    f" | 🕒 {time_text}\n"
                    "📡 لینک پخش رایگان تأییدشده موجود نیست.\n"
                )
        else:
            lines.append(
                "📅 مسابقه آینده‌ای در برنامه فعلی API پیدا نشد."
            )

        lines.append(
            "\n⚠️ فقط لینک‌های رسمی و تأییدشده پخش نمایش داده می‌شوند."
        )

        output = "\n".join(lines)

        if len(output) > 4000:
            output = output[:3900] + "\n\nادامه مسابقات در نوبت بعدی..."

        markup = types.InlineKeyboardMarkup(row_width=1)
        if live_games or upcoming_games:
            markup.add(types.InlineKeyboardButton(
                "▶️ پخش زنده رسمی مسابقات AFC در یوتیوب",
                url="https://www.youtube.com/@TheAFCHub/streams"
            ))
            markup.add(types.InlineKeyboardButton(
                "🌐 بررسی شبکه رسمی پخش در کشور من",
                url="https://www.the-afc.com/en/club/afc_champions_league/where_to_watch.html"
            ))

        bot.edit_message_text(
            output,
            chat_id=sent.chat.id,
            message_id=sent.message_id,
            disable_web_page_preview=True,
            reply_markup=markup if markup.keyboard else None
        )

    except Exception as e:
        print("Free Asian matches error:", str(e), flush=True)
        bot.edit_message_text(
            "❌ دریافت مسابقات آسیا با خطا روبه‌رو شد.\n"
            "چند لحظه بعد دوباره امتحان کن.",
            chat_id=sent.chat.id,
            message_id=sent.message_id
        )
@bot.message_handler(func=lambda m: m.text in ["⭐ انتخاب تیم من", "🔄 تغییر تیم"])
def choose_team(message):
    show_teams(message.chat.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("team_"))
def team_selected(call):
    team = call.data.replace("team_", "", 1)

    if team not in TEAMS:
        bot.answer_callback_query(call.id, "تیم نامعتبر است!")
        return

    save_team(call.from_user.id, team)

    bot.answer_callback_query(call.id, "تیم ذخیره شد ❤️")

    bot.send_message(
        call.message.chat.id,
        f"✅ تیم محبوبت با موفقیت ذخیره شد: {team}"
    )

    main_menu(call.message.chat.id)





COMPARE_STATE = {}

@bot.callback_query_handler(func=lambda call: call.data.startswith("cmp_"))
def compare_team_selected(call):
    user_id = call.from_user.id
    state = COMPARE_STATE.get(user_id)

    if not state:
        bot.answer_callback_query(call.id, "ابتدا مقایسه دو تیم را شروع کن.")
        return

    try:
        index = int(call.data.replace("cmp_", "", 1))
        team = TEAMS[index]
    except (ValueError, IndexError):
        bot.answer_callback_query(call.id, "تیم نامعتبر است!")
        return

    if state["step"] == 1:
        state["team1"] = team
        state["step"] = 2

        markup = types.InlineKeyboardMarkup(row_width=2)
        buttons = [
            types.InlineKeyboardButton("⚽ " + t, callback_data=f"cmp_{i}")
            for i, t in enumerate(TEAMS) if t != team
        ]
        markup.add(*buttons)

        bot.answer_callback_query(call.id, "تیم اول انتخاب شد.")
        bot.send_message(
            call.message.chat.id,
            f"✅ تیم اول: {team}\n\nحالا تیم دوم را انتخاب کن:",
            reply_markup=markup
        )
        return

    team1 = state["team1"]
    team2 = team

    if team1 == team2:
        bot.answer_callback_query(call.id, "دو تیم باید متفاوت باشند.")
        return

    COMPARE_STATE.pop(user_id, None)
    bot.answer_callback_query(call.id, "در حال مقایسه دو تیم...")

    try:
        url = "https://web-api.varzesh3.ir/v2.0/football/leagues/6/seasons/903038/standing"
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        data = response.json()
        teams_data = data.get("teams", [])

        first = next((t for t in teams_data if t.get("name") == team1), None)
        second = next((t for t in teams_data if t.get("name") == team2), None)

        if not first or not second:
            bot.send_message(call.message.chat.id, "اطلاعات یکی از تیم‌ها در جدول پیدا نشد.")
            return

        fields = [
            ("رتبه", "rank"),
            ("بازی", "played"),
            ("برد", "wins"),
            ("مساوی", "draws"),
            ("باخت", "losses"),
            ("گل زده", "goalFor"),
            ("گل خورده", "goalAgainst"),
            ("تفاضل گل", "goalDifference"),
            ("امتیاز", "points"),
        ]

        lines = [
            "⚔️ مقایسه دو تیم",
            f"🏟 {team1}  |  {team2}",
            ""
        ]

        for label, key in fields:
            lines.append(
                f"{label}: {first.get(key, '-')}  |  {second.get(key, '-')}"
            )

        lines.extend([
            "",
            "🏆 افتخارات",
            f"⚽ {team1}:",
            get_team_honours(team1) or "اطلاعات ثبت نشده",
            "",
            f"⚽ {team2}:",
            get_team_honours(team2) or "اطلاعات ثبت نشده"
        ])

        bot.send_message(
            call.message.chat.id,
            "\n".join(lines),
            disable_web_page_preview=True
        )

    except Exception as e:
        print("Compare error:", e)
        bot.send_message(call.message.chat.id, "❌ دریافت اطلاعات مقایسه با خطا مواجه شد.")


@bot.message_handler(func=lambda m: m.text == "⚔️ مقایسه دو تیم")
def start_team_comparison(message):
    user_id = message.from_user.id
    COMPARE_STATE[user_id] = {"step": 1}

    markup = types.InlineKeyboardMarkup(row_width=2)
    buttons = [
        types.InlineKeyboardButton("⚽ " + team, callback_data=f"cmp_{i}")
        for i, team in enumerate(TEAMS)
    ]
    markup.add(*buttons)

    bot.send_message(
        message.chat.id,
        "⚔️ مقایسه دو تیم\n\nتیم اول را انتخاب کن:",
        reply_markup=markup
    )


def get_team_honours(team):
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("SELECT honours FROM team_honours WHERE team = ?", (team,))
    result = cur.fetchone()
    conn.close()
    return result[0] if result else ""


@bot.message_handler(func=lambda m: m.text == "🏆 افتخارات تیم من")
def show_team_honours(message):
    team = get_team(message.from_user.id)

    if not team:
        bot.send_message(message.chat.id, "اول تیم محبوبت رو انتخاب کن.")
        show_teams(message.chat.id)
        return

    honours = get_team_honours(team)

    if honours:
        text = f"🏆 افتخارات {team}\n\n{honours}"
    else:
        text = f"🏆 افتخارات {team}\n\nاطلاعات افتخارات این تیم هنوز ثبت نشده است."

    bot.send_message(message.chat.id, text)



@bot.message_handler(func=lambda m: m.text == "📊 نتایج تیم من")
def my_results(message):
    team = get_team(message.from_user.id)

    if not team:
        bot.send_message(message.chat.id, "اول تیم محبوبت رو انتخاب کن.")
        show_teams(message.chat.id)
        return

    team_id = dict(LEAGUE_TEAMS).get(team)
    if not team_id:
        bot.send_message(message.chat.id, "شناسه این تیم در لیگ پیدا نشد.")
        return

    base_url = "https://web-api.varzesh3.ir/v2.0/football"

    try:
        results_response = requests.get(
            f"{base_url}/teams/{team_id}/results", timeout=25
        )
        fixtures_response = requests.get(
            f"{base_url}/teams/{team_id}/fixtures", timeout=25
        )

        results_response.raise_for_status()
        fixtures_response.raise_for_status()

        results_data = results_response.json()
        fixtures_data = fixtures_response.json()

        completed = [
            game for game in results_data.get("items", [])
            if "لیگ قهرمانان آسیا دو" not in (
                (game.get("league") or {}).get("name") or ""
            )
        ]
        upcoming = [
            game for game in fixtures_data.get("items", [])
            if "لیگ قهرمانان آسیا دو" not in (
                (game.get("league") or {}).get("name") or ""
            )
        ]

        completed.sort(key=lambda game: game.get("date") or "", reverse=True)
        upcoming.sort(key=lambda game: game.get("date") or "")

        lines = [f"📊 نتایج اختصاصی {team}", ""]

        lines.append("🏁 پنج مسابقه اخیر:")
        if completed:
            for game in completed[:5]:
                host = game.get("host") or {}
                guest = game.get("guest") or {}
                goals = game.get("goals") or {}
                league = game.get("league") or {}

                lines.append(
                    f"\n⚽ {host.get('name', 'نامشخص')} "
                    f"{goals.get('host', '-')} - {goals.get('guest', '-')} "
                    f"{guest.get('name', 'نامشخص')}"
                )
                lines.append(
                    f"📅 {game.get('date', '--')} | "
                    f"🕒 {game.get('time', '--')} | "
                    f"🏆 {league.get('title') or league.get('name') or 'لیگ نامشخص'}"
                )
        else:
            lines.append("هنوز نتیجه‌ای برای این تیم ثبت نشده است.")

        lines.append("\n🔜 مسابقات آینده:")
        if upcoming:
            for game in upcoming[:5]:
                host = game.get("host") or {}
                guest = game.get("guest") or {}
                league = game.get("league") or {}

                lines.append(
                    f"\n⚽ {host.get('name', 'نامشخص')} - "
                    f"{guest.get('name', 'نامشخص')}"
                )
                lines.append(
                    f"📅 {game.get('date', '--')} | "
                    f"🕒 {game.get('time', '--')} | "
                    f"🏆 {league.get('title') or league.get('name') or 'لیگ نامشخص'}"
                )
        else:
            lines.append("مسابقه آینده‌ای ثبت نشده است.")

        markup = types.InlineKeyboardMarkup(row_width=2)
        match_buttons = []

        for game in completed[:5]:
            match_id = game.get("id")
            if not match_id:
                continue

            host = game.get("host") or {}
            guest = game.get("guest") or {}
            label = f"✅ {host.get('name', 'میزبان')[:9]} - {guest.get('name', 'میهمان')[:9]}"

            match_buttons.append(
                types.InlineKeyboardButton(
                    label[:60],
                    callback_data=f"matchdetail_{match_id}"
                )
            )

        for game in upcoming[:5]:
            match_id = game.get("id")
            if not match_id:
                continue

            host = game.get("host") or {}
            guest = game.get("guest") or {}
            label = f"⏳ {host.get('name', 'میزبان')[:9]} - {guest.get('name', 'میهمان')[:9]}"

            match_buttons.append(
                types.InlineKeyboardButton(
                    label[:60],
                    callback_data=f"matchdetail_{match_id}"
                )
            )

        if match_buttons:
            markup.add(*match_buttons, row_width=2)

        bot.send_message(
            message.chat.id,
            "\n".join(lines),
            reply_markup=markup,
            disable_web_page_preview=True
        )

    except requests.RequestException as e:
        print("Varzesh3 results API error:", str(e), flush=True)
        bot.send_message(
            message.chat.id,
            "❌ دریافت نتایج از ورزش سه با خطا مواجه شد. کمی بعد دوباره امتحان کن."
        )
    except Exception as e:
        print("Results error:", str(e), flush=True)
        bot.send_message(message.chat.id, "❌ خطا در نمایش نتایج تیم.")


@bot.callback_query_handler(func=lambda call: call.data.startswith("matchdetail_"))
def match_detail(call):
    try:
        match_id = int(call.data.split("_", 1)[1])

        url = (
            "https://web-api.varzesh3.ir/v2.0/football/"
            f"matches/{match_id}"
        )
        response = requests.get(url, timeout=25)
        response.raise_for_status()
        game = response.json()

        host = game.get("host") or {}
        guest = game.get("guest") or {}
        goals = game.get("goals") or {}
        league = game.get("league") or {}

        home_name = host.get("name", "نامشخص")
        away_name = guest.get("name", "نامشخص")

        if goals.get("host") is not None and goals.get("guest") is not None:
            score = f"{goals.get('host')} - {goals.get('guest')}"
        else:
            score = "هنوز شروع نشده"

        def readable(value):
            if isinstance(value, dict):
                return value.get("name") or value.get("title") or "نامشخص"
            return value or "نامشخص"

        lines = [
            "📋 جزئیات مسابقه",
            "",
            f"🏆 {readable(league.get('title'))}",
            f"⚽ {home_name}  {score}  {away_name}",
            f"📅 تاریخ: {game.get('date', '--')}",
            f"🕒 زمان: {game.get('time', '--')}",
            f"🔴 وضعیت: {game.get('statusTitle') or 'نامشخص'}",
            f"🏟️ ورزشگاه: {readable(game.get('stadium'))}",
            f"👨‍⚖️ داور: {readable(game.get('referee'))}",
        ]

        events = game.get("events") or []
        if events:
            lines.append("\n📝 رویدادهای مسابقه:")
            for event in events[:10]:
                if isinstance(event, str):
                    description = event
                elif isinstance(event, dict):
                    description = (
                        event.get("description")
                        or event.get("title")
                        or event.get("name")
                    )
                    if not description:
                        description = " | ".join(
                            str(event.get(key))
                            for key in ("minute", "player", "type")
                            if event.get(key) is not None
                        )
                else:
                    description = str(event)

                if description:
                    lines.append(f"• {description}")

        video = game.get("video") or {}
        if isinstance(video, dict) and video.get("link"):
            lines.append(f"\n🎥 خلاصه بازی: {video['link']}")

        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            "\n".join(lines)[:4000],
            disable_web_page_preview=True
        )

    except requests.RequestException as e:
        print("Varzesh3 match detail API error:", str(e), flush=True)
        bot.answer_callback_query(
            call.id, "خطا در دریافت جزئیات مسابقه."
        )
    except Exception as e:
        print("Match detail error:", str(e), flush=True)
        bot.answer_callback_query(
            call.id, "خطا در نمایش جزئیات مسابقه."
        )


@bot.message_handler(func=lambda m: m.text == "⚽ مسابقات امروز")

def today_matches(message):
    date = datetime.now().strftime("%Y-%m-%d")
    jalali_date = jdatetime.date.fromgregorian(
        date=datetime.now().date()
    ).strftime("%Y/%m/%d")

    matches = []
    headers = {"X-Api-Key": SPORTAPI_KEY} if SPORTAPI_KEY else {}
    asian_ids = (68084, 68085)

    # دریافت مسابقات دو لیگ آسیایی از SportAPI
    if SPORTAPI_KEY:
        for league_id in asian_ids:
            try:
                detail = requests.get(
                    f"https://sportapi.ai/api/leagues/{league_id}",
                    headers=headers,
                    timeout=20
                )
                detail.raise_for_status()
                league_data = detail.json()

                if league_data.get("success"):
                    league_name = league_data.get("name", "")

                    for game in league_data.get("upcoming_fixtures", []):
                        if game.get("date") == date:
                            game["league_name"] = league_name
                            game["status"] = "Scheduled"
                            matches.append(game)

            except Exception as e:
                print("Asian league error:", str(e), flush=True)

    # دریافت مسابقات امروز لیگ برتر ایران از ورزش سه
    try:
        url = (
            "https://web-api.varzesh3.ir/v2.0/football/"
            "leagues/6/seasons/903038/fixtures"
        )
        response = requests.get(url, timeout=25)
        response.raise_for_status()
        iran_data = response.json()

        for item in iran_data.get("items", []):
            for day in item.get("dates", []):
                if day.get("date") != jalali_date:
                    continue

                for game in day.get("matches", []):
                    host = game.get("host") or {}
                    guest = game.get("guest") or {}

                    kickoff = f"{date}T{game.get('time', '00:00')}"

                    matches.append({
                        "id": f"varzesh3_{game.get('id')}",
                        "home_team": host.get("name", "نامشخص"),
                        "away_team": guest.get("name", "نامشخص"),
                        "league_name": "لیگ برتر ایران",
                        "status": "Scheduled",
                        "datetime": kickoff,
                        "home_score": None,
                        "away_score": None,
                        "_source": "varzesh3"
                    })

    except Exception as e:
        print("Iran league error:", str(e), flush=True)

    # حذف مسابقات تکراری
    unique_matches = {}
    for game in matches:
        unique_matches[game.get("id")] = game

    matches = list(unique_matches.values())

    if not matches:
        bot.send_message(
            message.chat.id,
            "امروز در لیگ برتر ایران و دو لیگ آسیایی مسابقه‌ای پیدا نشد."
        )
        return

    lines = [f"⚽ مسابقات فوتبال امروز | {jalali_date}", ""]
    markup = types.InlineKeyboardMarkup(row_width=1)

    for game in matches[:20]:
        home = game.get("home_team", "نامشخص")
        away = game.get("away_team", "نامشخص")
        league = game.get("league_name", "")
        status = game.get("status", "")
        minute = game.get("minute")
        hs = game.get("home_score")
        aws = game.get("away_score")
        kickoff = game.get("datetime", "")
        time = kickoff[-5:] if len(kickoff) >= 16 else "--:--"

        if status in ("FT", "AET", "PEN"):
            state = "🏁 پایان بازی"
        elif status == "Scheduled":
            state = f"🕒 ساعت {time}"
        elif minute is not None:
            state = f"🔴 دقیقه {minute}"
        else:
            state = f"⚽ {status or 'در جریان'}"

        score = (
            f"{hs} - {aws}"
            if hs is not None and aws is not None
            else "در انتظار شروع"
        )

        lines.append(
            f"🏆 {league}\n"
            f"🔹 {home}  {score}  {away}\n"
            f"{state}\n"
        )

        fixture_id = game.get("id")

        # دکمه جزئیات فقط برای مسابقات SportAPI
        if fixture_id and game.get("_source") != "varzesh3":
            markup.add(
                types.InlineKeyboardButton(
                    f"📋 {home[:18]} - {away[:18]}",
                    callback_data=f"matchdetail_{fixture_id}"
                )
            )

    bot.send_message(
        message.chat.id,
        "\n".join(lines),
        reply_markup=markup,
        disable_web_page_preview=True
    )



ASIAN_TEAM_NAMES = {
    "Kashiwa Reysol": "کاشیوا ریسول",
    "Công An Hà Nội": "کونگ آن هانوی",
    "Pohang Steelers": "پوهانگ استیلرز",
    "Shanghai Port": "شانگهای پورت",
    "Vissel Kobe": "ویسل کوبه",
    "Newcastle Jets": "نیوکاسل جتس",
    "Beijing Guoan": "بیجینگ گوان",
    "Ratchaburi FC": "راتچابوری",
    "Buriram United": "بوریرام یونایتد",
    "Kyoto Sanga": "کیوتو سانگا",
    "Johor Darul Ta'zim": "جوهور دارالتعظیم",
    "Daejeon Hana Citizen FC": "دائجون هانا سیتی‌زن",
    "Jeonbuk Hyundai Motors": "جئونبوک هیوندای موتورز",
    "Gamba Osaka": "گامبا اوساکا",
    "FC Seoul": "اف‌سی سئول",
    "Melbourne Victory": "ملبورن ویکتوری",
    "The Cong-Viettel FC": "تِه‌کونگ ویتل",
    "Persib Bandung": "پرسِب باندونگ",
    "Port FC": "پورت اف‌سی",
    "Kashima Antlers": "کاشیما آنتلرز",
    "Adelaide United": "آدلاید یونایتد",
    "BG Pathum United": "بی‌جی پاتوم یونایتد",
    "Lion City Sailors": "لایون سیتی سیلرز",
    "Tai Po FC": "تای پو",
    "Machida Zelvia": "ماچیدا زلویا",
    "Tampines Rovers FC": "تمپینس روورز",
    "Shanghai Shenhua": "شانگهای شن‌هوا",
    "Preah Khan Reach Svay Rieng FC": "پریاه خان ریچ سوی رینگ",
    "Kitchee SC": "کیتچی",
    "Kuching City": "کوچینگ سیتی",
    "Phnom Penh Crown FC": "پنوم‌پن کراون",
    "Gangwon FC": "گانگوون",
    "Pakhtakor": "پاختاکور",
    "Tractor": "تراکتور",
    "Al Qadsiah": "القادسیه",
    "Al-Shamal": "الشمال",
    "Al Wasl": "الوصل",
    "Al Ittihad": "الاتحاد",
    "Al Hilal": "الهلال",
    "Al Ain": "العین",
    "Al Sadd": "السد",
    "Al-Quwa Al-Jawiya": "القوه الجویه",
    "Esteghlal FC": "استقلال",
    "Neftchi Fergana": "نفتچی فرغانه",
    "Al Gharafa": "الغرافه",
    "Al Nassr": "النصر",
    "Al-Shorta SC": "الشرطه",
    "East Bengal": "ایست بنگال",
    "Al-Hussein SC": "الحسین",
    "Al-Seeb Club": "السِیب",
}

def persian_team_name(name):
    return ASIAN_TEAM_NAMES.get(name, name)

@bot.message_handler(func=lambda m: m.text == "🌏 مسابقات آینده آسیا")
def asian_upcoming_matches(message):
    if not SPORTAPI_KEY:
        bot.send_message(message.chat.id, "کلید SportAPI تنظیم نشده است.")
        return

    bot.send_message(message.chat.id, "🌏 در حال دریافت مسابقات آینده آسیا...")

    headers = {"X-Api-Key": SPORTAPI_KEY}
    asian_ids = (68084, 68085)
    matches = []

    try:
        for league_id in asian_ids:
            response = requests.get(
                f"https://sportapi.ai/api/leagues/{league_id}",
                headers=headers,
                timeout=20
            )
            response.raise_for_status()
            data = response.json()

            if not data.get("success"):
                continue

            league_name = "لیگ نخبگان آسیا" if league_id == 68084 else "لیگ قهرمانان آسیا ۲"

            for game in data.get("upcoming_fixtures", []):
                match_date = game.get("date", "")
                if not match_date:
                    continue

                matches.append((
                    match_date,
                    game.get("datetime", ""),
                    league_name,
                    game.get("home_team", "نامشخص"),
                    game.get("away_team", "نامشخص")
                ))

        matches.sort(key=lambda x: (x[0], x[1]))

        if not matches:
            bot.send_message(message.chat.id, "مسابقه آینده‌ای در اطلاعات لیگ‌های آسیایی پیدا نشد.")
            return

        lines = ["🌏 مسابقات آینده فوتبال آسیا", ""]

        for match_date, kickoff, league, home, away in matches[:25]:
            match_time = kickoff[-5:] if len(kickoff) >= 16 else "--:--"
            lines.append(
                f"🏆 {league}\n"
                f"⚽ {persian_team_name(home)} - {persian_team_name(away)}\n"
                f"📅 {match_date}  |  🕒 {match_time}\n"
            )

        bot.send_message(
            message.chat.id,
            "\n".join(lines),
            disable_web_page_preview=True
        )

    except Exception as e:
        print("Asian upcoming error:", str(e), flush=True)
        bot.send_message(message.chat.id, "خطا در دریافت مسابقات آینده آسیا.")

@bot.message_handler(func=lambda m: m.text == "⏳ روزشمار بازی‌های آینده")
def upcoming_team_matches(message):
    from datetime import timezone, timedelta

    team = get_team(message.from_user.id)

    if not team:
        bot.send_message(message.chat.id, "اول تیم محبوبت رو انتخاب کن.")
        show_teams(message.chat.id)
        return

    if not SPORTAPI_KEY:
        bot.send_message(message.chat.id, "کلید SportAPI تنظیم نشده است.")
        return

    aliases = {
        "سپاهان": ["sepahan", "sepahan fc"],
        "پرسپولیس": ["persepolis", "persepolis fc"],
        "فولاد": ["foolad", "foolad fc"],
        "استقلال": ["esteghlal", "esteghlal fc"],
        "تراکتور": ["tractor", "tractor fc", "teraktor"],
        "آلومینیوم اراک": ["aluminium arak", "aluminium"],
        "چادرملو اردکان": ["chadormalou", "chadormalu"],
        "فجر سپاسی": ["fajr sepasi", "fajr sepasi shiraz"],
        "گل گهر": ["gol gohar", "gol gohar sirjan"],
        "خیبر خرم آباد": ["kheybar", "kheybar khorramabad"],
        "ذوب آهن": ["zob ahan", "zobahan"],
        "پیکان": ["peykan", "paykan"],
        "استقلال خوزستان": ["esteghlal khuzestan"],
        "نساجی مازندران": ["nassaji", "nassaji mazandaran"],
        "صنعت نفت آبادان": ["sanat naft", "sanat naft abadan"],
        "ملوان": ["malavan", "malavan bandar anzali"],
        "شمس آذر قزوین": ["shams azar", "shams az ar"],
        "مس شهر بابک": ["mes shahr babak", "mes shahrbabak"]
    }

    names = aliases.get(team, [])
    now = datetime.now(timezone.utc)
    found = []

    bot.send_message(message.chat.id, f"⏳ در حال بررسی بازی‌های آینده {team}...")

    try:
        for i in range(30):
            day = (now.date() + timedelta(days=i)).isoformat()
            url = f"https://sportapi.ai/api/fixtures/date/{day}"
            r = requests.get(
                url,
                headers={"X-Api-Key": SPORTAPI_KEY},
                timeout=20
            )
            r.raise_for_status()
            result = r.json()

            if not result.get("success"):
                continue

            for game in result.get("data", []):
                home = str(game.get("home_team", ""))
                away = str(game.get("away_team", ""))
                home_lower = home.lower()
                away_lower = away.lower()

                if not any(
                    name in home_lower or name in away_lower
                    for name in names
                ):
                    continue

                kickoff = game.get("kickoff_utc")
                if not kickoff:
                    continue

                try:
                    match_time = datetime.fromisoformat(
                        kickoff.replace("Z", "+00:00")
                    )
                except ValueError:
                    continue

                if match_time <= now:
                    continue

                found.append((match_time, game))

        found.sort(key=lambda item: item[0])

        if not found:
            bot.send_message(
                message.chat.id,
                f"📅 برای {team} در ۳۰ روز آینده مسابقه‌ای در اطلاعات فعلی API پیدا نشد.\n"
                "ممکنه برنامه مسابقات این تیم هنوز منتشر نشده باشه."
            )
            return

        lines = [f"⏳ روزشمار بازی‌های آینده {team}", ""]

        for match_time, game in found[:5]:
            remaining = match_time - now
            days = remaining.days
            hours, rem = divmod(remaining.seconds, 3600)
            minutes = rem // 60

            home = game.get("home_team", "نامشخص")
            away = game.get("away_team", "نامشخص")
            league = game.get("league_name", "")
            local_time = game.get("datetime", "")

            lines.append(
                f"🏆 {league}\n"
                f"⚽ {home} - {away}\n"
                f"📅 {match_time.strftime('%Y-%m-%d')}\n"
                f"🕒 ساعت ثبت‌شده: {local_time[-8:-3] if len(local_time) >= 16 else '--:--'}\n"
                f"⏰ مانده: {days} روز، {hours} ساعت و {minutes} دقیقه\n"
            )

        bot.send_message(
            message.chat.id,
            "\n".join(lines),
            disable_web_page_preview=True
        )

    except requests.RequestException as e:
        print("Countdown API error:", str(e), flush=True)
        bot.send_message(message.chat.id, "خطا در اتصال به سرور مسابقات.")
    except Exception as e:
        print("Countdown error:", str(e), flush=True)
        bot.send_message(message.chat.id, "خطا در محاسبه روزشمار مسابقات.")


@bot.message_handler(func=lambda m: m.text == "🏆 لیگ‌های فوتبال")
def leagues(message):
    bot.send_message(
        message.chat.id,
        "🏆 لیگ‌های فوتبال ایران\n\n"
        "• لیگ برتر ایران\n"
        "• جام حذفی ایران\n"
        "• لیگ آزادگان"
    )



def send_live_miniapp(chat_id):
    if not WEBAPP_URL.startswith("https://"):
        bot.send_message(
            chat_id,
            "مینی‌اپ پخش زنده هنوز روی آدرس HTTPS تنظیم نشده است.\n"
            "مدیر باید مقدار WEBAPP_URL را در فایل .env تنظیم کند."
        )
        return
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        "🔴 باز کردن پخش زنده داخل SportLive",
        web_app=types.WebAppInfo(url=WEBAPP_URL)
    ))
    bot.send_message(
        chat_id,
        "🔴 SPORTLIVE LIVE CENTER\n\nمسابقه موردنظرت رو انتخاب کن، وضعیت بازی و نتیجه رو ببین و در صورت وجود منبع مجاز، پخش رو همین‌جا اجرا کن.\n\nبدون نیاز به عضویت در کانال یا گروه.",
        reply_markup=markup
    )


@bot.message_handler(func=lambda m: m.text == "📺 پخش زنده")
def live(message):
    send_live_miniapp(message.chat.id)


@bot.message_handler(func=lambda m: m.text == "👑 اشتراک VIP")
def vip(message):
    expiry = get_vip_expiry(message.from_user.id)
    if expiry:
        status = f"✅ اشتراک شما فعال است تا: {expiry.astimezone().strftime('%Y-%m-%d %H:%M')}"
    else:
        status = "ℹ️ در حال حاضر اشتراک VIP فعالی نداری."

    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(
        "💳 ثبت درخواست اشتراک / ارسال رسید",
        callback_data="vip_request"
    ))
    lines = ["👑 اشتراک ویژه SPORTLIVE", "", status]
    if VIP_PRICE:
        lines.append(f"💰 هزینه اشتراک: {VIP_PRICE}")
    lines.append(f"⏳ مدت اشتراک: {VIP_DURATION_DAYS} روز")
    if not VIP_PAYMENT_INFO:
        lines.extend([
            "",
            "⚠️ اطلاعات پرداخت هنوز توسط مدیر تنظیم نشده است.",
            "برای فعال‌سازی پرداخت، مدیر باید VIP_PAYMENT_INFO را در فایل .env وارد کند."
        ])
    else:
        lines.extend(["", "برای درخواست اشتراک، دکمه زیر را بزن و رسید پرداخت را ارسال کن."])
    bot.send_message(message.chat.id, "\n".join(lines), reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data == "vip_request")
def vip_request_start(call):
    bot.answer_callback_query(call.id)
    if get_vip_expiry(call.from_user.id):
        bot.send_message(call.message.chat.id, "اشتراک VIP شما هنوز فعال است.")
        return
    if not VIP_PAYMENT_INFO or not ADMIN_IDS:
        bot.send_message(
            call.message.chat.id,
            "⚠️ سیستم VIP هنوز کامل پیکربندی نشده است. مدیر باید شناسه مدیر و اطلاعات پرداخت را در فایل .env تنظیم کند."
        )
        return
    set_user_state(call.from_user.id, "vip_receipt")
    bot.send_message(
        call.message.chat.id,
        "💳 اطلاعات پرداخت:\n" + VIP_PAYMENT_INFO +
        (f"\n\nمبلغ: {VIP_PRICE}" if VIP_PRICE else "") +
        f"\n\nپس از پرداخت، تصویر رسید یا فایل آن را همین‌جا ارسال کن. اگر رسید متنی داری، متنش را بفرست."
    )


def save_vip_request(message, file_id=None, note=None):
    user_id = message.from_user.id
    conn = sqlite3.connect(DB)
    try:
        cur = conn.execute(
            "INSERT INTO vip_requests(user_id, file_id, note, status, created_at) VALUES (?, ?, ?, 'pending', ?)",
            (user_id, file_id, note, _utc_now().isoformat())
        )
        request_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    clear_user_state(user_id)

    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("✅ تأیید و فعال‌سازی", callback_data=f"vipok_{request_id}"),
        types.InlineKeyboardButton("❌ رد درخواست", callback_data=f"vipno_{request_id}")
    )
    admin_text = (
        "💳 درخواست جدید VIP\n"
        f"درخواست: #{request_id}\n"
        f"کاربر: {user_label(message.from_user)}\n"
        f"یادداشت: {note or 'بدون توضیح'}"
    )
    notify_admins(admin_text, reply_markup=markup)
    if file_id and ADMIN_IDS:
        for admin_id in ADMIN_IDS:
            try:
                if message.content_type == "photo":
                    bot.send_photo(admin_id, file_id, caption=f"رسید درخواست VIP #{request_id}")
                else:
                    bot.send_document(admin_id, file_id, caption=f"رسید درخواست VIP #{request_id}")
            except Exception as exc:
                print("Receipt forwarding error:", exc, flush=True)
    bot.send_message(
        message.chat.id,
        "✅ درخواست VIP ثبت شد و برای مدیر ارسال شد. پس از بررسی رسید، نتیجه به تو اطلاع داده می‌شود."
    )


@bot.message_handler(content_types=["photo", "document"], func=lambda m: get_user_state(m.from_user.id) == "vip_receipt")
def receive_vip_receipt(message):
    file_id = message.photo[-1].file_id if message.content_type == "photo" else message.document.file_id
    save_vip_request(message, file_id=file_id, note=message.caption or "رسید تصویری/فایلی")




@bot.callback_query_handler(func=lambda call: call.data.startswith("vipok_") or call.data.startswith("vipno_"))
def review_vip_request(call):
    if not is_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "این دسترسی مخصوص مدیر است.", show_alert=True)
        return
    try:
        action, request_id = call.data.split("_", 1)
        request_id = int(request_id)
    except (ValueError, TypeError):
        bot.answer_callback_query(call.id, "درخواست نامعتبر است.", show_alert=True)
        return

    conn = sqlite3.connect(DB)
    try:
        row = conn.execute(
            "SELECT user_id, status FROM vip_requests WHERE id = ?", (request_id,)
        ).fetchone()
        if not row:
            bot.answer_callback_query(call.id, "درخواست پیدا نشد.", show_alert=True)
            return
        user_id, status = row
        if status != "pending":
            bot.answer_callback_query(call.id, "این درخواست قبلاً بررسی شده است.", show_alert=True)
            return
        new_status = "approved" if action == "vipok" else "rejected"
        conn.execute("UPDATE vip_requests SET status = ? WHERE id = ?", (new_status, request_id))
        conn.commit()
    finally:
        conn.close()

    if action == "vipok":
        expiry = grant_vip(user_id, VIP_DURATION_DAYS)
        bot.send_message(user_id, f"🎉 پرداخت تأیید شد! اشتراک VIP به مدت {VIP_DURATION_DAYS} روز فعال شد.\nاعتبار تا: {expiry.astimezone().strftime('%Y-%m-%d %H:%M')}")
        bot.answer_callback_query(call.id, "اشتراک فعال شد.")
        bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=None)
    else:
        bot.send_message(user_id, "❌ درخواست VIP تأیید نشد. اگر فکر می‌کنی اشتباهی رخ داده، با پشتیبانی تماس بگیر.")
        bot.answer_callback_query(call.id, "درخواست رد شد.")
        bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=None)


@bot.message_handler(func=lambda m: m.text == "📞 پشتیبانی")
def support(message):
    if SUPPORT_USERNAME:
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(
            "💬 گفت‌وگو با پشتیبانی",
            url=f"https://t.me/{SUPPORT_USERNAME}"
        ))
        bot.send_message(message.chat.id, "برای ارتباط مستقیم با پشتیبانی از دکمه زیر استفاده کن. همچنین می‌توانی پیام خود را همین‌جا ثبت کنی.", reply_markup=markup)
    set_user_state(message.from_user.id, "support_message")
    bot.send_message(message.chat.id, "✍️ پیام یا مشکل خود را بنویس تا برای مدیر SPORTLIVE ارسال کنم.")




@bot.message_handler(commands=["admin"])
def admin_panel(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ دسترسی مدیر ندارید.")
        return
    bot.send_message(
        message.chat.id,
        "🛠 پنل مدیریت SPORTLIVE\n\n"
        "/grantvip USER_ID [DAYS] — فعال‌سازی VIP\n"
        "/revokevip USER_ID — لغو VIP\n"
        "/stats — آمار کاربران و درخواست‌ها\n"
        "/reply USER_ID متن — پاسخ به کاربر\n"
        "/broadcast — ارسال پیام همگانی"
    )


@bot.message_handler(commands=["grantvip"])
def admin_grant_vip(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ دسترسی مدیر ندارید.")
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        bot.reply_to(message, "فرمت: /grantvip USER_ID [DAYS]")
        return
    try:
        target = int(parts[1])
        days = int(parts[2]) if len(parts) > 2 else VIP_DURATION_DAYS
        expiry = grant_vip(target, days)
        bot.reply_to(message, f"✅ VIP برای کاربر {target} تا {expiry.astimezone().strftime('%Y-%m-%d %H:%M')} فعال شد.")
        bot.send_message(target, f"🎉 اشتراک VIP شما به مدت {days} روز توسط مدیر فعال شد.")
    except Exception as exc:
        bot.reply_to(message, f"خطا: {exc}")


@bot.message_handler(commands=["revokevip"])
def admin_revoke_vip(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ دسترسی مدیر ندارید.")
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        bot.reply_to(message, "فرمت: /revokevip USER_ID")
        return
    try:
        target = int(parts[1])
        conn = sqlite3.connect(DB)
        try:
            conn.execute("DELETE FROM vip_subscriptions WHERE user_id = ?", (target,))
            conn.commit()
        finally:
            conn.close()
        bot.reply_to(message, f"اشتراک VIP کاربر {target} لغو شد.")
        bot.send_message(target, "اشتراک VIP شما توسط مدیر لغو شد.")
    except Exception as exc:
        bot.reply_to(message, f"خطا: {exc}")


@bot.message_handler(commands=["stats"])
def admin_stats(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ دسترسی مدیر ندارید.")
        return
    conn = sqlite3.connect(DB)
    try:
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        requests_count = conn.execute("SELECT COUNT(*) FROM vip_requests WHERE status='pending'").fetchone()[0]
        active_vip = conn.execute("SELECT COUNT(*) FROM vip_subscriptions WHERE expires_at > ?", (_utc_now().isoformat(),)).fetchone()[0]
    finally:
        conn.close()
    bot.reply_to(message, f"📊 آمار SPORTLIVE\n👥 کاربران ثبت‌شده: {users}\n👑 VIP فعال: {active_vip}\n💳 درخواست VIP در انتظار: {requests_count}")


@bot.message_handler(commands=["myid"])
def show_my_id(message):
    bot.reply_to(message, f"شناسه عددی تلگرام شما: {message.from_user.id}")


@bot.message_handler(commands=["reply"])
def admin_reply_user(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ دسترسی مدیر ندارید.")
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3:
        bot.reply_to(message, "فرمت: /reply USER_ID متن پاسخ")
        return
    try:
        target = int(parts[1])
        bot.send_message(target, "📞 پاسخ پشتیبانی SPORTLIVE:\n\n" + parts[2])
        bot.reply_to(message, "✅ پاسخ برای کاربر ارسال شد.")
    except Exception as exc:
        bot.reply_to(message, f"ارسال پاسخ ناموفق بود: {exc}")


@bot.message_handler(commands=["broadcast"])
def admin_broadcast_start(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ دسترسی مدیر ندارید.")
        return
    set_user_state(message.from_user.id, "admin_broadcast")
    bot.reply_to(message, "متن پیام همگانی را ارسال کن. برای لغو /cancel را بفرست.")


@bot.message_handler(commands=["cancel"])
def cancel_user_action(message):
    clear_user_state(message.from_user.id)
    AI_CHAT_USERS.discard(message.from_user.id)
    AI_CHAT_HISTORY.pop(message.from_user.id, None)
    bot.reply_to(message, "عملیات لغو شد.")




@bot.message_handler(content_types=["web_app_data"])
def receive_webapp_team(message):
    try:
        data = json.loads(message.web_app_data.data)
        team = data.get("team")

        if team not in TEAMS:
            bot.send_message(message.chat.id, "❌ تیم نامعتبر است.")
            return

        save_team(message.from_user.id, team)

        bot.send_message(
            message.chat.id,
            f"✅ تیم محبوبت با موفقیت ذخیره شد: {team}"
        )
        main_menu(message.chat.id)

    except Exception as e:
        print("WebApp error:", e, flush=True)
        bot.send_message(message.chat.id, "❌ خطا در ثبت تیم. دوباره تلاش کن.")





STANDINGS_URL = "https://web-api.varzesh3.ir/v2.0/football/leagues/6/seasons/903038/standing"

def fetch_standings():
    response = requests.get(STANDINGS_URL, timeout=30)
    response.raise_for_status()
    data = response.json()

    if not data.get("teams"):
        raise ValueError("جدول خالی است")

    return data


def save_standings_cache(data):
    import json
    conn = sqlite3.connect(DB)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS standings_cache (
                id INTEGER PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT
            )
        """)
        conn.execute("""
            INSERT OR REPLACE INTO standings_cache (id, data, updated_at)
            VALUES (1, ?, ?)
        """, (json.dumps(data, ensure_ascii=False), datetime.now().isoformat()))
        conn.commit()
    finally:
        conn.close()


def get_standings_cache():
    import json
    conn = sqlite3.connect(DB)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS standings_cache (
                id INTEGER PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT
            )
        """)
        row = conn.execute(
            "SELECT data FROM standings_cache WHERE id = 1"
        ).fetchone()
        return json.loads(row[0]) if row else None
    finally:
        conn.close()


def automatic_standings_updater():
    while True:
        try:
            data = fetch_standings()
            save_standings_cache(data)
            print("Standings cache refreshed automatically.", flush=True)
        except Exception as e:
            print("Automatic standings update error:", str(e), flush=True)

        time.sleep(300)


@bot.message_handler(func=lambda m: m.text == "📊 جدول لیگ برتر ایران")
def show_standings(message):
    import html

    try:
        data = get_standings_cache()

        if not data:
            bot.send_message(message.chat.id, "⏳ در حال دریافت آخرین جدول...")
            data = fetch_standings()
            save_standings_cache(data)

        teams = data.get("teams", [])
        if not teams:
            bot.send_message(message.chat.id, "❌ جدول لیگ در دسترس نیست.")
            return

        teams = sorted(teams, key=lambda t: int(t.get("rank") or 999))

        lines = [
            "🏆 <b>جدول رده‌بندی لیگ برتر ایران</b>",
            f"📅 {html.escape(str(data.get('title') or 'لیگ خلیج فارس'))}",
            f"👥 تعداد تیم‌ها: {len(teams)}",
            "",
            "━━━━━━━━━━━━━━"
        ]

        for t in teams:
            rank = t.get("rank", "-")
            name = html.escape(str(t.get("name", "نامشخص")))
            lines.extend([
                f"<b>{rank}. {name}</b>",
                f"بازی: {t.get('played', 0)}  |  امتیاز: ⭐ {t.get('points', 0)}",
                f"برد: {t.get('wins', 0)}  مساوی: {t.get('draws', 0)}  باخت: {t.get('losses', 0)}",
                f"گل زده: {t.get('goalFor', 0)}  |  گل خورده: {t.get('goalAgainst', 0)}  |  تفاضل: {t.get('goalDifference', 0)}",
                "━━━━━━━━━━━━━━"
            ])

        lines.append("📊 منبع اطلاعات: Varzesh3")
        lines.append("🔄 به‌روزرسانی خودکار هر ۵ دقیقه")

        bot.send_message(
            message.chat.id,
            "\n".join(lines),
            parse_mode="HTML",
            disable_web_page_preview=True
        )

    except Exception as e:
        print("Standings error:", str(e), flush=True)
        bot.send_message(
            message.chat.id,
            "❌ دریافت جدول با خطا مواجه شد. دوباره تلاش کن."
        )
@bot.message_handler(func=lambda m: m.text == "👤 صفحه اختصاصی تیم من")
def team_profile(message):
    team = get_team(message.from_user.id)

    if not team:
        bot.send_message(message.chat.id, "اول تیم محبوبت رو انتخاب کن.")
        show_teams(message.chat.id)
        return

    url = "https://web-api.varzesh3.ir/v2.0/football/leagues/6/seasons/903038/standing"

    try:
        bot.send_message(message.chat.id, "⏳ در حال دریافت پروفایل تیم...")

        response = requests.get(url, timeout=30)
        response.raise_for_status()
        data = response.json()

        info = next(
            (t for t in data.get("teams", []) if t.get("name") == team),
            None
        )

        if not info:
            bot.send_message(message.chat.id, "اطلاعات تیم در جدول پیدا نشد.")
            return

        honours = get_team_honours(team)

        lines = [
            f"⚽ پروفایل اختصاصی {team}",
            "",
            f"🏆 رتبه در لیگ: {info.get('rank', '-')}",
            f"⭐ امتیاز: {info.get('points', 0)}",
            f"🎮 بازی: {info.get('played', 0)}",
            f"✅ برد: {info.get('wins', 0)}",
            f"🤝 مساوی: {info.get('draws', 0)}",
            f"❌ باخت: {info.get('losses', 0)}",
            "",
            f"⚽ گل زده: {info.get('goalFor', 0)}",
            f"🥅 گل خورده: {info.get('goalAgainst', 0)}",
            f"📈 تفاضل گل: {info.get('goalDifference', 0)}",
            "",
            "📋 پنج نتیجه اخیر:"
        ]

        recent = info.get("recentMatches", [])[:5]
        results = []

        for match in recent:
            result_type = match.get("resultType")
            if result_type == 1:
                symbol = "🟢 برد"
                results.append("W")
            elif result_type == 2:
                symbol = "🔴 باخت"
                results.append("L")
            elif result_type == 3:
                symbol = "🟡 مساوی"
                results.append("D")
            else:
                symbol = "⚪ نامشخص"

            lines.append(
                f"{symbol} | {match.get('tooltip', 'نتیجه نامشخص')}"
            )

        wins = results.count("W")
        draws = results.count("D")
        losses = results.count("L")

        lines.extend([
            "",
            "📈 عملکرد پنج بازی اخیر:",
            f"🟢 برد: {wins}",
            f"🟡 مساوی: {draws}",
            f"🔴 باخت: {losses}",
            "",
            "🏆 افتخارات:",
            honours or "اطلاعات ثبت نشده"
        ])

        bot.send_message(
            message.chat.id,
            "\n".join(lines),
            disable_web_page_preview=True
        )

    except Exception as e:
        print("Profile error:", str(e), flush=True)
        bot.send_message(message.chat.id, "❌ دریافت پروفایل تیم ناموفق بود.")



PLAYER_SEARCH_STATE = set()

SQUAD_CACHE_FILE = os.path.join(BASE_DIR, "squad_cache.json")

LEAGUE_TEAMS = [
    ("سپاهان", 10),
    ("پرسپولیس", 6),
    ("فولاد", 9),
    ("استقلال", 4),
    ("تراکتور", 18),
    ("آلومینیوم اراک", 901631),
    ("چادرملو اردکان", 903039),
    ("فجر سپاسی", 2),
    ("گل گهر", 44),
    ("خیبر خرم آباد", 901630),
    ("ذوب آهن", 1),
    ("پیکان", 11),
    ("استقلال خوزستان", 488),
    ("نساجی مازندران", 37),
    ("صنعت نفت آبادان", 21),
    ("ملوان", 14),
    ("شمس آذر قزوین", 902983),
    ("مس شهر بابک", 902597),
]


_SQUAD_FETCH_LOCK = threading.Lock()


def get_full_squad():
    """Fetch Varzesh3 squads concurrently and keep a 12-hour local cache."""
    if os.path.exists(SQUAD_CACHE_FILE):
        age = datetime.now().timestamp() - os.path.getmtime(SQUAD_CACHE_FILE)
        if age < 43200:
            try:
                with open(SQUAD_CACHE_FILE, "r", encoding="utf-8") as file:
                    cached = json.load(file)
                if isinstance(cached, list) and cached:
                    return cached
            except Exception as exc:
                print("Squad cache read error:", str(exc), flush=True)

    # Avoid duplicate full-league refreshes when the AI and player-search handler
    # are asked for squad data at nearly the same time.
    with _SQUAD_FETCH_LOCK:
        if os.path.exists(SQUAD_CACHE_FILE):
            age = datetime.now().timestamp() - os.path.getmtime(SQUAD_CACHE_FILE)
            if age < 43200:
                try:
                    with open(SQUAD_CACHE_FILE, "r", encoding="utf-8") as file:
                        cached = json.load(file)
                    if isinstance(cached, list) and cached:
                        return cached
                except Exception:
                    pass

        def fetch_one(team_item):
            team_name, team_id = team_item
            url = f"https://web-api.varzesh3.ir/v2.0/football/teams/{team_id}/squad"
            response = requests.get(url, timeout=7)
            response.raise_for_status()
            groups = response.json()
            team_players = []
            if not isinstance(groups, list):
                return team_name, team_players
            for group in groups:
                if not isinstance(group, dict):
                    continue
                role = group.get("role", "نامشخص")
                for player in group.get("players", []):
                    if not isinstance(player, dict) or not player.get("id"):
                        continue
                    item = dict(player)
                    item["teamName"] = team_name
                    item["role"] = role
                    team_players.append(item)
            return team_name, team_players

        all_players = {}
        from concurrent.futures import ThreadPoolExecutor, as_completed
        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = {executor.submit(fetch_one, item): item[0] for item in LEAGUE_TEAMS}
            for future in as_completed(futures):
                team_name = futures[future]
                try:
                    _, team_players = future.result()
                    for player in team_players:
                        all_players[str(player["id"])] = player
                except Exception as exc:
                    print(f"Squad error ({team_name}): {exc}", flush=True)

        players = list(all_players.values())
        if not players:
            raise RuntimeError("هیچ ترکیبی از API ورزش سه دریافت نشد.")

        # Cache only a reasonably complete result; a partial network outage must
        # not become a 12-hour authoritative-looking roster snapshot.
        if len(players) >= 50:
            temp_path = SQUAD_CACHE_FILE + ".tmp"
            with open(temp_path, "w", encoding="utf-8") as file:
                json.dump(players, file, ensure_ascii=False)
            os.replace(temp_path, SQUAD_CACHE_FILE)
            print(f"Squad cache updated: {len(players)} players", flush=True)
        else:
            print(f"Squad refresh returned partial data: {len(players)} players; not cached", flush=True)
        return players


@bot.callback_query_handler(func=lambda call: call.data == "player_search")
def start_player_search(call):
    PLAYER_SEARCH_STATE.add(call.from_user.id)
    bot.answer_callback_query(call.id)
    bot.send_message(
        call.message.chat.id,
        "🔎 نام بازیکن موردنظرت رو بفرست:"
    )


@bot.message_handler(
    func=lambda m: m.from_user.id in PLAYER_SEARCH_STATE
)
def search_player_by_name(message):
    PLAYER_SEARCH_STATE.discard(message.from_user.id)

    try:
        query = (message.text or "").strip()

        if len(query) < 2:
            bot.send_message(
                message.chat.id,
                "❌ نام بازیکن کوتاهه؛ دوباره جست‌وجو کن."
            )
            return

        normalize = lambda s: (
            s.replace("ي", "ی")
             .replace("ك", "ک")
             .casefold()
        )

        players = get_full_squad()

        found = [
            p for p in players
            if normalize(query) in normalize(p.get("name", ""))
        ]

        if not found:
            bot.send_message(
                message.chat.id,
                f"❌ بازیکنی با نام «{query}» در ترکیب تیم‌های لیگ پیدا نشد."
            )
            return

        markup = types.InlineKeyboardMarkup(row_width=1)

        for player in found[:50]:
            player_id = player.get("id")
            label = (
                f'{player.get("name", "نامشخص")} '
                f'- {player.get("teamName", "بدون تیم")}'
            )

            markup.add(
                types.InlineKeyboardButton(
                    label,
                    callback_data=f"squadplayer_{player_id}"
                )
            )

        bot.send_message(
            message.chat.id,
            f"🔎 {len(found)} نتیجه برای «{query}» پیدا شد:",
            reply_markup=markup
        )

    except Exception as e:
        print("Player search error:", str(e), flush=True)
        bot.send_message(
            message.chat.id,
            "❌ جست‌وجوی بازیکن با خطا مواجه شد."
        )



PLAYER_COMPARE_STATE = {}


@bot.callback_query_handler(func=lambda call: call.data == "player_compare")
def start_player_compare(call):
    PLAYER_COMPARE_STATE[call.from_user.id] = {"step": 1}
    bot.answer_callback_query(call.id)
    bot.send_message(
        call.message.chat.id,
        "⚔️ مقایسه بازیکنان\n\nنام بازیکن اول را وارد کن:"
    )


@bot.message_handler(
    func=lambda m: m.from_user.id in PLAYER_COMPARE_STATE
)
def search_compare_player(message):
    user_id = message.from_user.id
    state = PLAYER_COMPARE_STATE.get(user_id)

    if not state:
        return

    query = (message.text or "").strip()
    if len(query) < 2:
        bot.send_message(message.chat.id, "نام بازیکن حداقل دو حرف باشد.")
        return

    try:
        normalize = lambda s: (
            s.replace("ي", "ی")
             .replace("ك", "ک")
             .casefold()
        )

        players = get_full_squad()
        first_id = state.get("first_id")

        found = [
            player for player in players
            if normalize(query) in normalize(player.get("name", ""))
            and str(player.get("id")) != str(first_id)
        ]

        if not found:
            bot.send_message(
                message.chat.id,
                "بازیکنی با این نام پیدا نشد؛ نام دیگری وارد کن:"
            )
            return

        markup = types.InlineKeyboardMarkup(row_width=1)

        for player in found[:30]:
            player_id = player.get("id")
            label = (
                f'{player.get("name", "نامشخص")} '
                f'- {player.get("teamName", "بدون تیم")}'
            )
            markup.add(
                types.InlineKeyboardButton(
                    label,
                    callback_data=f"pcmp_{player_id}"
                )
            )

        step_text = "اول" if state["step"] == 1 else "دوم"
        bot.send_message(
            message.chat.id,
            f"بازیکن {step_text} را انتخاب کن:",
            reply_markup=markup
        )

    except Exception as e:
        print("Compare search error:", str(e), flush=True)
        bot.send_message(message.chat.id, "خطا در جست‌وجوی بازیکن.")


@bot.callback_query_handler(
    func=lambda call: call.data.startswith("pcmp_")
)
def select_compare_player(call):
    user_id = call.from_user.id
    state = PLAYER_COMPARE_STATE.get(user_id)

    if not state:
        bot.answer_callback_query(call.id, "ابتدا مقایسه را شروع کن.")
        return

    player_id = call.data.replace("pcmp_", "", 1)

    try:
        players = get_full_squad()
        selected = next(
            (p for p in players if str(p.get("id")) == player_id),
            None
        )

        if not selected:
            bot.answer_callback_query(call.id, "بازیکن پیدا نشد.")
            return

        if state["step"] == 1:
            state["first_id"] = player_id
            state["step"] = 2

            bot.answer_callback_query(call.id, "بازیکن اول انتخاب شد.")
            bot.send_message(
                call.message.chat.id,
                f'✅ بازیکن اول: {selected.get("name")}\n\n'
                "حالا نام بازیکن دوم را وارد کن:"
            )
            return

        first_id = state.get("first_id")
        if str(first_id) == str(player_id):
            bot.answer_callback_query(
                call.id,
                "دو بازیکن باید متفاوت باشند."
            )
            return

        first = next(
            (p for p in players if str(p.get("id")) == str(first_id)),
            None
        )

        if not first:
            bot.answer_callback_query(call.id, "بازیکن اول پیدا نشد.")
            PLAYER_COMPARE_STATE.pop(user_id, None)
            return

        bot.answer_callback_query(call.id, "در حال آماده‌سازی مقایسه...")
        PLAYER_COMPARE_STATE.pop(user_id, None)

        stats_url = (
            "https://web-api.varzesh3.ir/v2.0/football/"
            "leagues/6/seasons/903038/stats/players"
        )
        response = requests.get(stats_url, timeout=30)
        response.raise_for_status()
        categories = response.json()

        stats = {str(first_id): {}, str(player_id): {}}

        for category in categories:
            title = category.get("title", "آمار")
            for item in category.get("items", []):
                pid = str(item.get("id"))
                if pid in stats:
                    stats[pid][title] = item.get("stat", "-")

        def player_details(player):
            return [
                player.get("name", "-"),
                player.get("teamName", "-"),
                player.get("role", "-"),
                str(player.get("age", "-")),
                str(player.get("shirtNumber", "-")),
            ]

        first_details = player_details(first)
        second_details = player_details(selected)

        labels = ["نام", "تیم", "پست", "سن", "شماره پیراهن"]

        lines = ["⚔️ مقایسه دو بازیکن", ""]

        for label, a, b in zip(
            labels, first_details, second_details
        ):
            lines.append(f"{label}:")
            lines.append(f"🔹 {a}")
            lines.append(f"🔸 {b}")
            lines.append("")

        lines.append("📊 آمار ثبت‌شده در جدول برترین‌های لیگ")

        stat_titles = []
        for category in categories:
            title = category.get("title", "آمار")
            if title not in stat_titles:
                stat_titles.append(title)

        for title in stat_titles:
            a = stats[str(first_id)].get(title, "در جدول برترین‌ها نیست")
            b = stats[str(player_id)].get(title, "در جدول برترین‌ها نیست")
            lines.append(f"\n{title}:")
            lines.append(f"🔹 {a}")
            lines.append(f"🔸 {b}")

        bot.send_message(
            call.message.chat.id,
            "\n".join(lines),
            disable_web_page_preview=True
        )

    except Exception as e:
        PLAYER_COMPARE_STATE.pop(user_id, None)
        print("Player compare error:", str(e), flush=True)
        bot.send_message(
            call.message.chat.id,
            "❌ مقایسه بازیکنان با خطا مواجه شد."
        )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith("squadplayer_")
)
def show_squad_player_profile(call):
    try:
        player_id = call.data.replace("squadplayer_", "", 1)

        players = get_full_squad()
        player = next(
            (p for p in players if str(p.get("id")) == player_id),
            None
        )

        if not player:
            bot.answer_callback_query(call.id, "بازیکن پیدا نشد.")
            return

        bot.answer_callback_query(call.id)

        url = f"https://web-api.varzesh3.ir/v2.0/football/players/{player_id}"
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        info = response.json()

        team = info.get("team") or {}
        lines = [
            f"👤 نام: {info.get('name', player.get('name', 'نامشخص'))}",
            f"🏟 تیم: {team.get('name', player.get('teamName', 'نامشخص'))}",
            f"⚽ پست: {info.get('role', player.get('role', 'نامشخص'))}",
            f"🔢 شماره پیراهن: {info.get('shirtNumber', player.get('shirtNumber', 'ثبت نشده'))}",
            f"🎂 سن: {info.get('age', player.get('age', 'ثبت نشده'))}",
            f"🌍 ملیت: {info.get('country', 'ثبت نشده')}",
            f"👥 دنبال‌کننده‌ها: {info.get('followerCount', 0)}",
        ]

        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton(
                "📰 اخبار بازیکن",
                callback_data=f"pnews_{player_id}"
            ),
            types.InlineKeyboardButton(
                "🎬 ویدیوهای بازیکن",
                callback_data=f"pvideo_{player_id}"
            )
        )

        portrait = info.get("portrait") or player.get("portrait")
        caption = "\n".join(lines)

        if portrait:
            bot.send_photo(
                call.message.chat.id,
                portrait,
                caption=caption,
                reply_markup=markup
            )
        else:
            bot.send_message(
                call.message.chat.id,
                caption,
                reply_markup=markup
            )

    except Exception as e:
        print("Squad player profile error:", str(e), flush=True)
        bot.send_message(
            call.message.chat.id,
            "❌ دریافت اطلاعات بازیکن ناموفق بود."
        )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith(("pnews_", "pvideo_"))
)
def show_player_media(call):
    try:
        player_id = call.data.split("_", 1)[1]
        kind = call.data.split("_", 1)[0]

        url = (
            f"https://web-api.varzesh3.ir/v2.0/football/players/"
            f"{player_id}/at-a-glance"
        )
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        data = response.json()

        if kind == "pnews":
            items = data.get("news", [])
            title = "📰 اخبار بازیکن"
        else:
            items = data.get("videos", [])
            title = "🎬 ویدیوهای بازیکن"

        if not items:
            bot.answer_callback_query(call.id, "موردی پیدا نشد.")
            return

        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, title)

        for item in items[:8]:
            name = item.get("title", "بدون عنوان")
            link = item.get("link", "")
            date = item.get("persianPublishedOn", "")
            description = item.get("shortDescription", "")
            duration = item.get("duration", "")

            text = f"🔹 {name}"
            if date:
                text += f"\n🕒 {date}"
            if duration:
                text += f"\n⏱ مدت: {duration}"
            if description:
                text += f"\n{description}"
            if link:
                text += f"\n🔗 {link}"

            image = item.get("picture") if kind == "pnews" else item.get("cover")

            if image:
                bot.send_photo(
                    call.message.chat.id,
                    image,
                    caption=text[:1024]
                )
            else:
                bot.send_message(
                    call.message.chat.id,
                    text[:4000]
                )

    except Exception as e:
        print("Player media error:", str(e), flush=True)
        bot.send_message(
            call.message.chat.id,
            "❌ دریافت اخبار یا ویدیوهای بازیکن ناموفق بود."
        )


@bot.callback_query_handler(func=lambda call: call.data.startswith("player_") and call.data.replace("player_", "", 1).isdigit())
def show_player_profile(call):
    try:
        player_id = int(call.data.replace("player_", "", 1))

        url = "https://web-api.varzesh3.ir/v2.0/football/leagues/6/seasons/903038/stats/players"
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        data = response.json()

        player_info = None
        player_stats = []

        for category in data:
            for player in category.get("items", []):
                if player.get("id") == player_id:
                    if player_info is None:
                        player_info = player
                    player_stats.append(
                        (category.get("title", "آمار"), player.get("stat", "-"))
                    )

        if not player_info:
            bot.answer_callback_query(call.id, "بازیکن پیدا نشد.")
            return

        name = player_info.get("name", "نامشخص")
        team = player_info.get("teamName", "بدون تیم")
        number = player_info.get("shirtNumber", "-")
        portrait = player_info.get("portrait")
        team_logo = player_info.get("teamLogo")
        player_link = player_info.get("link")

        lines = [
            f"👤 پروفایل بازیکن",
            "",
            f"⚽ نام: {name}",
            f"🏟 تیم: {team}",
            f"👕 شماره پیراهن: {number}",
            "",
            "📊 آمار بازیکن در لیگ برتر:"
        ]

        if player_stats:
            for title, stat in player_stats:
                lines.append(f"• {title}: {stat}")
        else:
            lines.append("آماری برای این بازیکن ثبت نشده است.")

        bot.answer_callback_query(call.id, "پروفایل آماده شد.")

        if player_link:
            full_link = "https://www.varzesh3.com" + player_link
            lines.append("")
            lines.append(f"🔗 صفحه بازیکن: {full_link}")

        if portrait:
            bot.send_photo(
                call.message.chat.id,
                portrait,
                caption="\n".join(lines)
            )
        else:
            bot.send_message(call.message.chat.id, "\n".join(lines))

        if team_logo:
            bot.send_photo(
                call.message.chat.id,
                team_logo,
                caption=f"🏟 لوگوی باشگاه {team}"
            )

    except Exception as e:
        print("Player profile error:", str(e), flush=True)
        bot.answer_callback_query(call.id, "خطا در دریافت پروفایل.")
        bot.send_message(call.message.chat.id, "❌ دریافت پروفایل بازیکن ناموفق بود.")


@bot.message_handler(func=lambda m: m.text == "📈 آمار بازیکنان")
def player_stats_menu(message):
    markup = types.InlineKeyboardMarkup(row_width=2)

    options = [
        ("🔎 جست‌وجوی بازیکن", "player_search"),
        ("⚔️ مقایسه دو بازیکن", "player_compare"),
        ("⚽ برترین گلزنان", "stat_1"),
        ("🎯 برترین پاسورها", "stat_2"),
        ("🧤 کلین‌شیت دروازه‌بان‌ها", "stat_3"),
        ("⭐ گل + پاس گل", "stat_7"),
        ("🟨 کارت زرد", "stat_6"),
        ("🟥 کارت قرمز", "stat_5"),
        ("⏱ دقایق حضور", "stat_8"),
        ("⚡ سریع‌ترین گل‌ها", "stat_10"),
    ]

    buttons = [
        types.InlineKeyboardButton(label, callback_data=callback)
        for label, callback in options
    ]

    markup.add(*buttons)
    bot.send_message(
        message.chat.id,
        "📈 آمار بازیکنان لیگ برتر\n\nآمار موردنظرت رو انتخاب کن:",
        reply_markup=markup
    )



PLAYER_STATS_URL = "https://web-api.varzesh3.ir/v2.0/football/leagues/6/seasons/903038/stats/players"

def fetch_player_stats():
    response = requests.get(PLAYER_STATS_URL, timeout=30)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list):
        raise ValueError("ساختار پاسخ آمار بازیکنان معتبر نیست")
    return data


def save_player_stats_cache(data):
    import json
    conn = sqlite3.connect(DB)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS player_stats_cache (
                id INTEGER PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT
            )
        """)
        conn.execute("""
            INSERT OR REPLACE INTO player_stats_cache (id, data, updated_at)
            VALUES (1, ?, ?)
        """, (json.dumps(data, ensure_ascii=False), datetime.now().isoformat()))
        conn.commit()
    finally:
        conn.close()


def get_player_stats_cache():
    import json
    conn = sqlite3.connect(DB)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS player_stats_cache (
                id INTEGER PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT
            )
        """)
        row = conn.execute(
            "SELECT data FROM player_stats_cache WHERE id = 1"
        ).fetchone()
        return json.loads(row[0]) if row else None
    finally:
        conn.close()


def automatic_player_stats_updater():
    while True:
        try:
            data = fetch_player_stats()
            save_player_stats_cache(data)
            print("Player statistics cache refreshed automatically.", flush=True)
        except Exception as e:
            print("Automatic player stats update error:", str(e), flush=True)

        time.sleep(300)


@bot.callback_query_handler(func=lambda call: call.data.startswith("stat_"))
def show_player_stats(call):
    try:
        stat_type = int(call.data.replace("stat_", "", 1))

        data = get_player_stats_cache()
        if not data:
            data = fetch_player_stats()
            save_player_stats_cache(data)

        category = next(
            (item for item in data if item.get("type") == stat_type),
            None
        )

        if not category:
            bot.answer_callback_query(call.id, "این آمار پیدا نشد.")
            return

        items = category.get("items", [])
        if not items:
            bot.answer_callback_query(call.id, "اطلاعاتی برای نمایش وجود ندارد.")
            return

        lines = [
            f"📈 {category.get('title', 'آمار بازیکنان')}",
            "🏆 لیگ برتر ایران",
            "",
            "برای مشاهده مشخصات بازیکن، دکمه زیر نام او را انتخاب کن:",
            "🔄 اطلاعات به‌صورت خودکار هر ۵ دقیقه بررسی می‌شود.",
            ""
        ]

        markup = types.InlineKeyboardMarkup(row_width=1)

        for index, player in enumerate(items, 1):
            name = player.get("name", "نامشخص")
            team = player.get("teamName", "بدون تیم")
            stat = player.get("stat", "-")
            player_id = player.get("id")

            lines.append(f"{index}. {name} ({team}) — {stat}")

            if player_id:
                markup.add(types.InlineKeyboardButton(
                    f"👤 {name}",
                    callback_data=f"player_{player_id}"
                ))

        bot.answer_callback_query(call.id, "آمار دریافت شد.")
        bot.send_message(
            call.message.chat.id,
            "\n".join(lines),
            reply_markup=markup,
            disable_web_page_preview=True
        )

    except Exception as e:
        print("Player stats error:", str(e), flush=True)
        bot.answer_callback_query(call.id, "دریافت آمار ناموفق بود.")
        bot.send_message(
            call.message.chat.id,
            "❌ دریافت آمار بازیکنان با خطا مواجه شد."
        )
@bot.message_handler(func=lambda m: m.text == "🔄 نقل‌وانتقالات تیم من")
def show_team_transfers(message):
    team = get_team(message.from_user.id)

    if not team:
        bot.send_message(message.chat.id, "ابتدا تیم مورد علاقه‌ات را انتخاب کن.")
        show_teams(message.chat.id)
        return

    team_id = dict(LEAGUE_TEAMS).get(team)

    if not team_id:
        bot.send_message(message.chat.id, "شناسه این تیم پیدا نشد.")
        return

    try:
        url = f"https://web-api.varzesh3.ir/v2.0/football/teams/{team_id}/transfers"
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        data = response.json()

        lines = [f"🔄 نقل‌وانتقالات {team}", ""]

        incoming = data.get("incomings", [])
        outgoing = data.get("outgoings", [])

        lines.append("🟢 ورودی‌ها:")
        if incoming:
            for player in incoming[:8]:
                name = player.get("name", "بازیکن نامشخص")
                source = (player.get("team") or {}).get("name", "نامشخص")
                kind = player.get("transferTypeTitle", "")
                lines.append(f"• {name} | از {source} | {kind}")
        else:
            lines.append("موردی ثبت نشده است.")

        lines.extend(["", "🔴 خروجی‌ها:"])
        if outgoing:
            for player in outgoing[:8]:
                name = player.get("name", "بازیکن نامشخص")
                destination = (player.get("team") or {}).get("name", "نامشخص")
                kind = player.get("transferTypeTitle", "")
                lines.append(f"• {name} | به {destination} | {kind}")
        else:
            lines.append("موردی ثبت نشده است.")

        bot.send_message(message.chat.id, "\n".join(lines))

    except Exception as e:
        print("خطا در دریافت نقل‌وانتقالات:", e)
        bot.send_message(message.chat.id, "دریافت اطلاعات نقل‌وانتقالات با خطا مواجه شد.")



@bot.message_handler(func=lambda m: m.text in (
    "📰 اخبار تیم من",
    "🎥 ویدئوهای تیم من",
    "📸 گالری تصاویر تیم من"
))
def show_team_media(message):
    team = get_team(message.from_user.id)

    if not team:
        bot.send_message(message.chat.id, "ابتدا تیم مورد علاقه‌ات را انتخاب کن.")
        show_teams(message.chat.id)
        return

    team_id = dict(LEAGUE_TEAMS).get(team)
    if not team_id:
        bot.send_message(message.chat.id, "شناسه تیم پیدا نشد.")
        return

    try:
        url = f"https://web-api.varzesh3.ir/v2.0/football/teams/{team_id}/at-a-glance"
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        data = response.json()

        if message.text == "📰 اخبار تیم من":
            items = data.get("news", [])[:5]
            bot.send_message(message.chat.id, f"📰 آخرین اخبار {team}")
            if not items:
                bot.send_message(message.chat.id, "خبری برای این تیم ثبت نشده است.")
                return

            for item in items:
                title = item.get("title", "خبر بدون عنوان")
                desc = item.get("shortDescription", "")
                date = item.get("persianPublishedOn", "")
                link = item.get("link", "")
                caption = f"📰 {title}\n\n{desc}\n\n🕒 {date}\n{link}"
                picture = item.get("picture")

                if picture:
                    bot.send_photo(message.chat.id, picture, caption=caption[:1024])
                else:
                    bot.send_message(message.chat.id, caption[:4000])

        elif message.text == "🎥 ویدئوهای تیم من":
            items = data.get("videos", [])[:5]
            bot.send_message(message.chat.id, f"🎥 آخرین ویدئوهای {team}")
            if not items:
                bot.send_message(message.chat.id, "ویدئویی برای این تیم ثبت نشده است.")
                return

            for item in items:
                title = item.get("title", "ویدئو بدون عنوان")
                duration = item.get("duration", "")
                date = item.get("persianPublishedOn", "")
                link = item.get("link", "")
                caption = f"🎥 {title}\n⏱ مدت: {duration}\n🕒 {date}\n{link}"
                cover = item.get("cover")

                if cover:
                    bot.send_photo(message.chat.id, cover, caption=caption[:1024])
                else:
                    bot.send_message(message.chat.id, caption[:4000])

        else:
            albums = data.get("albums", [])[:6]
            bot.send_message(message.chat.id, f"📸 آلبوم تصاویر {team}")
            if not albums:
                bot.send_message(message.chat.id, "آلبومی برای این تیم ثبت نشده است.")
                return

            for album in albums:
                photos = album.get("photos", [])
                cover = next(
                    (photo.get("path") for photo in photos if photo.get("isCover")),
                    photos[0].get("path") if photos else None
                )
                title = album.get("title", "آلبوم بدون عنوان")
                date = album.get("persianPublishedOn", "")
                count = album.get("pictureCount", 0)
                link = album.get("link", "")
                caption = f"📸 {title}\n🗓 {date}\n🖼 تعداد تصاویر: {count}\n{link}"

                if cover:
                    bot.send_photo(message.chat.id, cover, caption=caption[:1024])
                else:
                    bot.send_message(message.chat.id, caption[:4000])

    except Exception as e:
        print("خطا در دریافت رسانه‌های تیم:", e)
        bot.send_message(message.chat.id, "دریافت اطلاعات رسانه‌ای تیم با خطا مواجه شد.")


@bot.message_handler(func=lambda m: m.text == "📡 پخش زنده فوتبال آسیا")
def open_asia_streams(message):
    # Legacy menu text is kept compatible, but all live entry points open the Mini App.
    send_live_miniapp(message.chat.id)


@bot.message_handler(func=lambda m: m.text == "🇮🇷 پخش زنده لیگ ایران")
def open_iran_streams(message):
    # No external broadcaster/channel redirect from the live menu.
    send_live_miniapp(message.chat.id)


@bot.message_handler(func=lambda m: bool(m.text) and not m.text.startswith("/") and get_user_state(m.from_user.id) == "vip_receipt")
def receive_vip_receipt_text(message):
    save_vip_request(message, note=message.text[:1000])

@bot.message_handler(func=lambda m: bool(m.text) and not m.text.startswith("/") and get_user_state(m.from_user.id) == "support_message")
def receive_support_message(message):
    text = message.text.strip()[:3000]
    if not text:
        bot.send_message(message.chat.id, "لطفاً متن پیام را ارسال کن.")
        return
    conn = sqlite3.connect(DB)
    try:
        conn.execute(
            "INSERT INTO support_messages(user_id, message, created_at) VALUES (?, ?, ?)",
            (message.from_user.id, text, _utc_now().isoformat())
        )
        conn.commit()
    finally:
        conn.close()
    clear_user_state(message.from_user.id)
    if ADMIN_IDS:
        notify_admins(
            "📩 پیام جدید پشتیبانی\n"
            f"کاربر: {user_label(message.from_user)}\n\n{text}"
        )
        bot.send_message(message.chat.id, "✅ پیام تو برای پشتیبانی ارسال شد. پاسخ از همین مسیر پیگیری می‌شود.")
    else:
        bot.send_message(message.chat.id, "⚠️ پیام ثبت شد، اما مدیر ربات هنوز شناسه مدیریتی را تنظیم نکرده است؛ فعلاً امکان ارسال پیام به پشتیبانی وجود ندارد.")

@bot.message_handler(func=lambda m: bool(m.text) and not m.text.startswith("/") and get_user_state(m.from_user.id) == "admin_broadcast")
def admin_broadcast_send(message):
    if not is_admin(message.from_user.id):
        clear_user_state(message.from_user.id)
        return
    content = message.text.strip()
    clear_user_state(message.from_user.id)
    conn = sqlite3.connect(DB)
    try:
        rows = conn.execute("SELECT user_id FROM users").fetchall()
    finally:
        conn.close()
    sent_count = 0
    failed_count = 0
    for (user_id,) in rows:
        try:
            bot.send_message(user_id, content)
            sent_count += 1
        except Exception:
            failed_count += 1
    bot.reply_to(message, f"📣 ارسال همگانی تمام شد.\n✅ موفق: {sent_count}\n❌ ناموفق: {failed_count}")


# === SPORTLIVE GROQ AI ASSISTANT ===


def _sportlive_cache_timestamp(table_name):
    allowed_tables = {"standings_cache", "player_stats_cache"}
    if table_name not in allowed_tables:
        return None
    conn = sqlite3.connect(DB)
    try:
        row = conn.execute(
            f"SELECT updated_at FROM {table_name} WHERE id = 1"
        ).fetchone()
        return row[0] if row and row[0] else None
    except Exception as e:
        print("AI cache timestamp error:", str(e), flush=True)
        return None
    finally:
        conn.close()


# Curated historical winners for Iran's top division (Persian Gulf Pro League).
# Season labels follow the Gregorian start/end years. Cross-checkable references:
# worldfootball.net winners archive and FBref season history; the 2023/24 title
# is additionally reported by IranProLeague.com. Do not extrapolate to seasons
# absent from this table.
HISTORICAL_IRAN_LEAGUE_CHAMPIONS = {
    "2001/02": "پرسپولیس",
    "2002/03": "سپاهان",
    "2003/04": "پاس تهران",
    "2004/05": "فولاد خوزستان",
    "2005/06": "استقلال",
    "2006/07": "سایپا",
    "2007/08": "پرسپولیس",
    "2008/09": "استقلال",
    "2009/10": "سپاهان",
    "2010/11": "سپاهان",
    "2011/12": "سپاهان",
    "2012/13": "استقلال",
    "2013/14": "فولاد خوزستان",
    "2014/15": "سپاهان",
    "2015/16": "استقلال خوزستان",
    "2016/17": "پرسپولیس",
    "2017/18": "پرسپولیس",
    "2018/19": "پرسپولیس",
    "2019/20": "پرسپولیس",
    "2020/21": "پرسپولیس",
    "2021/22": "استقلال",
    "2022/23": "پرسپولیس",
    "2023/24": "پرسپولیس",
    "2024/25": "تراکتور",
}


def _sl_normalize_text(value):
    value = str(value or "").strip().replace("ي", "ی").replace("ك", "ک")
    value = value.replace("‌", " ").replace("ـ", "")
    return " ".join(value.casefold().split())


def _sportlive_historical_context(user_text):
    """Return verified historical league winners relevant to the user's question."""
    import re
    q = _sl_normalize_text(user_text)
    digit_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    q = q.translate(digit_map)
    if not any(word in q for word in ("قهرمان", "قهرمانی", "champion", "winner", "برنده لیگ")):
        return ""

    records = HISTORICAL_IRAN_LEAGUE_CHAMPIONS
    selected = []
    season_match = re.search(r"(20\d{2})\s*[/\-]\s*(\d{2}|20\d{2})", q)
    if season_match:
        start = int(season_match.group(1))
        end_text = season_match.group(2)
        end = int(end_text) if len(end_text) == 4 else (start // 100) * 100 + int(end_text)
        if end < start:
            end += 100
        key = f"{start}/{str(end)[-2:]}"
        if key in records:
            selected = [(key, records[key])]

    if not selected:
        # Four-digit Gregorian year means the season ending in that year.
        year_match = re.search(r"\b(20\d{2})\b", q)
        if year_match:
            year = int(year_match.group(1))
            selected = [(season, club) for season, club in records.items()
                        if int(season.split("/")[1]) + 2000 == year]

    if not selected:
        words = {"یک": 1, "دو": 2, "سه": 3, "چهار": 4, "پنج": 5,
                 "شش": 6, "هفت": 7, "هشت": 8, "نه": 9, "ده": 10}
        ago = re.search(r"(\d+)\s*سال\s*(?:پیش|قبل)", q)
        if not ago:
            for word, number in words.items():
                if f"{word} سال پیش" in q or f"{word} سال قبل" in q:
                    ago_year = datetime.now().year - number
                    selected = [(season, club) for season, club in records.items()
                                if int(season.split("/")[1]) + 2000 == ago_year]
                    break
        else:
            ago_year = datetime.now().year - int(ago.group(1))
            selected = [(season, club) for season, club in records.items()
                        if int(season.split("/")[1]) + 2000 == ago_year]

    if not selected:
        selected = list(records.items())[-8:]

    lines = [f"{season}: {club}" for season, club in selected]
    return (
        "قهرمانان ثبت‌شده لیگ برتر ایران (فصل میلادی):\n" + "\n".join(lines) +
        "\nمنبع آرشیوی برای راستی‌آزمایی: "
        "https://www.worldfootball.net/competition/co1156/iran-persian-gulf-pro-league/records-winners-list/ "
        "و https://fbref.com/en/comps/64/history/Persian-Gulf-Pro-League-Seasons ؛ "
        "برای قهرمانی 2023/24 همچنین https://www.iranproleague.net/17786-persepolis-crowned-pgpl-champions-for-ninth-time . "
        "این داده فقط درباره لیگ برتر ایران است؛ اگر کاربر نام لیگ را نگفته، "
        "ابتدا بپرس کدام لیگ مدنظر اوست و از تعمیم این فهرست خودداری کن."
    )


def _sportlive_roster_context(user_text):
    """Attach exact Varzesh3 squad matches for player-to-team questions."""
    q = _sl_normalize_text(user_text)
    player_intent = any(term in q for term in (
        "کدوم تیم", "کدام تیم", "مال کدوم", "عضو کدام", "عضو کدوم",
        "تیمش چیه", "برای کدوم تیم", "بازیکن", "plays for", "which team"
    ))
    if not player_intent:
        return ""
    try:
        players = get_full_squad()
    except Exception as exc:
        print("AI squad context unavailable:", str(exc), flush=True)
        return "فهرست ترکیب بازیکنان از Varzesh3 در این نوبت دریافت نشد؛ درباره تیم فعلی بازیکن حدس نزن."

    q_compact = q.replace(" ", "")
    matches = []
    for player in players:
        if not isinstance(player, dict):
            continue
        name = str(player.get("name") or player.get("fullName") or "").strip()
        team = str(player.get("teamName") or "").strip()
        if not name or not team:
            continue
        norm_name = _sl_normalize_text(name)
        compact_name = norm_name.replace(" ", "")
        name_tokens = [token for token in norm_name.split() if len(token) > 1]
        exact = compact_name and compact_name in q_compact
        token_hits = sum(1 for token in name_tokens if token in q)
        if exact or (len(name_tokens) >= 2 and token_hits >= len(name_tokens)) or (len(name_tokens) == 1 and token_hits == 1):
            matches.append({
                "name": name,
                "team": team,
                "position": str(player.get("role") or player.get("position") or "نامشخص"),
                "shirt": player.get("shirtNumber") or player.get("number") or "",
            })

    # Deduplicate by normalized name/team and keep the result compact.
    unique = {}
    for item in matches:
        unique[(_sl_normalize_text(item["name"]), _sl_normalize_text(item["team"]))] = item
    matches = list(unique.values())[:12]
    if not matches:
        return (
            "در ترکیب‌های فعلی تیم‌های پوشش‌داده‌شده در Varzesh3، "
            "بازیکنی با تطبیق روشن با متن سؤال پیدا نشد. ممکن است بازیکن خارج از "
            "این لیگ/ترکیب‌ها باشد یا املای نام متفاوت باشد؛ تیم او را حدس نزن."
        )
    lines = [f"{x['name']} | تیم: {x['team']} | پست: {x['position']}" for x in matches]
    return "تطبیق مستقیم نام بازیکن با ترکیب تیم‌ها در Varzesh3 (داده فعلی کش‌شده):\n" + "\n".join(lines)


def _sportlive_ai_context(user_id, user_text=""):
    import json

    sections = []
    now = datetime.now()

    sections.append(
        "زمان دریافت اطلاعات: " + now.strftime("%Y-%m-%d %H:%M")
    )

    # تیم انتخاب‌شده و اخبار آن
    try:
        team = get_team(user_id)
    except Exception:
        team = None

    if team:
        sections.append("تیم مورد علاقه کاربر: " + str(team))

        try:
            team_id = dict(LEAGUE_TEAMS).get(team)
            if team_id:
                url = (
                    "https://web-api.varzesh3.ir/v2.0/football/"
                    f"teams/{team_id}/at-a-glance"
                )
                response = requests.get(url, timeout=15)
                response.raise_for_status()
                data = response.json()

                news = data.get("news", [])[:5]
                news_lines = []

                for item in news:
                    news_lines.append(
                        "عنوان: " + str(item.get("title", "")) +
                        " | تاریخ: " + str(item.get("persianPublishedOn", "")) +
                        " | خلاصه: " + str(item.get("shortDescription", "")) +
                        " | لینک: " + str(item.get("link", ""))
                    )

                if news_lines:
                    sections.append(
                        "اخبار تیم از Varzesh3:\n" + "\n".join(news_lines)
                    )
        except Exception as e:
            print("AI team news context error:", str(e), flush=True)

    # مسابقات زنده، روزانه و آینده لیگ‌های آسیایی از SportAPI
    if SPORTAPI_KEY:
        try:
            headers = {"X-Api-Key": SPORTAPI_KEY}
            asian_ids = {68084, 68085}
            league_names = {
                68084: "لیگ آسیایی ۱",
                68085: "لیگ آسیایی ۲"
            }
            games_found = {}

            # مسابقات دیروز، امروز و فردا
            for offset in (-1, 0, 1):
                day = (now.date() + timedelta(days=offset)).isoformat()

                try:
                    response = requests.get(
                        f"https://sportapi.ai/api/fixtures/date/{day}",
                        headers=headers,
                        timeout=15
                    )
                    response.raise_for_status()
                    payload = response.json()

                    if not payload.get("success"):
                        continue

                    for game in payload.get("data", []):
                        if not isinstance(game, dict):
                            continue

                        league = game.get("league") or {}
                        league_id = (
                            game.get("league_id")
                            or game.get("competition_id")
                            or (
                                league.get("id")
                                if isinstance(league, dict) else None
                            )
                        )

                        league_name = str(
                            game.get("league_name")
                            or (
                                league.get("name", "")
                                if isinstance(league, dict) else league
                            )
                        )

                        is_asian = False
                        try:
                            is_asian = int(league_id) in asian_ids
                        except (TypeError, ValueError):
                            pass

                        if not is_asian:
                            name_lower = league_name.lower()
                            is_asian = (
                                "afc" in name_lower
                                or "asian" in name_lower
                            )

                        if not is_asian:
                            continue

                        home = str(game.get("home_team") or "نامشخص")
                        away = str(game.get("away_team") or "نامشخص")
                        kickoff = (
                            game.get("kickoff_utc")
                            or game.get("datetime")
                            or "زمان نامشخص"
                        )

                        home_score = game.get("home_score")
                        away_score = game.get("away_score")
                        score = (
                            f"{home_score} - {away_score}"
                            if home_score is not None and away_score is not None
                            else "ثبت نشده"
                        )

                        status = str(game.get("status") or "نامشخص")
                        minute = game.get("minute")

                        line = (
                            f"{kickoff} | {league_name} | "
                            f"{home} - {away} | نتیجه: {score} | "
                            f"وضعیت: {status} | دقیقه: "
                            f"{minute if minute is not None else '-'}"
                        )

                        key = str(
                            game.get("id")
                            or f"{home}|{away}|{kickoff}"
                        )
                        games_found[key] = line

                except Exception as e:
                    print(
                        "AI SportAPI daily fixture error:",
                        day, str(e), flush=True
                    )

            # مسابقات آینده از مسیر اختصاصی هر دو لیگ آسیایی
            for league_id in asian_ids:
                try:
                    response = requests.get(
                        f"https://sportapi.ai/api/leagues/{league_id}",
                        headers=headers,
                        timeout=15
                    )
                    response.raise_for_status()
                    payload = response.json()

                    if not payload.get("success"):
                        continue

                    league_name = str(
                        payload.get("name")
                        or league_names[league_id]
                    )

                    for game in payload.get("upcoming_fixtures", []):
                        if not isinstance(game, dict):
                            continue

                        home = str(game.get("home_team") or "نامشخص")
                        away = str(game.get("away_team") or "نامشخص")
                        kickoff = (
                            game.get("kickoff_utc")
                            or game.get("datetime")
                            or "زمان نامشخص"
                        )

                        home_score = game.get("home_score")
                        away_score = game.get("away_score")
                        score = (
                            f"{home_score} - {away_score}"
                            if home_score is not None and away_score is not None
                            else "ثبت نشده"
                        )

                        status = str(
                            game.get("status") or "برنامه‌ریزی‌شده"
                        )
                        minute = game.get("minute")

                        line = (
                            f"{kickoff} | {league_name} | "
                            f"{home} - {away} | نتیجه: {score} | "
                            f"وضعیت: {status} | دقیقه: "
                            f"{minute if minute is not None else '-'}"
                        )

                        key = str(
                            game.get("id")
                            or f"{home}|{away}|{kickoff}"
                        )
                        games_found.setdefault(key, line)

                except Exception as e:
                    print(
                        "AI SportAPI league fixture error:",
                        league_id, str(e), flush=True
                    )

            if games_found:
                sections.append(
                    "مسابقات آسیایی از SportAPI "
                    "(دیروز، امروز، فردا و مسابقات آینده):\n"
                    + "\n".join(list(games_found.values())[:25])
                )
            else:
                sections.append(
                    "در بازه بررسی‌شده مسابقه آسیایی از SportAPI دریافت نشد."
                )

        except Exception as e:
            print("AI fixtures context error:", str(e), flush=True)

    # مسابقات لیگ برتر ایران از منبع Varzesh3
    try:
        url = (
            "https://web-api.varzesh3.ir/v2.0/football/"
            "leagues/6/seasons/903038/fixtures"
        )
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        data = response.json()

        jalali_today = jdatetime.date.fromgregorian(
            date=now.date()
        ).strftime("%Y/%m/%d")

        iran_games = []

        for item in data.get("items", []):
            for day in item.get("dates", []):
                if day.get("date") != jalali_today:
                    continue

                for game in day.get("matches", []):
                    host = game.get("host") or {}
                    guest = game.get("guest") or {}

                    iran_games.append(
                        f"{host.get('name', 'نامشخص')} - "
                        f"{guest.get('name', 'نامشخص')} | "
                        f"ساعت: {game.get('time', 'نامشخص')} | "
                        f"تاریخ: {jalali_today}"
                    )

        if iran_games:
            sections.append(
                "مسابقات امروز لیگ برتر ایران از Varzesh3:\n" +
                "\n".join(iran_games[:20])
            )
    except Exception as e:
        print("AI Iran fixtures context error:", str(e), flush=True)

    # جدول لیگ از کش خود ربات
    try:
        standings = get_standings_cache()
        if not standings:
            standings = fetch_standings()
            save_standings_cache(standings)

        teams = standings.get("teams", [])
        teams = sorted(
            teams,
            key=lambda t: int(t.get("rank") or 999)
        )

        table_lines = []
        for t in teams[:18]:
            table_lines.append(
                f"{t.get('rank', '-')}. {t.get('name', 'نامشخص')} | "
                f"بازی: {t.get('played', 0)} | "
                f"برد: {t.get('wins', 0)} | "
                f"مساوی: {t.get('draws', 0)} | "
                f"باخت: {t.get('losses', 0)} | "
                f"امتیاز: {t.get('points', 0)}"
            )

        if table_lines:
            sections.append(
                "جدول لیگ برتر ایران از Varzesh3:\n" +
                "\n".join(table_lines)
            )
        updated_at = _sportlive_cache_timestamp("standings_cache")
        sections.append(
            "آخرین زمان ذخیره جدول لیگ: " + str(updated_at or "نامشخص")
        )
    except Exception as e:
        print("AI standings context error:", str(e), flush=True)

    # آمار بازیکنان از کش ربات
    try:
        stats = get_player_stats_cache()
        if not stats:
            stats = fetch_player_stats()
            save_player_stats_cache(stats)

        if isinstance(stats, list) and stats:
            stats_text = json.dumps(
                stats[:12],
                ensure_ascii=False
            )
            sections.append(
                "داده‌های آماری بازیکنان از Varzesh3:\n" +
                stats_text[:6000]
            )
            updated_at = _sportlive_cache_timestamp("player_stats_cache")
            sections.append(
                "آخرین زمان ذخیره آمار بازیکنان: " +
                str(updated_at or "نامشخص")
            )
    except Exception as e:
        print("AI player stats context error:", str(e), flush=True)

    # Query-aware player roster lookup from Varzesh3 team squads.
    roster_context = _sportlive_roster_context(user_text) if user_text else ""
    if roster_context:
        sections.append(roster_context)

    # Historical champions are kept separate from current standings.
    historical_context = _sportlive_historical_context(user_text) if user_text else ""
    if historical_context:
        sections.append(historical_context)

    if len(sections) == 1:
        sections.append("در این نوبت داده ورزشی دیگری دریافت نشد.")

    return "\n\n".join(sections)[:18000]



@bot.message_handler(func=lambda m: m.text == "🤖 دستیار هوشمند")
def start_ai_chat(message):
    user_id = message.from_user.id
    AI_CHAT_USERS.add(user_id)
    AI_CHAT_HISTORY[user_id] = []

    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row("🔙 بازگشت به منو")

    bot.send_message(
        message.chat.id,
        "🤖 به دستیار هوشمند SportLive خوش آمدی!\n\n"
        "هر سؤال فوتبالی داری بنویس.\n"
        "می‌توانی درباره تیم‌ها، بازیکنان، تاکتیک‌ها، "
        "تاریخ فوتبال و تحلیل مسابقات سؤال کنی.\n\n"
        "برای خروج، دکمه بازگشت به منو یا /cancel را بزن.",
        reply_markup=markup
    )


@bot.message_handler(
    func=lambda m: bool(m.text)
    and not m.text.startswith("/")
    and m.from_user.id in AI_CHAT_USERS
)
def groq_ai_chat(message):
    user_id = message.from_user.id
    user_text = message.text.strip()

    if user_text == "🔙 بازگشت به منو":
        AI_CHAT_USERS.discard(user_id)
        AI_CHAT_HISTORY.pop(user_id, None)
        main_menu(message.chat.id)
        return

    if not user_text:
        return

    api_key = os.getenv("GROQ_API_KEY", "").strip()

    if not api_key:
        bot.send_message(
            message.chat.id,
            "⚠️ کلید اتصال دستیار هوشمند در تنظیمات ربات پیدا نشد."
        )
        return

    history = AI_CHAT_HISTORY.get(user_id, [])

    live_context = _sportlive_ai_context(user_id, user_text)

    messages = [
        {
            "role": "system",
            "content": (
                "تو دستیار تخصصی فوتبال ربات SportLive هستی و فارسی روان صحبت می‌کنی. "
                "اطلاعات ورزشی و داده‌های زنده‌ای که در پیام سیستم بعدی می‌بینی "
                "از منابع خود ربات دریافت شده‌اند. "
                "برای پاسخ درباره نتایج، مسابقات، جدول، آمار و اخبار، "
                "اولویت مطلق با همین داده‌هاست. "
                "هرگز نتیجه، خبر، نام بازیکن، تاریخ یا آماری را جعل نکن. "
                "اگر اطلاعات لازم در داده‌ها نیست یا منبع خطا داده، "
                "شفاف بگو که اطلاعات در دسترس نیست. "
                "تاریخ خبر را در صورت وجود ذکر کن و خبر قدیمی را خبر امروز معرفی نکن. "
                "بین مسابقه برنامه‌ریزی‌شده و مسابقه زنده تفاوت بگذار. "
                "اگر سؤال تحلیلی است، داده واقعی را از تحلیل و پیش‌بینی خودت جدا کن. "
                "پیش‌بینی را به‌عنوان نتیجه قطعی بیان نکن. "
                "زمان آخرین به‌روزرسانی جدول و آمار را بررسی کن؛ "
                "اگر زمان نامشخص یا قدیمی است، اطلاعات را لحظه‌ای معرفی نکن. "
                "برای سؤال اینکه بازیکن عضو کدام تیم است، فقط از بخش تطبیق مستقیم "
                "ترکیب‌های Varzesh3 استفاده کن؛ اگر تطبیق پیدا نشد، عدم دسترسی را بگو. "
                "برای قهرمانان تاریخی لیگ برتر ایران فقط از آرشیو فصل‌های ارائه‌شده "
                "در زمینه استفاده کن؛ سال تقویمی را با فصل میلادی اشتباه نگیر و "
                "قهرمان یک لیگ را به لیگ دیگر تعمیم نده."
            )
        },
        {
            "role": "system",
            "content": "اطلاعات به‌روز SportLive:\n" + live_context
        }
    ]

    messages.extend(history)
    messages.append({"role": "user", "content": user_text})

    try:
        try:
            bot.send_chat_action(message.chat.id, "typing")
        except Exception:
            pass

        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json"
            },
            json={
                "model": GROQ_MODEL,
                "messages": messages,
                "temperature": 0.4,
                "max_tokens": 500
            },
            timeout=35
        )

        if response.status_code != 200:
            print(
                "Groq API error:",
                response.status_code,
                response.text[:500],
                flush=True
            )

            if response.status_code == 429:
                error_text = "⏳ محدودیت درخواست سرویس هوش مصنوعی فعال شده؛ کمی بعد دوباره امتحان کن."
            else:
                error_text = "⚠️ دستیار هوشمند فعلاً نتوانست پاسخ بدهد. لطفاً کمی بعد تلاش کن."

            bot.send_message(message.chat.id, error_text)
            return

        data = response.json()
        answer = data["choices"][0]["message"]["content"].strip()

        if not answer:
            bot.send_message(message.chat.id, "پاسخی دریافت نشد؛ دوباره سؤال کن.")
            return

        history.extend([
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": answer}
        ])

        AI_CHAT_HISTORY[user_id] = history[-10:]

        bot.send_message(message.chat.id, answer)

    except requests.Timeout:
        bot.send_message(
            message.chat.id,
            "⏳ پاسخ‌گویی بیش از حد طول کشید. دوباره امتحان کن."
        )

    except Exception as exc:
        print("Groq assistant error:", str(exc), flush=True)
        bot.send_message(
            message.chat.id,
            "⚠️ در ارتباط با دستیار هوشمند مشکلی پیش آمد."
        )

# === END SPORTLIVE GROQ AI ASSISTANT ===


@bot.message_handler(func=lambda m: bool(m.text))
def unknown(message):
    main_menu(message.chat.id)


init_db()

try:
    bot.set_my_commands([
        types.BotCommand("start", "شروع و منوی اصلی"),
        types.BotCommand("admin", "پنل مدیریت (مدیر)"),
        types.BotCommand("stats", "آمار ربات (مدیر)"),
        types.BotCommand("cancel", "لغو عملیات جاری"),
        types.BotCommand("myid", "نمایش شناسه عددی من"),
    ])
except Exception as command_error:
    print("Bot command menu setup warning:", command_error, flush=True)

# === SPORTLIVE MINI APP LIVE API ===
# Stream URLs are supplied only by the operator through LIVE_STREAMS_JSON.
# JSON format: {"provider_fixture_id":"https://approved-host/path/master.m3u8"}
# Optional host allowlist: LIVE_STREAM_ALLOWED_HOSTS=stream.example.com,cdn.example.com
import http.server as _sl_http_server
import urllib.parse as _sl_urlparse
import hashlib as _sl_api_hashlib

_SL_API_LIVE_STATUSES = {
    "1H", "2H", "HT", "ET", "LIVE", "IN PLAY", "INPLAY", "BREAK",
    "EXTRA TIME", "FIRST HALF", "SECOND HALF", "HALF TIME"
}
_SL_API_FINISHED_STATUSES = {
    "FT", "AET", "FINISHED", "FULL TIME", "FULL-TIME", "COMPLETED",
    "ENDED", "CANCELLED", "POSTPONED", "SCHEDULED", "NS", "NOT STARTED"
}
_SL_API_CACHE = {"at": 0.0, "payload": None}
_SL_API_CACHE_LOCK = threading.Lock()
_SL_API_FETCH_LOCK = threading.Lock()

def _sl_stream_registry():
    raw = os.getenv("LIVE_STREAMS_JSON", "{}").strip() or "{}"
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return {}
    except Exception as exc:
        print("LIVE_STREAMS_JSON parse error:", str(exc), flush=True)
        return {}
    allowed = {x.strip().lower() for x in os.getenv("LIVE_STREAM_ALLOWED_HOSTS", "").split(",") if x.strip()}
    registry = {}
    for key, value in data.items():
        try:
            parsed = _sl_urlparse.urlparse(str(value).strip())
            host = (parsed.hostname or "").lower()
            if parsed.scheme != "https" or not host:
                continue
            # Require explicit host allowlisting; avoids accidentally exposing arbitrary URLs.
            if not allowed or not any(host == item or host.endswith("." + item) for item in allowed):
                continue
            registry[str(key)] = parsed.geturl()
        except Exception:
            continue
    return registry

def _sl_fetch_live_payload():
    # Serialize cache misses so simultaneous Mini App polls do not duplicate API calls.
    with _SL_API_FETCH_LOCK:
        return _sl_fetch_live_payload_unlocked()

def _sl_fetch_live_payload_unlocked():
    now_mono = time.monotonic()
    with _SL_API_CACHE_LOCK:
        cached = _SL_API_CACHE.get("payload")
        if cached is not None and now_mono - _SL_API_CACHE["at"] < 20:
            return cached
    if not SPORTAPI_KEY:
        payload = {"games": [], "updated_at": datetime.utcnow().isoformat() + "Z", "warning": "SPORTAPI_KEY is not configured"}
        with _SL_API_CACHE_LOCK:
            _SL_API_CACHE.update(at=now_mono, payload=payload)
        return payload

    now_utc = _sl_datetime.datetime.now(_sl_datetime.timezone.utc)
    headers = {"X-Api-Key": SPORTAPI_KEY}
    live_games = {}
    for offset in (-1, 0, 1):
        day = (now_utc + _sl_datetime.timedelta(days=offset)).date().isoformat()
        try:
            response = _ORIGINAL_REQUESTS_GET(
                f"https://sportapi.ai/api/fixtures/date/{day}",
                headers=headers, timeout=12
            )
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict) or not result.get("success"):
                continue
            rows = result.get("data", [])
            if not isinstance(rows, list):
                continue
            for game in rows:
                if not isinstance(game, dict):
                    continue
                status = " ".join(str(game.get("status", "")).strip().upper().replace("_", " ").split())
                if status not in _SL_API_LIVE_STATUSES:
                    continue
                provider_id = game.get("id")
                if provider_id is None:
                    raw_key = "|".join(str(game.get(k, "")) for k in ("home_team", "away_team", "kickoff_utc", "league_name"))
                    game_id = "fixture_" + _sl_api_hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:20]
                else:
                    game_id = str(provider_id)
                live_games[game_id] = {
                    "id": game_id,
                    "home_team": str(game.get("home_team") or "نامشخص"),
                    "away_team": str(game.get("away_team") or "نامشخص"),
                    "home_score": game.get("home_score"),
                    "away_score": game.get("away_score"),
                    "minute": game.get("minute"),
                    "status": status,
                    "league_name": str(game.get("league_name") or ((game.get("league") or {}).get("name") if isinstance(game.get("league"), dict) else game.get("league")) or "مسابقات فوتبال"),
                    "kickoff_utc": game.get("kickoff_utc"),
                }
        except Exception as exc:
            print("MiniApp live fixtures fetch error:", day, str(exc), flush=True)

    registry = _sl_stream_registry()
    games = list(live_games.values())
    for game in games:
        game["stream_url"] = registry.get(str(game["id"]))
    games.sort(key=lambda g: (g.get("league_name", ""), g.get("home_team", "")))
    payload = {
        "games": games,
        "updated_at": _sl_datetime.datetime.now(_sl_datetime.timezone.utc).isoformat(),
        "count": len(games),
        "stream_sources_configured": sum(1 for g in games if g.get("stream_url")),
    }
    with _SL_API_CACHE_LOCK:
        _SL_API_CACHE.update(at=time.monotonic(), payload=payload)
    return payload

class _SportLiveMiniAppHandler(_sl_http_server.BaseHTTPRequestHandler):
    server_version = "SportLiveMiniApp/1.0"
    def log_message(self, fmt, *args):
        print("MiniApp API:", fmt % args, flush=True)

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        origin = self.headers.get("Origin", "").rstrip("/")
        if LIVE_API_CORS_ORIGIN and origin == LIVE_API_CORS_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", LIVE_API_CORS_ORIGIN)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "").rstrip("/")
        self.send_response(204)
        if LIVE_API_CORS_ORIGIN and origin == LIVE_API_CORS_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", LIVE_API_CORS_ORIGIN)
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Accept, Content-Type")
            self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_miniapp_html(self):
        candidates = (
            os.path.join(BASE_DIR, "index.html"),
            os.path.join(BASE_DIR, "miniapp", "index.html"),
        )
        html_path = next((candidate for candidate in candidates if os.path.isfile(candidate)), None)
        if not html_path:
            self._send_json(404, {"error": "miniapp_html_not_found"})
            return
        try:
            with open(html_path, "rb") as file:
                body = file.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        except OSError as exc:
            print("MiniApp HTML read error:", str(exc), flush=True)
            self._send_json(500, {"error": "miniapp_html_read_failed"})

    def do_GET(self):
        path = _sl_urlparse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send_miniapp_html()
        elif path == "/health":
            self._send_json(200, {"ok": True, "service": "sportlive-miniapp-api"})
        elif path == "/api/live":
            self._send_json(200, _sl_fetch_live_payload())
        else:
            self._send_json(404, {"error": "not_found"})


def _sl_start_miniapp_api():
    try:
        server = _sl_http_server.ThreadingHTTPServer(("0.0.0.0", LIVE_API_PORT), _SportLiveMiniAppHandler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True, name="SportLiveMiniAppAPI").start()
        print(f"SportLive MiniApp API listening on 127.0.0.1:{LIVE_API_PORT}", flush=True)
    except OSError as exc:
        print("SportLive MiniApp API could not start:", str(exc), flush=True)

_sl_start_miniapp_api()
# === END SPORTLIVE MINI APP LIVE API ===


print("SportLive is running!", flush=True)
print(f"Admin accounts configured: {len(ADMIN_IDS)}", flush=True)
if not ADMIN_IDS:
    print("WARNING: ADMIN_IDS is empty; VIP approvals and admin tools are unavailable.", flush=True)


threading.Thread(
    target=automatic_standings_updater,
    daemon=True
).start()


threading.Thread(
    target=automatic_player_stats_updater,
    daemon=True
).start()



# === SPORTLIVE AUTO MATCH NOTIFICATIONS ===
import hashlib as _sl_hashlib

_SL_TEAM_ALIASES = {
    "استقلال": ["esteghlal"],
    "پرسپولیس": ["persepolis"],
    "سپاهان": ["sepahan"],
    "تراکتور": ["tractor", "teraktor"],
    "فولاد": ["foolad"],
    "گل گهر": ["gol gohar"],
    "ذوب آهن": ["zob ahan", "zobahan"],
    "ملوان": ["malavan"],
    "چادرملو اردکان": ["chadormalou", "chadormalu"],
    "فجر سپاسی": ["fajr sepasi"],
    "خیبر خرم آباد": ["kheybar"],
    "آلومینیوم اراک": ["aluminium arak"],
    "پیکان": ["peykan", "paykan"],
    "استقلال خوزستان": ["esteghlal khuzestan"],
    "نساجی مازندران": ["nassaji"],
    "شمس آذر قزوین": ["shams azar"],
    "مس شهر بابک": ["mes shahr babak"],
    "صنعت نفت آبادان": ["sanat naft"],
}

_SL_LIVE = {
    "1H", "2H", "HT", "LIVE", "IN PLAY", "INPLAY", "BREAK",
    "ET", "EXTRA TIME", "PEN"
}
_SL_FINISHED = {
    "FT", "AET", "PEN", "FINISHED", "FULL TIME", "FULL-TIME",
    "COMPLETED", "ENDED"
}

def _sl_db():
    c = sqlite3.connect(os.path.join(BASE_DIR, "sportlive.db"), timeout=20)
    c.execute("""
        CREATE TABLE IF NOT EXISTS match_notification_log(
            match_key TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            sent_at TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(match_key, user_id, event_type)
        )
    """)
    c.commit()
    return c

def _sl_key(game):
    provider_id = game.get("id")
    if provider_id is not None:
        return "sportapi_" + str(provider_id)
    raw = "|".join(str(game.get(k, "")) for k in (
        "home_team", "away_team", "kickoff_utc", "datetime", "league_name"))
    return _sl_hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

def _sl_dt(game):
    raw = game.get("kickoff_utc") or game.get("datetime") or ""
    if not raw:
        return None
    try:
        dt = _sl_datetime.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_sl_datetime.timezone.utc)
        return dt.astimezone(_sl_datetime.timezone.utc)
    except Exception:
        return None

def _sl_team_match(user_team, home, away):
    aliases = _SL_TEAM_ALIASES.get(user_team, [user_team.lower()])
    h = str(home or "").strip().lower()
    a = str(away or "").strip().lower()
    return any(alias in h or alias in a for alias in aliases)

def _sl_sent(key, uid, kind):
    c = _sl_db()
    try:
        return c.execute(
            "SELECT 1 FROM match_notification_log WHERE match_key=? AND user_id=? AND event_type=?",
            (key, uid, kind)
        ).fetchone() is not None
    finally:
        c.close()

def _sl_mark(key, uid, kind):
    c = _sl_db()
    try:
        c.execute(
            "INSERT OR IGNORE INTO match_notification_log(match_key,user_id,event_type) VALUES(?,?,?)",
            (key, uid, kind)
        )
        c.commit()
    finally:
        c.close()

def _sl_score(game):
    hs = game.get("home_score")
    aw = game.get("away_score")
    if hs is None or aw is None:
        return "نتیجه در منبع هنوز ثبت نشده"
    return f"{hs} - {aw}"

def _sl_send(uid, key, kind, message):
    if _sl_sent(key, uid, kind):
        return
    markup = None
    if WEBAPP_URL.startswith("https://"):
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(types.InlineKeyboardButton(
            "🔴 باز کردن پخش زنده داخل SportLive",
            web_app=types.WebAppInfo(url=WEBAPP_URL)
        ))
    try:
        bot.send_message(uid, message, reply_markup=markup,
                       disable_web_page_preview=True)
        _sl_mark(key, uid, kind)
    except Exception as e:
        print("Match notification send error:", uid, str(e), flush=True)

def _sl_process_game(game):
    try:
        home = game.get("home_team", "تیم میزبان")
        away = game.get("away_team", "تیم مهمان")
        kickoff = _sl_dt(game)
        if kickoff is None:
            return

        key = _sl_key(game)
        now = _sl_datetime.datetime.now(_sl_datetime.timezone.utc)
        status = str(game.get("status", "")).strip().upper()
        league = game.get("league_name", "مسابقات فوتبال")
        match_title = f"⚽ {home} - {away}"
        kickoff_text = kickoff.astimezone().strftime("%Y/%m/%d  %H:%M")

        # Matches within the next 12 hours: one catch-up reminder if not sent.
        if now < kickoff and (kickoff - now).total_seconds() <= 12 * 3600:
            message = (
                f"🔔 یادآوری مسابقه تیم محبوبت\n\n"
                f"🏆 {league}\n{match_title}\n"
                f"📅 {kickoff_text}\n\n"
                f"⏳ بازی در ۱۲ ساعت آینده برگزار می‌شود."
            )

        else:
            message = None

        # Send only to users who selected one of the playing teams.
        c = sqlite3.connect(os.path.join(BASE_DIR, "sportlive.db"), timeout=20)
        try:
            users = c.execute(
                "SELECT user_id, team FROM users WHERE team IS NOT NULL AND team != ''"
            ).fetchall()
        finally:
            c.close()

        for uid, user_team in users:
            if not _sl_team_match(user_team, home, away):
                continue

            if message:
                _sl_send(uid, key, "reminder12h", message)

            # Start notice: only when provider marks match live.
            if status in _SL_LIVE:
                start_msg = (
                    f"🔴 مسابقه شروع شد!\n\n"
                    f"🏆 {league}\n{match_title}\n"
                    f"📊 نتیجه فعلی: {_sl_score(game)}\n"
                    f"📣 وضعیت: {status}"
                )
                _sl_send(uid, key, "kickoff", start_msg)

            # Final result notification, once per user/match.
            if status in _SL_FINISHED:
                final_msg = (
                    f"🏁 مسابقه به پایان رسید\n\n"
                    f"🏆 {league}\n{match_title}\n"
                    f"🥅 نتیجه نهایی: {_sl_score(game)}\n\n"
                    f"گزارش تکمیلی مسابقه در صورت انتشار اطلاعات از منبع، "
                    f"قابل اضافه شدن است."
                )
                _sl_send(uid, key, "final", final_msg)

    except Exception as e:
        print("Auto match notification processing error:", str(e), flush=True)

def automatic_match_notifications():
    print("Auto match notifications worker started.", flush=True)
    while True:
        try:
            api_key = os.getenv("SPORTAPI_KEY", "").strip()
            if not api_key:
                print("SPORTAPI_KEY missing; match notifications paused.", flush=True)
            else:
                now = _sl_datetime.datetime.now(_sl_datetime.timezone.utc)
                headers = {"X-Api-Key": api_key}
                # Check today and the next two days for match notifications.
                for offset in range(3):
                    day = (now + _sl_datetime.timedelta(days=offset)).strftime("%Y-%m-%d")
                    url = f"https://sportapi.ai/api/fixtures/date/{day}"
                    try:
                        response = _ORIGINAL_REQUESTS_GET(url, headers=headers, timeout=20)
                        if not response.ok:
                            continue
                        payload = response.json()
                        if not payload.get("success"):
                            continue
                        for game in payload.get("data", []):
                            _sl_process_game(game)
                    except Exception as e:
                        print("Fixtures fetch error:", day, str(e), flush=True)
        except Exception as e:
            print("Auto notifications worker error:", str(e), flush=True)
        time.sleep(300)

# === END SPORTLIVE AUTO MATCH NOTIFICATIONS ===


threading.Thread(
    target=automatic_match_notifications,
    daemon=True,
    name="SportLiveMatchNotifications"
).start()

print("Match notification system started.", flush=True)

bot.infinity_polling(skip_pending=True)
