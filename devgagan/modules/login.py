# ---------------------------------------------------
# File Name: login.py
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
import io
import qrcode
import secrets
from contextlib import suppress
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from pyrogram import filters

from devgagan import app
from devgagan.core import td_download as td
from devgagan.core.mongo import db


# Only the account that scanned the QR can approve this exact pairing.
_pending = {}


@app.on_message(filters.private & filters.command("approve"))
async def approve_account(client, message):
    request = _pending.get(message.from_user.id)
    if not request:
        return await message.reply("No pending link for this account.")
    owner, token, _ = request
    await message.reply(
        f"Allow Telegram user {owner} to read and download from this account, "
        "including private chats and Saved Messages? Files are copied to LOG_GROUP. "
        "Only approve if you control both accounts. Revoke access in Settings → Devices.",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("Approve", callback_data="link_yes_" + token),
            InlineKeyboardButton("Reject", callback_data="link_no_" + token),
        ]]))


@app.on_callback_query(filters.regex(r"^link_(yes|no)_"))
async def confirm_account(client, query):
    request = _pending.get(query.from_user.id)
    _, decision, token = query.data.split("_", 2)
    if not request or request[1] != token or request[2].done():
        return await query.answer("This request expired.")
    request[2].set_result(decision == "yes")
    await query.answer()
    await query.message.edit_text("Link approved." if decision == "yes" else "Link rejected.")


@app.on_message(filters.private & filters.command("logout"))
async def clear_db(client, message):
    user_id = message.from_user.id
    await db.remove_session(user_id)
    await message.reply("Logged out. Check Settings → Devices to revoke any remaining sessions.")


@app.on_message(filters.private & filters.command(["login", "session"]))
async def generate_session(client, message):
    user_id = message.from_user.id
    if td.user_lock(user_id).locked():
        return await message.reply("A login or download is already in progress.")

    qr = None

    async def show_qr(link):
        nonlocal qr
        if qr:
            await qr.delete()
        image = io.BytesIO()
        image.name = "login.png"
        qrcode.make(link).save(image, format="PNG")
        image.seek(0)
        qr = await client.send_photo(
            user_id, image, protect_content=True,
            caption="Only scan if you trust this bot with access to your Telegram account. "
                    "Downloads are copied to the log group. Open this code on another screen, "
                    "then use Telegram → Settings → Devices → Link Desktop Device. "
                    "Never send a password or login code here.")

    async def confirm(active):
        nonlocal qr
        if qr:
            with suppress(Exception):
                await qr.delete()
            qr = None
        if active in _pending:
            return False
        result = asyncio.get_running_loop().create_future()
        _pending[active] = (user_id, secrets.token_hex(12), result)
        try:
            await message.reply(
                f"Secondary account detected. Switch to the account that scanned the QR, "
                f"open this bot and send /approve within 2 minutes. Verify your main ID {user_id}.")
            return await asyncio.wait_for(result, 120)
        finally:
            _pending.pop(active, None)

    try:
        async with td.account(user_id, show_qr, confirm) as linked:
            account_id = linked.account_id
    except td.TwoStepRequired:
        return await message.reply("Telegram requires two-step verification. This bot cannot "
                                   "accept passwords. Keep two-step verification enabled.")
    except (PermissionError, asyncio.TimeoutError):
        return await message.reply("Login expired or was declined. No account was linked.")
    except Exception:
        return await message.reply("Login stopped. Use /login later with your own account.")
    finally:
        if qr:
            with suppress(Exception):
                await qr.delete()
    await message.reply(f"✅ Connected to account {account_id}. To switch, use /logout then /login.")
