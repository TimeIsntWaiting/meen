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
import io
import qrcode
from devgagan.core.mongo import db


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

    try:
        async with td.account(user_id, show_qr):
            pass
    except PermissionError:
        return await message.reply("Telegram requires two-step verification. This bot cannot "
                                   "accept passwords. Keep two-step verification enabled.")
    except Exception:
        return await message.reply("Login stopped. Use /login later with your own account.")
    finally:
        if qr:
            with suppress(Exception):
                await qr.delete()
    await message.reply("✅ Logged in successfully!")
