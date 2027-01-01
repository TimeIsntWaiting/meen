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

from contextlib import suppress

from pyrogram import filters

from devgagan import app
from devgagan.core import td_download as td
from devgagan.core.func import subscribe
from devgagan.core.mongo import db


@app.on_message(filters.private & filters.command("logout"))
async def clear_db(client, message):
    user_id = message.from_user.id
    await db.remove_session(user_id)
    await message.reply("Logged out. Check Settings → Devices to revoke any remaining sessions.")


@app.on_message(filters.private & filters.command(["login", "session"]))
async def generate_session(client, message):
    if await subscribe(client, message) == 1:
        return
    user_id = message.from_user.id
    if td.user_lock(user_id).locked():
        return await message.reply("A login or download is already in progress.")

    async def prompt(text):
        reply = await client.ask(user_id, text + "\nUse /cancel to stop.",
                                 filters=filters.text & filters.private & filters.user(user_id),
                                 timeout=180)
        with suppress(Exception):
            await reply.delete()
        if reply.text in ("/cancel", "/logout"):
            raise ValueError("Cancelled")
        return reply.text

    await message.reply("This gives the bot access to your Telegram account. "
                        "Only continue if you trust the operator. Downloads are copied to the log group.")
    try:
        async with td.account(user_id, prompt):
            pass
    except Exception:
        return await message.reply("Login stopped. Check your details and try /login again.")
    await message.reply("✅ Logged in successfully!")
