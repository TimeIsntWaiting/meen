"""TDLib downloads for media visible to the bot. Uploads stay on their existing clients."""
import asyncio
import itertools
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import time
from contextlib import suppress

log = logging.getLogger(__name__)


class TDClient:
    """One native receiver per process. Route concurrent replies by @extra."""

    def __init__(self):
        import tdjson
        self.native = tdjson
        tdjson.td_execute(b'{"@type":"setLogVerbosityLevel","new_verbosity_level":0}')
        self.client = tdjson.td_create_client_id()
        self.pending = {}
        self.ids = itertools.count(1)
        self.receiver = asyncio.create_task(self._receive())
        self.locks = [asyncio.Lock() for _ in range(64)]

    async def _receive(self):
        while True:
            raw = await asyncio.to_thread(self.native.td_receive, 0.25)
            if not raw:
                continue
            data = json.loads(raw)
            future = self.pending.get(data.get("@extra"))
            if data.get("@client_id") == self.client and future and not future.done():
                future.set_result(data)

    async def call(self, method, **params):
        key = next(self.ids)
        future = self.pending[key] = asyncio.get_running_loop().create_future()
        try:
            query = {"@type": method, "@extra": key, **params}
            self.native.td_send(self.client, json.dumps(query).encode())
            result = await asyncio.wait_for(future, 15)
            if result["@type"] == "error":
                raise RuntimeError(f"TDLib {method} failed ({result['code']})")
            return result
        finally:
            self.pending.pop(key, None)

    async def login(self, api_id, api_hash, token):
        bot_id = int(token.split(":")[0])
        root = Path.home() / ".local" / "share" / "meen" / str(bot_id)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for _ in range(30):
            state = (await self.call("getAuthorizationState"))["@type"]
            if state == "authorizationStateWaitTdlibParameters":
                await self.call("setTdlibParameters", database_directory=str(root),
                                api_id=int(api_id), api_hash=api_hash,
                                system_language_code="en", device_model="Meen",
                                application_version="1.0")
            elif state == "authorizationStateWaitPhoneNumber":
                await self.call("checkAuthenticationBotToken", token=token)
            elif state == "authorizationStateReady":
                if (await self.call("getMe"))["id"] != bot_id:
                    raise RuntimeError("TDLib account mismatch")
                return
            else:
                await asyncio.sleep(0.2)
        raise TimeoutError("TDLib login timed out")

    async def download(self, media, destination, progress, args):
        remote = await self.call("getRemoteFile", remote_file_id=media.file_id)
        file_id = remote["id"]
        async with self.locks[file_id % len(self.locks)]:
            complete = False
            try:
                data = await self.call("downloadFile", file_id=file_id, priority=32,
                                       offset=0, limit=0, synchronous=False)
                last_change = time.monotonic()
                previous = -1
                while True:
                    local = data["local"]
                    done = local["downloaded_size"]
                    total = media.file_size or data["size"]
                    if done != previous:
                        previous, last_change = done, time.monotonic()
                        if done and total:
                            with suppress(Exception):
                                await progress(done, total, *args)
                    if local["is_downloading_completed"]:
                        complete = True
                        path = Path(local["path"])
                        if not path.is_file() or (total and path.stat().st_size != total):
                            raise ValueError("Incomplete TDLib file")
                        # Keep a separate directory so filename edits can't collide.
                        try:
                            os.link(path, destination)
                        except OSError:
                            await asyncio.to_thread(shutil.copyfile, path, destination)
                        return str(destination)
                    if not local["is_downloading_active"] or time.monotonic() - last_change > 60:
                        raise TimeoutError("TDLib download stopped")
                    await asyncio.sleep(0.5)
                    data = await self.call("getFile", file_id=file_id)
            finally:
                with suppress(Exception):
                    if not complete:
                        await self.call("cancelDownloadFile", file_id=file_id, only_if_pending=False)
                    await self.call("deleteFile", file_id=file_id)


_client = None
_login_lock = asyncio.Lock()
_retry_after = 0


async def client():
    global _client, _retry_after
    async with _login_lock:
        if time.monotonic() < _retry_after:
            raise RuntimeError("TDLib temporarily unavailable")
        if _client is None:
            from config import API_ID, API_HASH, BOT_TOKEN
            instance = TDClient()
            try:
                await instance.login(API_ID, API_HASH, BOT_TOKEN)
            except BaseException:
                _retry_after = time.monotonic() + 60
                with suppress(Exception):
                    await instance.call("close")
                instance.receiver.cancel()
                raise
            _client = instance
        return _client


async def download_media(bot, user, msg, filename, progress, args, bot_message=None):
    """Only pass file references issued to this bot to the bot's TDLib session."""
    if os.getenv("MEEN_DOWNLOAD_BACKEND", "tdlib").lower() == "tdlib":
        try:
            kind = msg.media.value
            if kind in ("video", "audio", "document", "photo", "animation"):
                if bot_message is None:
                    bot_message = await bot.get_messages(msg.chat.id, msg.id)
                media = getattr(bot_message, kind, None)
                source = getattr(msg, kind)
                if media and media.file_unique_id and media.file_unique_id == source.file_unique_id:
                    td = await client()
                    default = {"photo": "photo.jpg", "video": "video.mp4", "audio": "audio.mp3",
                               "animation": "animation.mp4"}.get(kind, "document")
                    name = Path(filename or getattr(media, "file_name", None) or default).name
                    if name in ("", ".."):
                        name = kind
                    folder = Path(tempfile.mkdtemp(prefix="meen-td-"))
                    try:
                        started = time.monotonic()
                        result = await td.download(media, folder / name, progress, args)
                        log.info("TDLib downloaded %s bytes in %.2fs", media.file_size,
                                 time.monotonic() - started)
                        return result
                    except BaseException:
                        shutil.rmtree(folder, ignore_errors=True)
                        raise
        except Exception as exc:
            log.warning("TDLib unavailable (%s), using Pyrogram", type(exc).__name__)
    options = {"file_name": filename} if filename else {}
    return await user.download_media(msg, progress=progress, progress_args=args, **options)
