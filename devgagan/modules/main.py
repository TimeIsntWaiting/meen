# ---------------------------------------------------
# File Name: main.py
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
# More readable 
# ---------------------------------------------------

import logging
import time
import random
import string
import asyncio
from pyrogram import filters
from devgagan import app
from config import FREEMIUM_LIMIT, PREMIUM_LIMIT, OWNER_ID
from devgagan.core.get_func import get_msg
from devgagan.core import td_download as td
from devgagan.core.func import *
from devgagan.core.mongo import db
from pyrogram.errors import FloodWait, ListenerTimeout, RPCError
from contextlib import suppress
from collections import Counter
from datetime import datetime, timedelta
import subprocess
from devgagan.modules.shrink import is_user_verified
async def generate_random_name(length=8):
    return ''.join(random.choices(string.ascii_lowercase, k=length))



users_loop = {}
interval_set = {}


async def process_and_upload_link(logged_in, user_id, msg, link, offset):
    try:
        return await get_msg(logged_in, user_id, msg.id, link, offset, msg)
    finally:
        with suppress(RPCError):
            await msg.delete()


# Function to check if the user can proceed
async def check_interval(user_id, freecheck):
    if freecheck != 1 or await is_user_verified(user_id):  # Premium or owner users can always proceed
        return True, None

    now = datetime.now()

    # Check if the user is on cooldown
    if user_id in interval_set:
        cooldown_end = interval_set[user_id]
        if now < cooldown_end:
            remaining_time = (cooldown_end - now).seconds
            return False, f"Please wait {remaining_time} seconds(s) before sending another link. Alternatively, purchase premium for instant access.\n\n> Hey 👋 You can use /token to use the bot free for 3 hours without any time limit."
        else:
            del interval_set[user_id]  # Cooldown expired, remove user from interval set

    return True, None

async def set_interval(user_id, interval_minutes=45):
    now = datetime.now()
    # Set the cooldown interval for the user
    interval_set[user_id] = now + timedelta(seconds=interval_minutes)
    

@app.on_message(
    filters.regex(r'https?://(?:www\.)?t\.me/[^\s]+|tg://openmessage\?(?:user_id|chat_id)=-?\w+&message_id=\d+')
    & filters.private
)
async def single_link(_, message):
    user_id = message.chat.id

    if user_id in users_loop:
        return await message.reply("A request is already running. Use /cancel to stop a batch.")

    # Check freemium limits
    freecheck = await chk_user(message, user_id)
    if freecheck == 1 and FREEMIUM_LIMIT == 0 and user_id not in OWNER_ID and not await is_user_verified(user_id):
        await message.reply("Freemium service is currently not available. Upgrade to premium for access.")
        return

    # Check cooldown
    can_proceed, response_message = await check_interval(user_id, freecheck)
    if not can_proceed:
        await message.reply(response_message)
        return

    if user_id in users_loop:
        return
    users_loop[user_id] = "single"
    try:
        text = message.text or message.caption or ""
        link = message.matches[0].group(0) if message.matches else text.strip()
        logged_in = await has_td_session(user_id)
        if 't.me/+' in link:
            if not logged_in:
                return await message.reply("Please /login first.")
            async with td.account(user_id) as account:
                await account.call("joinChatByInviteLink", invite_link=link)
            return await message.reply("Successfully joined the Channel")
        if not logged_in and "t.me/b/" in link:
            return await message.reply("Please /login first.")
        msg = await message.reply("Processing...")
        outcome = await process_and_upload_link(logged_in, user_id, msg, link, 0)
        if outcome == "sent":
            await set_interval(user_id, interval_minutes=45)
    except td.FloodLimit as exc:
        await message.reply(str(exc))
    except td.LoginRequired:
        await message.reply("Your download session is unavailable. Please /login again.")
    except FloodWait as fw:
        await message.reply(f"Telegram rate limit. Try again after {fw.value} seconds.")
    except Exception:
        logging.exception("Single request failed")
        await message.reply("Request failed. Check the link and source access.")
    finally:
        users_loop.pop(user_id, None)


async def has_td_session(user_id):
    data = await db.get_data(user_id)
    return bool(data and data.get("session") == "tdlib" and td.user_path(user_id).is_dir())


@app.on_message(filters.command("batch") & filters.private)
async def batch_link(_, message):
    user_id = message.chat.id
    if user_id in users_loop:
        return await message.reply("A request is already running.")
    users_loop[user_id] = "batch"
    try:
        await run_batch(message, user_id)
    except ListenerTimeout:
        await message.reply("Batch input timed out. Send /batch to restart.")
    except td.FloodLimit as exc:
        await message.reply(str(exc))
    except FloodWait as exc:
        await message.reply(f"Batch stopped. Telegram requested a wait of {exc.value} seconds.")
    except Exception:
        logging.exception("Batch failed")
        await message.reply("Batch stopped. Check the last progress update.")
    finally:
        users_loop.pop(user_id, None)


async def run_batch(message, user_id):
    freecheck = await chk_user(message, user_id)
    if freecheck == 1 and FREEMIUM_LIMIT == 0 and user_id not in OWNER_ID and not await is_user_verified(user_id):
        await message.reply("Freemium service is currently not available. Upgrade to premium for access.")
        return

    max_batch_size = FREEMIUM_LIMIT if freecheck == 1 else PREMIUM_LIMIT

    # Start link input
    for attempt in range(3):
        start = await app.ask(message.chat.id, "Please send the start link.\n\n> Maximum tries 3", timeout=120)
        start_id = (start.text or start.caption or "").strip() if start else ""
        if start_id == "/cancel" or users_loop.get(user_id) != "batch":
            return await message.reply("Batch cancelled.")
        try:
            peer, cs, story = td.parse_link(start_id, None)
            if cs > 0:
                break
        except (IndexError, KeyError, ValueError):
            pass
        await app.send_message(message.chat.id, "Invalid link. Please send again ...")
    else:
        await app.send_message(message.chat.id, "Maximum attempts exceeded. Try later.")
        return

    # Number of messages input
    for attempt in range(3):
        num_messages = await app.ask(message.chat.id, f"How many messages do you want to process?\n> Max limit {max_batch_size}", timeout=120)
        count = (num_messages.text or "").strip() if num_messages else ""
        if count == "/cancel" or users_loop.get(user_id) != "batch":
            return await message.reply("Batch cancelled.")
        try:
            cl = int(count)
            if 1 <= cl <= max_batch_size:
                break
            raise ValueError()
        except ValueError:
            await app.send_message(
                message.chat.id, 
                f"Invalid number. Please enter a number between 1 and {max_batch_size}."
            )
    else:
        await app.send_message(message.chat.id, "Maximum attempts exceeded. Try later.")
        return

    # Validate and interval check
    can_proceed, response_message = await check_interval(user_id, freecheck)
    if not can_proceed:
        await message.reply(response_message)
        return
        
    logged_in = await has_td_session(user_id)
    if not logged_in and (story or not isinstance(peer, str) or peer.lstrip("-").isdigit() or "t.me/b/" in start_id):
        return await message.reply("Please /login first.")

    progress = await app.send_message(user_id, f"Batch started. Processing 0/{cl}")
    with suppress(RPCError):
        await progress.pin(both_sides=True)

    counts = Counter()
    for offset in range(cl):
        if users_loop.get(user_id) != "batch":
            break
        msg = await app.send_message(user_id, "Processing...")
        try:
            result = await process_and_upload_link(logged_in, user_id, msg, start_id, offset)
        except td.FloodLimit as exc:
            await message.reply(str(exc))
            break
        except FloodWait as exc:
            await message.reply(f"Telegram requested a wait of {exc.value} seconds.")
            break
        counts["failed" if result == "stop" else result] += 1
        if result == "stop":
            break
        with suppress(RPCError):
            await progress.edit_text(f"Processing {offset + 1}/{cl} · Sent {counts['sent']}")
        if offset + 1 < cl and users_loop.get(user_id) == "batch":
            await asyncio.sleep(15)

    if counts["sent"]:
        await set_interval(user_id, interval_minutes=300)
    remaining = cl - sum(counts.values())
    title = "Batch stopped" if remaining else "Batch finished"
    summary = (f"{title}. Sent {counts['sent']} · Skipped {counts['skipped']} · "
               f"Failed {counts['failed']} · Remaining {remaining}")
    try:
        await progress.edit_text(summary)
    except RPCError:
        await message.reply(summary)


@app.on_message(filters.command("cancel"))
async def stop_batch(_, message):
    user_id = message.chat.id
    if users_loop.get(user_id) == "batch":
        users_loop[user_id] = "stopping"
        return await message.reply("Stopping the batch after the current item.")
    await message.reply("No active batch to cancel.")
