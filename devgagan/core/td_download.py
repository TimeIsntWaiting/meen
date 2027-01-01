"""TDLib client for linked users and the bot."""
import asyncio
import itertools
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import time
from types import SimpleNamespace
from weakref import WeakValueDictionary
from urllib.parse import parse_qs, urlsplit
from contextlib import asynccontextmanager, suppress

log = logging.getLogger(__name__)


class LoginRequired(RuntimeError):
    pass


class MessageUnavailable(RuntimeError):
    pass


class TwoStepRequired(RuntimeError):
    pass


class LoginCancelled(RuntimeError):
    pass


class LoginExpired(RuntimeError):
    pass


class TDError(RuntimeError):
    def __init__(self, method, code, message=""):
        self.method = method
        self.code = code
        self.message = message
        detail = f": {message}" if message else ""
        super().__init__(f"TDLib {method} failed ({code}){detail}")


class FloodLimit(RuntimeError):
    """Stop the batch instead of repeatedly submitting limited requests."""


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
        self.send_updates = set()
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
            if data["@type"] in ("updateMessageSendSucceeded", "updateMessageSendFailed", "updateFile"):
                for callback in tuple(owner.send_updates):
                    try:
                        callback(data)
                    except Exception:
                        log.exception("TDLib update callback failed")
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
                log.warning("Remote logout unconfirmed. Check Telegram Settings > Devices.")
                await self.call("close")
            await asyncio.wait_for(self.closed.wait(), 20)

    async def call(self, method, **params):
        if hasattr(self, "closed") and self.closed.is_set():
            raise RuntimeError("TDLib client closed")
        key = next(self.ids)
        future = self.pending[key] = asyncio.get_running_loop().create_future()
        try:
            query = {"@type": method, "@extra": key, **params}
            self.native.td_send(self.client, json.dumps(query).encode())
            result = await asyncio.wait_for(future, 15)
            if result["@type"] == "error" and result["code"] == 429:
                raise FloodLimit("Telegram rate limit. Try again later.")
            if result["@type"] == "error" and result["code"] == 404 and method in ("getMessage", "getStory"):
                raise MessageUnavailable("Message unavailable")
            if result["@type"] == "error":
                raise TDError(method, result["code"], result.get("message", ""))
            return result
        finally:
            self.pending.pop(key, None)

    async def login(self, api_id, api_hash, token):
        bot_id = int(token.split(":")[0])
        root = Path.home() / ".local" / "share" / "meen" / str(bot_id)
        await self.authorize(api_id, api_hash, root, bot_id, token=token)

    async def authorize(self, api_id, api_hash, root, expected_id=None, token=None, auth=None):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        deadline = time.monotonic() + (1800 if auth else 15)
        submitted = None
        submitted_at = 0.0
        attempts = {"phone": 0, "code": 0, "password": 0}
        max_attempts = 3
        while time.monotonic() < deadline:
            state_info = await self.call("getAuthorizationState")
            state = state_info["@type"]
            if submitted is not None:
                if state == submitted:
                    if time.monotonic() - submitted_at > 15:
                        raise TimeoutError("TDLib login timed out")
                    await asyncio.sleep(0.2)
                    continue
                submitted = None
            if state == "authorizationStateWaitTdlibParameters":
                await self.call("setTdlibParameters", database_directory=str(root),
                                use_file_database=True, use_chat_info_database=not bool(token),
                                api_id=int(api_id), api_hash=api_hash,
                                system_language_code="en", device_model="Meen",
                                application_version="1.0")
            elif state == "authorizationStateWaitPhoneNumber":
                if token:
                    await self.call("checkAuthenticationBotToken", token=token)
                elif auth:
                    attempts["phone"] += 1
                    if attempts["phone"] > max_attempts:
                        raise LoginExpired("Too many invalid phone numbers. Please use /login again.")
                    phone = await auth.phone()
                    try:
                        await self.call("setAuthenticationPhoneNumber", phone_number=phone)
                    except TDError as exc:
                        detail = exc.message.upper()
                        if "FLOOD" in detail:
                            raise FloodLimit("Telegram rate limit. Try again later.") from exc
                        if "PHONE_NUMBER_INVALID" in detail:
                            if attempts["phone"] >= max_attempts:
                                raise LoginExpired("Invalid phone number. Please use /login again.") from exc
                            await auth.notify("Invalid phone number. Please try again.")
                            continue
                        if "PHONE_NUMBER_BANNED" in detail:
                            raise LoginExpired("This phone number is banned on Telegram.") from exc
                        raise
                    submitted = state
                    submitted_at = time.monotonic()
                else:
                    raise LoginRequired("No authorized TDLib user session")
            elif state == "authorizationStateWaitCode":
                if not auth:
                    raise LoginRequired("No authorized TDLib user session")
                attempts["code"] += 1
                if attempts["code"] > max_attempts:
                    raise LoginExpired("Too many invalid login codes. Please use /login again.")
                code = await auth.code()
                try:
                    await self.call("checkAuthenticationCode", code=code)
                except TDError as exc:
                    detail = exc.message.upper()
                    if "FLOOD" in detail:
                        raise FloodLimit("Telegram rate limit. Try again later.") from exc
                    if "PHONE_CODE_INVALID" in detail or "PHONE_CODE_EMPTY" in detail:
                        if attempts["code"] >= max_attempts:
                            raise LoginExpired("Invalid login code. Please use /login again.") from exc
                        await auth.notify("Invalid login code. Please try again.")
                        continue
                    if "PHONE_CODE_EXPIRED" in detail:
                        raise LoginExpired("Login code expired. Please use /login again.") from exc
                    raise
                submitted = state
                submitted_at = time.monotonic()
            elif state == "authorizationStateWaitPassword":
                if not auth:
                    raise TwoStepRequired("Telegram requires a password")
                attempts["password"] += 1
                if attempts["password"] > max_attempts:
                    raise LoginExpired("Too many incorrect passwords. Please use /login again.")
                password = await auth.password(state_info.get("password_hint", ""))
                try:
                    await self.call("checkAuthenticationPassword", password=password)
                except TDError as exc:
                    detail = exc.message.upper()
                    if "FLOOD" in detail:
                        raise FloodLimit("Telegram rate limit. Try again later.") from exc
                    if "PASSWORD_HASH_INVALID" in detail or "PASSWORD_EMPTY" in detail:
                        if attempts["password"] >= max_attempts:
                            raise LoginExpired("Incorrect password. Please use /login again.") from exc
                        await auth.notify("Incorrect password. Please try again.")
                        continue
                    raise
                submitted = state
                submitted_at = time.monotonic()
            elif state in ("authorizationStateWaitEmailAddress", "authorizationStateWaitEmailCode"):
                raise LoginExpired("Telegram requires email verification, which is not supported by /login.")
            elif state == "authorizationStateWaitRegistration":
                raise LoginExpired("This phone number is not registered on Telegram. Please register in the official Telegram app first.")
            elif state == "authorizationStateWaitPremiumPurchase":
                raise LoginExpired("Telegram requires an additional verification step in the official Telegram app.")
            elif state == "authorizationStateReady":
                me = await self.call("getMe")
                if expected_id is not None and me["id"] != expected_id:
                    raise LoginRequired("TDLib account mismatch")
                self.account_id = me["id"]
                return self.account_id
            else:
                await asyncio.sleep(0.2)
        raise TimeoutError("TDLib login timed out")

    async def resolve(self, chat):
        if isinstance(chat, str) and not chat.lstrip("-").isdigit():
            result = await self.call("searchPublicChat", username=chat.lstrip("@"))
            if self is _client and result["type"]["@type"] != "chatTypeSupergroup":
                raise RuntimeError("Please /login for personal chats")
            return result["id"]
        chat = int(chat)
        # New sessions must discover peers and access hashes before getMessage.
        for archive in (False, True):
            for _ in range(100):
                try:
                    return (await self.call("getChat", chat_id=chat))["id"]
                except FloodLimit:
                    raise
                except RuntimeError:
                    try:
                        await self.call("loadChats", limit=100, chat_list={
                            "@type": "chatListArchive" if archive else "chatListMain"})
                    except FloodLimit:
                        raise
                    except RuntimeError:
                        break
        if chat > 0:
            return (await self.call("createPrivateChat", user_id=chat, force=False))["id"]
        raise RuntimeError("Chat inaccessible")

    async def message(self, peer, number, story=False):
        if story:
            post = await self.call("getStory", story_poster_chat_id=peer,
                                   story_id=number, only_local=False)
        else:
            # Telegram server message IDs occupy the high bits in TDLib.
            post = await self.call("getMessage", chat_id=peer, message_id=number << 20)
            if post["chat_id"] != peer or post["id"] != number << 20:
                raise ValueError("Unexpected Telegram message")
        content = post["content"]
        formatted = post.get("caption") or content.get("caption") or content.get("text") or {}
        text = formatted.get("text", "")
        if formatted.get("entities"):
            text = (await self.call("getMarkdownText", text=formatted))["text"]
        return source_message(content, text)

    async def transfer(self, msg, filename=None, progress=None, args=()):
        return await _transfer(self, msg.file, msg.kind, filename, progress, args, msg.file.remote)

    async def thumbnail(self, remote):
        media = SimpleNamespace(file_size=remote["size"])
        return await _transfer(self, media, "photo", "thumb.jpg", None, (), remote)

    async def download(self, media, destination, progress, args, remote):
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
                        if done and total and progress:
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
        if _client is None or _client.closed.is_set():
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


_user_locks = WeakValueDictionary()
authenticating = set()


def user_path(sender):
    return Path.home() / ".local" / "share" / "meen" / "users" / str(int(sender))


def user_lock(sender):
    return _user_locks.setdefault(int(sender), asyncio.Lock())


async def unlink_user(sender, clear_record=None):
    root = user_path(sender)
    async with user_lock(sender):
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(f"session_{int(sender)}.session{suffix}").unlink(missing_ok=True)
        if not root.is_dir():
            if clear_record:
                await clear_record(sender)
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
            if clear_record:
                await clear_record(sender)


@asynccontextmanager
async def account(sender, auth=None):
    from config import API_ID, API_HASH
    from devgagan.core.mongo import db
    async with user_lock(sender):
        root = user_path(sender)
        record = await db.get_data(sender) or {}
        if not auth:
            if not root.is_dir() or not record or record.get("session") != "tdlib":
                raise LoginRequired("Please /login first")
        instance = TDClient()
        if auth:
            authenticating.add(sender)
        cleaned = False
        try:
            expected = record.get("td_account_id", sender)
            active = await instance.authorize(API_ID, API_HASH, root,
                                              expected_id=None if auth else expected, auth=auth)
            if auth:
                await db.set_session(sender, active)
            yield instance
        except BaseException:
            if auth:
                cleaned = True
                try:
                    with suppress(Exception):
                        await instance.close(logout=True)
                finally:
                    if root.exists():
                        await asyncio.to_thread(shutil.rmtree, root)
                    with suppress(Exception):
                        await db.clear_session_record(sender)
            raise
        finally:
            authenticating.discard(sender)
            if not cleaned:
                with suppress(Exception):
                    await instance.close()


async def _transfer(td, media, kind, filename, progress, args, remote):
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


def source_message(content, text):
    """Select the file from the current client, keeping upload metadata."""
    if content["@type"] == "messageText":
        return SimpleNamespace(kind="text", text=text)
    for kind in ("video", "document", "audio", "photo", "animation",
                 "voice_note", "video_note", "sticker"):
        obj = content.get(kind)
        if obj:
            break
    else:
        raise ValueError("Unsupported message type")
    if kind == "photo":
        remote = max(obj["sizes"], key=lambda s: s["width"] * s["height"])["photo"]
    else:
        remote = obj[kind.removesuffix("_note")]
    defaults = {"photo": "photo.jpg", "video": "video.mp4", "audio": "audio.mp3",
                "animation": "animation.mp4", "voice_note": "voice.ogg",
                "video_note": "video_note.mp4", "sticker": "sticker.webp"}
    file = SimpleNamespace(remote=remote, file_size=remote["size"],
                           file_name=obj.get("file_name") or defaults.get(kind, "document"))
    return SimpleNamespace(kind=kind, file=file, caption=text, metadata=obj)


def parse_link(url, sender):
    parsed = urlsplit(url.strip())
    if parsed.scheme == "tg" and parsed.netloc == "openmessage":
        query = parse_qs(parsed.query)
        if "user_id" in query:
            value = query["user_id"][0]
            peer = sender if value in ("me", "self") else int(value)
        else:
            peer = -abs(int(query["chat_id"][0]))
        return peer, int(query["message_id"][0]), False
    parts = url.split("t.me/", 1)[1].split("?")[0].strip("/").split("/")
    if parts[0] == "s" and len(parts) > 2:
        parts.pop(0)
    story = len(parts) >= 3 and parts[-2] == "s"
    if parts[0] == "c":
        peer = -1000000000000 - abs(int(parts[1]))
    elif parts[0] == "b":
        peer = parts[1]
    else:
        peer = parts[0]
    if len(parts) < (3 if parts[0] in ("b", "c") else 2):
        raise ValueError("Missing message number")
    if peer in ("me", "self"):
        peer = sender
    return peer, int(parts[-1]), story


@asynccontextmanager
async def source(sender, logged_in):
    if logged_in:
        async with account(sender) as instance:
            yield instance
    else:
        yield await client()
