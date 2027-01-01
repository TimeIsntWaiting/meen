"""Inline keyboard helpers with Telegram Bot API colored button support and Pyrogram fallback."""
import logging

import aiohttp

log = logging.getLogger(__name__)

VALID_STYLES = frozenset({"primary", "success", "danger"})


def btn(text, callback_data=None, url=None, style=None):
    data = {"text": text}
    if callback_data is not None:
        data["callback_data"] = callback_data
    elif url is not None:
        data["url"] = url
    if style in VALID_STYLES:
        data["style"] = style
    return data


def to_pyrogram_markup(rows):
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    keyboard = []
    for row in rows:
        buttons = []
        for item in row:
            kwargs = {}
            if "callback_data" in item:
                kwargs["callback_data"] = item["callback_data"]
            elif "url" in item:
                kwargs["url"] = item["url"]
            buttons.append(InlineKeyboardButton(item["text"], **kwargs))
        if buttons:
            keyboard.append(buttons)
    return InlineKeyboardMarkup(keyboard)


def _bot_api_url(method):
    from config import BOT_TOKEN
    if not BOT_TOKEN:
        return None
    return f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"


async def _call_bot_api(method, payload):
    url = _bot_api_url(method)
    if not url:
        return False, "missing_token"
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload) as resp:
                data = await resp.json(content_type=None)
                if resp.status == 200 and data.get("ok"):
                    return True, data.get("result")
                desc = str(data.get("description", "")) if isinstance(data, dict) else ""
                if "message is not modified" in desc.lower():
                    return True, "not_modified"
                log.warning("Bot API %s failed (%s)", method, desc or resp.status)
                return False, desc or str(resp.status)
    except Exception:
        log.warning("Bot API %s request unavailable, falling back to Pyrogram", method)
        return False, "request_error"


async def send_styled(client, chat_id, text, rows, reply_to_message_id=None, disable_web_page_preview=True):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": disable_web_page_preview,
        "reply_markup": {"inline_keyboard": rows},
    }
    if reply_to_message_id:
        payload["reply_to_message_id"] = reply_to_message_id
    ok, result = await _call_bot_api("sendMessage", payload)
    if ok:
        return result
    from pyrogram.enums import ParseMode
    return await client.send_message(
        chat_id,
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=to_pyrogram_markup(rows),
        reply_to_message_id=reply_to_message_id,
        disable_web_page_preview=disable_web_page_preview,
    )


async def edit_styled(client, chat_id, message_id, text, rows, disable_web_page_preview=True):
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": disable_web_page_preview,
        "reply_markup": {"inline_keyboard": rows},
    }
    ok, result = await _call_bot_api("editMessageText", payload)
    if ok:
        return result
    from pyrogram.enums import ParseMode
    from pyrogram.errors import MessageNotModified
    try:
        return await client.edit_message_text(
            chat_id,
            message_id,
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=to_pyrogram_markup(rows),
            disable_web_page_preview=disable_web_page_preview,
        )
    except MessageNotModified:
        return "not_modified"
