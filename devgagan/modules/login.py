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
import logging
import re
from contextlib import suppress
from types import SimpleNamespace

from pyrogram import filters
from pyrogram.errors import ListenerTimeout

from devgagan import app
from devgagan.core import td_download as td
from devgagan.core.mongo import db

log = logging.getLogger(__name__)


@app.on_message(filters.private & filters.command("logout"))
async def clear_db(client, message):
    user_id = message.from_user.id
    if td.user_lock(user_id).locked():
        return await message.reply("A login or download is in progress. Send /cancel first, then run /logout.")
    await db.remove_session(user_id)
    await message.reply("Logged out. Check Settings → Devices to revoke any remaining sessions.")


@app.on_message(filters.private & filters.command(["login", "session"]))
async def generate_session(client, message):
    user_id = message.from_user.id
    if td.user_lock(user_id).locked():
        return await message.reply("A login or download is already in progress.")

    prompted = False

    async def notify(text):
        await message.reply(text)

    async def ask_text(prompt, timeout=300, delete_reply=False):
        nonlocal prompted
        prompted = True
        reply = await client.ask(user_id, prompt, filters=filters.text, timeout=timeout)
        raw = (reply.text or "") if reply else ""
        if raw.strip().lower() == "/cancel":
            raise td.LoginCancelled("Login cancelled.")
        if delete_reply and reply is not None:
            delete = getattr(reply, "delete", None)
            if delete:
                with suppress(Exception):
                    await delete()
        return raw

    async def ask_phone():
        for _ in range(3):
            raw = await ask_text("Enter your phone number with country code.")
            phone = re.sub(r"[\s\-()]+", "", raw.strip())
            if re.fullmatch(r"\+\d{6,15}", phone):
                return phone
            await notify("Please include the country code (for example, +919876543210), or send /cancel.")
        raise td.LoginExpired("Invalid phone number. Please use /login again.")

    async def ask_code():
        for _ in range(3):
            raw = await ask_text("Enter your Telegram login code.", timeout=600)
            code = re.sub(r"[\s\-]+", "", raw.strip())
            if code.isdigit():
                return code
            await notify("Invalid login code. Please enter the numeric code, or send /cancel.")
        raise td.LoginExpired("Invalid login code. Please use /login again.")

    async def ask_password(hint=""):
        prompt = "Enter your two-step verification password."
        if hint:
            prompt = f"{prompt}\nHint: {hint}"
        for _ in range(3):
            raw = await ask_text(prompt, timeout=300, delete_reply=True)
            if raw:
                return raw
            await notify("Password cannot be empty. Please try again, or send /cancel.")
        raise td.LoginExpired("Password cannot be empty. Please use /login again.")

    auth = SimpleNamespace(phone=ask_phone, code=ask_code, password=ask_password, notify=notify)
    try:
        async with td.account(user_id, auth):
            pass
    except td.LoginCancelled:
        return await message.reply("Login cancelled.")
    except (td.LoginExpired, td.FloodLimit, td.LoginRequired) as exc:
        return await message.reply(str(exc))
    except (ListenerTimeout, asyncio.TimeoutError, TimeoutError):
        return await message.reply("Login timed out. Use /login to try again.")
    except Exception:
        log.warning("TDLib login failed for user %s", user_id)
        return await message.reply("Login failed. Use /login to try again.")
    if prompted:
        await message.reply("✅ Logged in successfully!")
    else:
        await message.reply("✅ Already logged in! Use /logout first to switch accounts.")
