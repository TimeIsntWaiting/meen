"""Bot-only TDLib uploads. Do not retry a send with uncertain delivery."""
import asyncio
import logging
import tempfile
from contextlib import suppress
from pathlib import Path

from PIL import Image

import time

from . import progress as _progress
from . import td_download as td


def local(path):
    return {"@type": "inputFileLocal", "path": str(Path(path).resolve())}


def content(kind, path, metadata, caption, thumb):
    # TDLib 1.8.73 nests inputVideo etc. inside inputMessageVideo.
    name = "".join(part.title() for part in kind.split("_"))
    media = {"@type": "input" + name, kind: local(path)}
    fields = {"video": ("duration", "width", "height"), "animation": ("duration", "width", "height"),
              "audio": ("duration", "title", "performer"), "voice_note": ("duration", "waveform"),
              "video_note": ("duration", "length"), "sticker": ("width", "height")}
    for key in fields.get(kind, ()):
        if key in metadata:
            media[key] = metadata[key]
    if kind == "video":
        media["supports_streaming"] = metadata.get("supports_streaming", False)
    if thumb and kind not in ("photo", "voice_note"):
        key = "album_cover_thumbnail" if kind == "audio" else "thumbnail"
        media[key] = {"@type": "inputThumbnail", "thumbnail": local(thumb)}
    result = {"@type": "inputMessage" + name, kind: media}
    if kind not in ("sticker", "video_note"):
        result["caption"] = caption
    return result


async def deliver(bot, chat, payload, topic=None, path=None, status=None):
    # Subscribe before sendMessage. A fast completion can precede its reply.
    queue = asyncio.Queue()
    uploaded = 0
    absolute = str(Path(path).resolve()) if path else None

    def receive(update):
        nonlocal uploaded
        if update["@type"] == "updateFile":
            file = update["file"]
            if absolute and file["local"]["path"] == absolute:
                uploaded = file["remote"]["uploaded_size"]
        elif update["message"]["chat_id"] == chat:
            queue.put_nowait(update)

    options = {}
    if topic:
        options["topic_id"] = {"@type": "messageTopicForum", "forum_topic_id": topic}
    bot.send_updates.add(receive)
    progress_key = ("td_upload", chat, id(queue))
    started = time.time()
    try:
        pending = await bot.call("sendMessage", chat_id=chat, input_message_content=payload, **options)
        state = pending.get("sending_state")
        if not state:
            return pending
        if state["@type"] == "messageSendingStateFailed":
            failed(state)
        size = Path(path).stat().st_size if path else 0
        previous = 0
        while True:
            try:
                update = await asyncio.wait_for(queue.get(), 3)
            except asyncio.TimeoutError:
                if bot.closed.is_set():
                    raise RuntimeError("TDLib closed during send")
                if status and size and uploaded > previous and _progress.tracker.should_update(progress_key, uploaded, size):
                    previous = uploaded
                    text = _progress.tracker.render("**📤 Uploading (TDLib)...**", uploaded, size, started, key=progress_key)
                    try:
                        await status.edit(text)
                    except Exception as exc:
                        wait = getattr(exc, "value", None)
                        if isinstance(wait, (int, float)) and wait > 0:
                            _progress.tracker.record_backoff(progress_key, wait)
                continue
            if update["old_message_id"] != pending["id"]:
                continue
            if update["@type"] == "updateMessageSendFailed":
                failed(update)
            return update["message"]
    finally:
        _progress.tracker.clear(progress_key)
        bot.send_updates.discard(receive)


def failed(update):
    if update["error"]["code"] == 429:
        raise td.FloodLimit("Telegram rate limit. Try again later.")
    raise RuntimeError("TDLib send failed")


async def open_chat(bot, chat):
    # The bot may not have seen the target in this process yet.
    if chat > 0:
        await bot.call("createPrivateChat", user_id=chat, force=True)
    elif chat < -1000000000000:
        await bot.call("createSupergroupChat", supergroup_id=-chat - 1000000000000, force=True)
    else:
        await bot.call("createBasicGroupChat", basic_group_id=-chat, force=True)


def prepare_thumb(thumb, directory):
    # TDLib requires a JPEG below 200 KB, including for user-supplied images.
    with Image.open(thumb) as image:
        image.thumbnail((320, 320))
        output = directory / "preview.jpg"
        image.convert("RGB").save(output, quality=80)
        return output


async def upload(msg, path, chat, topic, caption, thumb, status, log_group):
    bot = await td.client()
    with suppress(Exception):
        await status.edit("Uploading with TDLib…")
    await open_chat(bot, chat)
    formatted = {"@type": "formattedText", "text": caption or "", "entities": []}
    if caption:
        try:
            formatted = await bot.call("parseTextEntities", text=caption,
                                       parse_mode={"@type": "textParseModeMarkdown", "version": 1})
        except td.FloodLimit:
            raise
        except RuntimeError:
            pass
    with tempfile.TemporaryDirectory(prefix="meen-thumb-") as folder:
        preview = None
        if thumb and msg.kind in ("video", "audio", "document", "animation"):
            with suppress(OSError, ValueError):
                preview = await asyncio.to_thread(prepare_thumb, thumb, Path(folder))
        payload = content(msg.kind, path, msg.metadata, formatted, preview)
        sent = await asyncio.wait_for(deliver(bot, chat, payload, topic, path, status), 7200)
    if log_group and str(chat) != str(log_group):
        try:
            if str(log_group).removeprefix("-").isdigit():
                dest = int(log_group)
                await open_chat(bot, dest)
            else:
                public = await bot.call("searchPublicChat", username=log_group.lstrip("@"))
                if public["type"]["@type"] != "chatTypeSupergroup":
                    raise ValueError("LOG_GROUP must be a group or channel")
                dest = public["id"]
                if dest == chat:
                    return
            copy = {"@type": "inputMessageForwarded", "from_chat_id": chat,
                    "message_id": sent["id"], "copy_options": {"@type": "messageCopyOptions",
                                                             "send_copy": True}}
            await asyncio.wait_for(deliver(bot, dest, copy), 120)
        except td.FloodLimit as exc:
            raise td.FloodLimit("Delivered, but Telegram limited the log copy. Batch stopped.") from exc
        except Exception:
            logging.exception("TDLib delivered the file but could not copy it to LOG_GROUP")
