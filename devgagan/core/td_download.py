"""TDLib downloads for linked users and the bot. Uploads stay on their existing clients."""
import asyncio
import itertools
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import time
from contextlib import asynccontextmanager, suppress

log = logging.getLogger(__name__)


class TDClient:
    """One native receiver per process. Route concurrent replies by @extra."""

    clients = {}
    receiver = None

    def __init__(self):
        import tdjson
        self.native = tdjson
        tdjson.td_execute(b'{"@type":"setLogVerbosityLevel","new_verbosity_level":0}')
        self.client = tdjson.td_create_client_id()
        self.pending = {}
        self.ids = itertools.count(1)
        self.closed = asyncio.Event()
        TDClient.clients[self.client] = self
        if TDClient.receiver is None or TDClient.receiver.done():
            TDClient.receiver = asyncio.create_task(self._receive())
        self.locks = [asyncio.Lock() for _ in range(64)]

    @classmethod
    async def _receive(cls):
        import tdjson
        while cls.clients:
            raw = await asyncio.to_thread(tdjson.td_receive, 0.25)
            if not raw:
                continue
            data = json.loads(raw)
            owner = cls.clients.get(data.get("@client_id"))
            if not owner:
                continue
            future = owner.pending.get(data.get("@extra"))
            if future and not future.done():
                future.set_result(data)
            if (data["@type"] == "updateAuthorizationState" and
                    data["authorization_state"]["@type"] == "authorizationStateClosed"):
                cls.clients.pop(owner.client, None)
                owner.closed.set()

    async def close(self, logout=False):
        if not self.closed.is_set():
            try:
                await self.call("logOut" if logout else "close")
            except Exception:
                if not logout:
                    raise
                await self.call("close")
            await asyncio.wait_for(self.closed.wait(), 20)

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
        await self.authorize(api_id, api_hash, root, bot_id, token=token)

    async def authorize(self, api_id, api_hash, root, expected_id=None, token=None, prompt=None):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for _ in range(30):
            state = (await self.call("getAuthorizationState"))["@type"]
            if state == "authorizationStateWaitTdlibParameters":
                await self.call("setTdlibParameters", database_directory=str(root),
                                use_file_database=True, use_chat_info_database=not bool(token),
                                api_id=int(api_id), api_hash=api_hash,
                                system_language_code="en", device_model="Meen",
                                application_version="1.0")
            elif state == "authorizationStateWaitPhoneNumber":
                if token:
                    await self.call("checkAuthenticationBotToken", token=token)
                elif prompt:
                    await self.call("setAuthenticationPhoneNumber", phone_number=prompt("Phone (+country code): "))
                else:
                    raise RuntimeError("User session needs local sign-in")
            elif prompt and state == "authorizationStateWaitCode":
                await self.call("checkAuthenticationCode", code=prompt("Telegram code: "))
            elif prompt and state == "authorizationStateWaitPassword":
                await self.call("checkAuthenticationPassword", password=prompt("Two-step password: "))
            elif prompt and state == "authorizationStateWaitEmailCode":
                await self.call("checkAuthenticationEmailCode",
                                code={"@type": "emailAddressAuthenticationCode", "code": prompt("Email code: ")})
            elif state == "authorizationStateReady":
                me = await self.call("getMe")
                if expected_id is not None and me["id"] != expected_id:
                    raise RuntimeError("TDLib account mismatch")
                return me["id"]
            else:
                await asyncio.sleep(0.2)
        raise TimeoutError("TDLib login timed out")

    async def channel_file(self, msg, kind, media):
        """Resolve a channel post in this user's own TDLib session."""
        chat = str(msg.chat.id)
        if not chat.startswith("-100"):
            return None
        link = f"https://t.me/c/{chat[4:]}/{int(msg.id)}"
        for attempt in range(2):
            try:
                info = await self.call("getMessageLinkInfo", url=link)
                post = info.get("message")
                if post:
                    break
            except RuntimeError:
                pass
            if attempt:
                return None
            # Populate channel access information on the first session startup.
            with suppress(RuntimeError):
                await self.call("loadChats", limit=100)
        if post["chat_id"] != int(chat):
            raise ValueError("Unexpected source chat")
        obj = post["content"].get(kind)
        if not obj:
            raise ValueError("Message media changed")
        files = [size["photo"] for size in obj["sizes"]] if kind == "photo" else [obj[kind]]
        for file in files:
            if file["remote"]["unique_id"] == media.file_unique_id:
                return file
        raise ValueError("Message file changed")

    async def download(self, media, destination, progress, args, remote=None):
        if remote is None:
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
                    await instance.close()
                raise
            _client = instance
        return _client


_user_locks = {}


def user_path(sender):
    return Path.home() / ".local" / "share" / "meen" / "users" / str(int(sender))


def user_lock(sender):
    return _user_locks.setdefault(int(sender), asyncio.Lock())


async def unlink_user(sender):
    root = user_path(sender)
    if not root.is_dir():
        return
    async with user_lock(sender):
        if not root.is_dir():
            return
        from config import API_ID, API_HASH
        instance = None
        try:
            instance = TDClient()
            await instance.authorize(API_ID, API_HASH, root)
            await instance.close(logout=True)
        except Exception:
            log.warning("TDLib remote logout unconfirmed. Check Telegram Settings > Devices.")
            if instance:
                with suppress(Exception):
                    await instance.close()
        finally:
            if root.exists():
                await asyncio.to_thread(shutil.rmtree, root)


@asynccontextmanager
async def linked_account(sender, user):
    from config import API_ID, API_HASH
    from devgagan.core.mongo import db
    async with user_lock(sender):
        root = user_path(sender)
        record = await db.get_data(sender)
        if not root.is_dir() or not record or not record.get("session"):
            raise RuntimeError("No personal login")
        me = user.me or await user.get_me()
        if me.is_bot:
            raise RuntimeError("Expected a user account")
        instance = TDClient()
        try:
            await instance.authorize(API_ID, API_HASH, root, expected_id=me.id)
            yield instance
        finally:
            with suppress(Exception):
                await instance.close()


async def _transfer(td, media, kind, filename, progress, args, remote=None):
    default = {"photo": "photo.jpg", "video": "video.mp4", "audio": "audio.mp3",
               "animation": "animation.mp4"}.get(kind, "document")
    name = Path(filename or getattr(media, "file_name", None) or default).name
    if name in ("", ".."):
        name = kind
    folder = Path(tempfile.mkdtemp(prefix="meen-td-"))
    try:
        started = time.monotonic()
        result = await td.download(media, folder / name, progress, args, remote)
        log.info("TDLib downloaded %s bytes in %.2fs", media.file_size,
                 time.monotonic() - started)
        return result
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


async def download_media(bot, user, msg, filename, progress, args, bot_message=None, sender=None):
    """Use account-specific references. Never submit a user's file ID to the bot."""
    if os.getenv("MEEN_DOWNLOAD_BACKEND", "tdlib").lower() == "tdlib":
        try:
            kind = msg.media.value
            if kind in ("video", "audio", "document", "photo", "animation"):
                source = getattr(msg, kind)
                if sender and int(sender) > 0 and user_path(sender).is_dir():
                    async with linked_account(int(sender), user) as td:
                        remote = await td.channel_file(msg, kind, source)
                        return await _transfer(td, source, kind, filename, progress, args, remote)
                if bot_message is None:
                    bot_message = await bot.get_messages(msg.chat.id, msg.id)
                media = getattr(bot_message, kind, None)
                if media and media.file_unique_id and media.file_unique_id == source.file_unique_id:
                    return await _transfer(await client(), media, kind, filename, progress, args)
        except Exception as exc:
            log.warning("TDLib unavailable (%s), using Pyrogram", type(exc).__name__)
    options = {"file_name": filename} if filename else {}
    return await user.download_media(msg, progress=progress, progress_args=args, **options)
