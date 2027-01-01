# ---------------------------------------------------
# File Name: start.py
# Description: A Pyrogram bot for downloading files from Telegram channels or groups 
#              and uploading them back to Telegram.
# Author: Gagan
# GitHub: https://github.com/devgaganin/
# Telegram: https://t.me/team_spy_pro
# YouTube: https://youtube.com/@dev_gagan
# Created: 2025-01-11
# Last Modified: 2025-01-11
# Version: 2.0.5
# License: MIT License
# ---------------------------------------------------

import asyncio
from contextlib import suppress
import html
import sys
import time
from types import SimpleNamespace

from pyrogram import filters
from pyrogram.types import BotCommand

from config import OWNER_ID
from devgagan import app
from devgagan.core.func import *
from devgagan.core.progress import format_duration, humanbytes
from devgagan.core.ui import btn, edit_styled, send_styled

_bg_tasks = set()


def _spawn(coro):
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
    return task


def _bot_commands():
    return [
        BotCommand("start", "🚀 Start & control panel"),
        BotCommand("batch", "📦 Extract in bulk"),
        BotCommand("login", "🔑 Connect your account"),
        BotCommand("logout", "🚪 Disconnect your account"),
        BotCommand("token", "🎫 Get 3 hours free access"),
        BotCommand("adl", "🎵 Download audio from 30+ sites"),
        BotCommand("dl", "🎬 Download videos from 30+ sites"),
        BotCommand("freez", "🧊 Remove all expired users"),
        BotCommand("pay", "₹ Pay now to get subscription"),
        BotCommand("status", "⟳ Refresh payment status"),
        BotCommand("transfer", "💘 Gift premium to others"),
        BotCommand("myplan", "⌛ Get your plan details"),
        BotCommand("add", "➕ Add user to premium"),
        BotCommand("rem", "➖ Remove from premium"),
        BotCommand("session", "🧵 Connect your Telegram account"),
        BotCommand("settings", "⚙️ Personalize things"),
        BotCommand("stats", "📊 Get stats of the bot"),
        BotCommand("plan", "💎 Check our premium plans"),
        BotCommand("terms", "📜 Terms and conditions"),
        BotCommand("speedtest", "🚅 Speed of server"),
        BotCommand("lock", "🔒 Protect channel from extraction"),
        BotCommand("gcast", "⚡ Broadcast message to bot users"),
        BotCommand("help", "❓ Command guide"),
        BotCommand("cancel", "🛑 Cancel batch process"),
    ]


@app.on_message(filters.command("set"))
async def set(_, message):
    if message.from_user.id not in OWNER_ID:
        await message.reply("You are not authorized to use this command.")
        return

    await app.set_bot_commands(_bot_commands())
    await message.reply("✅ Commands configured successfully!")


async def _user_status(user_id):
    logged_in = False
    plan = "🆓 Free"
    task = "💤 Idle"

    with suppress(Exception):
        from devgagan.core import td_download as td
        from devgagan.core.mongo import db
        data = await db.get_data(user_id)
        logged_in = bool(data and data.get("session") == "tdlib" and td.user_path(user_id).is_dir())

    if user_id in OWNER_ID:
        plan = "👑 Owner"
    else:
        with suppress(Exception):
            from devgagan.core.mongo.plans_db import check_premium
            if await check_premium(user_id):
                plan = "💎 Premium"
            else:
                from devgagan.modules.shrink import is_user_verified
                if await is_user_verified(user_id):
                    plan = "🎫 Free Token (Active)"

    with suppress(Exception):
        from devgagan.modules import main as main_mod
        state = main_mod.users_loop.get(user_id)
        if state == "batch":
            task = "📦 Batch running"
        elif state == "stopping":
            task = "⏹ Stopping batch"
        elif state == "single":
            task = "📥 Downloading"

    return logged_in, plan, task


async def build_home_view(user_id, first_name=None):
    logged_in, plan, task = await _user_status(user_id)
    name = html.escape(first_name or "there")
    account_status = "🟢 Connected" if logged_in else "⚪ Not logged in"
    text = (
        f"👋 <b>Welcome, {name}!</b>\n\n"
        "Save restricted posts from public & private channels, groups, DMs, and Saved Messages — "
        "plus download media from YouTube, Instagram, and more.\n\n"
        "<b>Live Status</b>\n"
        f"• <b>Account:</b> {account_status}\n"
        f"• <b>Plan:</b> {plan}\n"
        f"• <b>Task:</b> {task}\n\n"
        "<i>Send any post link directly, or use the controls below.</i>"
    )
    auth_btn = (
        btn("🚪 Logout", callback_data="ui_logout", style="danger")
        if logged_in
        else btn("🔑 Login", callback_data="ui_login", style="success")
    )
    rows = [
        [auth_btn, btn("📦 Batch", callback_data="ui_batch", style="primary")],
        [btn("⚙️ Settings", callback_data="ui_settings", style="primary"),
         btn("📋 Commands", callback_data="ui_commands_0", style="primary")],
        [btn("💎 My Plan", callback_data="ui_plan"),
         btn("🎫 Free Token", callback_data="ui_token")],
    ]
    if "Batch" in task or "Stopping" in task:
        rows.append([
            btn("🛑 Cancel Batch", callback_data="ui_cancel", style="danger"),
            btn("🔄 Refresh", callback_data="ui_home", style="success"),
        ])
    else:
        rows.append([btn("🔄 Refresh Status", callback_data="ui_home", style="success")])
    if user_id in OWNER_ID:
        rows.append([btn("🛠 Owner Panel", callback_data="ui_owner", style="primary")])
    return text, rows


async def send_home(client, message):
    user = getattr(message, "from_user", None)
    user_id = message.chat.id
    first_name = getattr(user, "first_name", None)
    text, rows = await build_home_view(user_id, first_name)
    await send_styled(client, user_id, text, rows, reply_to_message_id=getattr(message, "id", None))


help_pages = [
    (
        "📝 <b>Bot Commands Overview (1/2)</b>\n\n"
        "1. <b>/login</b> — Connect your Telegram account (phone, code, optional 2FA)\n"
        "2. <b>/session</b> — Alias for /login\n"
        "3. <b>/logout</b> — Disconnect your Telegram account\n"
        "4. <b>/batch</b> — Extract multiple posts in sequence\n"
        "5. <b>/cancel</b> — Stop an active batch\n"
        "6. <b>/settings</b> — Upload method, target chat, rename tag, caption, thumbnail\n"
        "7. <b>/token</b> — Unlock 3 hours of free access\n"
        "8. <b>/dl link</b> / <b>/adl link</b> — Download video/audio from supported sites\n"
        "9. <b>/myplan</b> / <b>/plan</b> / <b>/terms</b> — Plan & terms details"
    ),
    (
        "📝 <b>Bot Commands Overview (2/2)</b>\n\n"
        "10. <b>/transfer userID</b> — Transfer premium (Premium users)\n"
        "11. <b>/stats</b> — Bot stats & uptime (Owner only)\n"
        "12. <b>/add userID duration</b> — Add premium (Owner only)\n"
        "13. <b>/rem userID</b> — Remove premium (Owner only)\n"
        "14. <b>/freez</b> — Clean expired premium users (Owner only)\n"
        "15. <b>/lock channelID</b> — Protect channel from extraction (Owner only)\n"
        "16. <b>/set</b> — Sync bot command menu (Owner only)\n"
        "17. <b>/gcast</b> — Broadcast to users (Owner only)\n\n"
        "<i>Powered by @shuklabots</i>"
    ),
]


def _help_rows(page_number):
    nav = []
    if page_number > 0:
        nav.append(btn("◀️ Previous", callback_data=f"ui_commands_{page_number - 1}", style="primary"))
    if page_number < len(help_pages) - 1:
        nav.append(btn("Next ▶️", callback_data=f"ui_commands_{page_number + 1}", style="primary"))
    rows = []
    if nav:
        rows.append(nav)
    rows.append([btn("🏠 Home", callback_data="ui_home", style="success")])
    return rows


def _plan_text():
    return (
        "<blockquote>💎 <b>Premium Plans</b></blockquote>\n\n"
        "• Starting from <b>$2 / 200 INR</b> (terms apply)\n"
        "• High batch limits & zero cooldown\n"
        "• Priority queue & 4GB upload support (when configured)\n\n"
        "Check /terms for full terms and conditions."
    )


def _terms_text():
    return (
        "<blockquote>📜 <b>Terms and Conditions</b></blockquote>\n\n"
        "• We are not responsible for user actions and do not promote copyrighted content.\n"
        "• Uptime, downtime, and plan validity are not guaranteed.\n"
        "• Authorization and banning of users remain at the bot owner's discretion."
    )


def _plan_rows():
    return [
        [btn("📜 Terms", callback_data="ui_terms", style="primary"),
         btn("💬 Contact", url="https://t.me/shuklaXDBot", style="success")],
        [btn("🏠 Home", callback_data="ui_home")],
    ]


def _terms_rows():
    return [
        [btn("💎 Plans", callback_data="ui_plan", style="primary"),
         btn("💬 Contact", url="https://t.me/shuklaXDBot", style="success")],
        [btn("🏠 Home", callback_data="ui_home")],
    ]


async def _owner_stats_text(client):
    import motor
    from devgagan.core import td_download as td
    from devgagan.core.mongo.plans_db import premium_users
    from devgagan.core.mongo.users_db import get_users
    from devgagan.modules import main as main_mod
    from devgagan.modules.stats import start_time as bot_start

    started = time.monotonic()
    users = 0
    premium = 0
    with suppress(Exception):
        users = len(await get_users())
    with suppress(Exception):
        premium = len(await premium_users())
    ping_ms = int(round((time.monotonic() - started) * 1000))
    uptime = format_duration(time.time() - bot_start)

    sys_lines = ""
    with suppress(Exception):
        import psutil
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        sys_lines = (
            f"• <b>CPU:</b> <code>{cpu:.1f}%</code>\n"
            f"• <b>RAM:</b> <code>{humanbytes(mem.used)} / {humanbytes(mem.total)} ({mem.percent:.0f}%)</code>\n"
            f"• <b>Disk:</b> <code>{humanbytes(disk.used)} / {humanbytes(disk.total)} ({disk.percent:.0f}%)</code>\n"
        )

    return (
        "📊 <b>Live Bot Stats</b>\n\n"
        f"• <b>Ping:</b> <code>{ping_ms} ms</code>\n"
        f"• <b>Uptime:</b> <code>{uptime}</code>\n"
        f"• <b>Users:</b> <code>{users}</code>  •  <b>Premium:</b> <code>{premium}</code>\n"
        f"• <b>Active Tasks:</b> <code>{len(main_mod.users_loop)}</code>  •  "
        f"<b>Active Logins:</b> <code>{len(td.authenticating)}</code>\n"
        f"{sys_lines}"
        f"• <b>Python:</b> <code>{sys.version.split()[0]}</code>  •  <b>Motor:</b> <code>{motor.version}</code>"
    )


def _owner_rows():
    return [
        [btn("📊 Live Stats", callback_data="ui_stats", style="primary"),
         btn("🔄 Sync Commands", callback_data="ui_setcmds", style="success")],
        [btn("🧊 Freeze Expired", callback_data="ui_freez", style="danger")],
        [btn("🏠 Home", callback_data="ui_home", style="primary")],
    ]


def _message_proxy(query):
    return SimpleNamespace(
        id=query.message.id,
        chat=query.message.chat,
        from_user=query.from_user,
        reply=query.message.reply,
        reply_text=query.message.reply_text,
        command=["ui"],
    )


@app.on_message(filters.command("help"))
async def help(client, message):
    await send_styled(client, message.chat.id, help_pages[0], _help_rows(0),
                      reply_to_message_id=getattr(message, "id", None))


@app.on_callback_query(filters.regex(r"^help_(prev|next)_(\d+)$"))
async def on_help_navigation(client, callback_query):
    action, page_str = callback_query.data.split("_")[1], callback_query.data.split("_")[2]
    page_number = int(page_str) + (-1 if action == "prev" else 1)
    page_number = max(0, min(len(help_pages) - 1, page_number))
    await edit_styled(client, callback_query.message.chat.id, callback_query.message.id,
                      help_pages[page_number], _help_rows(page_number))
    await callback_query.answer()


@app.on_message(filters.command("terms") & filters.private)
async def terms(client, message):
    await send_styled(client, message.chat.id, _terms_text(), _terms_rows(),
                      reply_to_message_id=getattr(message, "id", None))


@app.on_message(filters.command("plan") & filters.private)
async def plan(client, message):
    await send_styled(client, message.chat.id, _plan_text(), _plan_rows(),
                      reply_to_message_id=getattr(message, "id", None))


@app.on_callback_query(filters.regex("^(see_plan|see_terms)$"))
async def see_plan_or_terms(client, callback_query):
    if callback_query.data == "see_plan":
        await edit_styled(client, callback_query.message.chat.id, callback_query.message.id,
                          _plan_text(), _plan_rows())
    else:
        await edit_styled(client, callback_query.message.chat.id, callback_query.message.id,
                          _terms_text(), _terms_rows())
    await callback_query.answer()


@app.on_callback_query(filters.regex(r"^ui_"))
async def handle_ui_callback(client, query):
    data = query.data
    user = query.from_user
    user_id = user.id
    chat_id = query.message.chat.id
    msg_id = query.message.id

    if data == "ui_home":
        text, rows = await build_home_view(user_id, user.first_name)
        await edit_styled(client, chat_id, msg_id, text, rows)
        return await query.answer("Status refreshed")

    if data == "ui_login":
        from devgagan.modules.login import generate_session
        await query.answer("Starting login...")
        _spawn(generate_session(client, _message_proxy(query)))
        return

    if data == "ui_logout":
        from devgagan.core import td_download as td
        from devgagan.core.mongo import db
        if td.user_lock(user_id).locked():
            return await query.answer("Login or download active. Send /cancel first.", show_alert=True)
        await db.remove_session(user_id)
        text, rows = await build_home_view(user_id, user.first_name)
        await edit_styled(client, chat_id, msg_id, text, rows)
        return await query.answer("Logged out successfully")

    if data == "ui_batch":
        from devgagan.modules.main import batch_link
        await query.answer("Starting batch...")
        _spawn(batch_link(client, _message_proxy(query)))
        return

    if data == "ui_cancel":
        from devgagan.modules import main as main_mod
        if main_mod.users_loop.get(user_id) == "batch":
            main_mod.users_loop[user_id] = "stopping"
            text, rows = await build_home_view(user_id, user.first_name)
            await edit_styled(client, chat_id, msg_id, text, rows)
            return await query.answer("Stopping batch after current item")
        return await query.answer("No active batch to cancel")

    if data == "ui_settings":
        await query.answer()
        from devgagan.core.get_func import telegram_bot
        try:
            await telegram_bot.send_settings_panel(chat_id, user_id)
        except Exception:
            await query.message.reply("Send /settings to open your settings panel.")
        return

    if data.startswith("ui_commands_"):
        try:
            page = int(data.split("_")[-1])
        except ValueError:
            page = 0
        page = max(0, min(len(help_pages) - 1, page))
        await edit_styled(client, chat_id, msg_id, help_pages[page], _help_rows(page))
        return await query.answer()

    if data == "ui_plan":
        await edit_styled(client, chat_id, msg_id, _plan_text(), _plan_rows())
        return await query.answer()

    if data == "ui_terms":
        await edit_styled(client, chat_id, msg_id, _terms_text(), _terms_rows())
        return await query.answer()

    if data == "ui_token":
        from devgagan.modules.shrink import smart_handler
        await query.answer()
        _spawn(smart_handler(client, _message_proxy(query)))
        return

    # Owner-only actions
    if data in ("ui_owner", "ui_stats", "ui_setcmds", "ui_freez"):
        if user_id not in OWNER_ID:
            return await query.answer("Not authorized.", show_alert=True)
        if data == "ui_owner":
            text = (
                "🛠 <b>Owner Control Panel</b>\n\n"
                "Manage bot commands, live system stats, and expired premium plans."
            )
            await edit_styled(client, chat_id, msg_id, text, _owner_rows())
            return await query.answer()
        if data == "ui_stats":
            text = await _owner_stats_text(client)
            rows = [
                [btn("🔄 Refresh Stats", callback_data="ui_stats", style="success"),
                 btn("⬅ Owner Panel", callback_data="ui_owner", style="primary")],
                [btn("🏠 Home", callback_data="ui_home")],
            ]
            await edit_styled(client, chat_id, msg_id, text, rows)
            return await query.answer("Stats updated")
        if data == "ui_setcmds":
            await app.set_bot_commands(_bot_commands())
            return await query.answer("✅ Bot commands synced!", show_alert=True)
        if data == "ui_freez":
            from devgagan.modules.plans import premium_remover
            removed, remaining = await premium_remover()
            await query.message.reply(
                f"🧊 Freeze finished. Removed: {len(removed)} · Remaining: {len(remaining)}"
            )
            return await query.answer("Expired users cleaned")

    await query.answer()
 
 
