"""Offline checks. Load the adapter without starting the Telegram clients."""
import asyncio
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

spec = importlib.util.spec_from_file_location(
    "td_download", Path(__file__).resolve().parents[1] / "devgagan/core/td_download.py")
td = importlib.util.module_from_spec(spec)
spec.loader.exec_module(td)


class Downloads(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = td.TDClient.__new__(td.TDClient)
        self.client.locks = [asyncio.Lock()]
        self.client.call = AsyncMock()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.video = {"@type": "messageVideo", "video": {
            "file_name": "../film.mp4", "width": 200, "height": 150,
            "video": {"id": 7, "size": 4}, "thumbnail": {"file": {"id": 9, "size": 1}}},
            "caption": {"text": "hello"}}
        self.msg = td.source_message(self.video, "hello")

    def test_links(self):
        for url, peer in [
            ("https://t.me/news/42?single", "news"),
            ("https://t.me/c/1234567890/5/42", -1001234567890),
            ("https://t.me/b/example/42", "example"),
            ("tg://openmessage?chat_id=55&message_id=42", -55),
            ("tg://openmessage?user_id=44&message_id=42", 44),
            ("tg://openmessage?user_id=me&message_id=42", 10),
            ("https://t.me/me/42", 10),
        ]:
            self.assertEqual(td.parse_link(url, 10), (peer, 42, False))
        self.assertEqual(td.parse_link("https://t.me/news/s/3", 10), ("news", 3, True))

    async def test_message_and_batch_offset(self):
        self.client.call.side_effect = [{"id": -1001234567890}, {
            "chat_id": -1001234567890, "id": 44 << 20, "content": self.video}]
        peer = await self.client.resolve("news")
        msg = await self.client.message(peer, 42 + 2)
        self.client.call.assert_awaited_with("getMessage", chat_id=peer, message_id=44 << 20)
        self.assertEqual(msg.caption, "hello")
        self.assertEqual(msg.metadata["thumbnail"]["file"]["id"], 9)

    async def test_wrong_peer(self):
        self.client.call.return_value = {"chat_id": 9, "id": 42 << 20}
        with self.assertRaises(ValueError):
            await self.client.message(10, 42)

    def test_media(self):
        photo = {"sizes": [{"width": i, "height": i, "photo": {"id": i, "size": i}}
                           for i in (4, 2)]}
        self.assertEqual(td.source_message({"@type": "messagePhoto", "photo": photo},
                                           "").file.remote["id"], 4)
        for kind in ("voice_note", "video_note", "animation", "audio", "sticker", "document"):
            data = {kind.removesuffix("_note"): {"size": 3}}
            msg = td.source_message({"@type": "message", kind: data}, "")
            self.assertEqual(msg.file.file_size, 3)

    async def test_success(self):
        path = self.root / "cache"
        path.write_bytes(b"data")
        progress = AsyncMock()
        self.client.call.side_effect = [
            {"size": 4, "local": {"path": str(path), "downloaded_size": 4,
                                  "is_downloading_completed": True}}, {}]
        result = Path(await self.client.transfer(self.msg, progress=progress))
        self.addCleanup(td.shutil.rmtree, result.parent)
        self.assertEqual(result.name, "film.mp4")
        self.assertEqual(result.read_bytes(), b"data")
        progress.assert_awaited_once_with(4, 4)
        self.client.call.assert_awaited_with("deleteFile", file_id=7)

    async def test_stopped(self):
        self.client.call.side_effect = [
            {"local": {"downloaded_size": 0, "is_downloading_completed": False,
                       "is_downloading_active": False}}, {}, {}]
        with self.assertRaises(TimeoutError):
            await self.client.transfer(self.msg)
        self.assertEqual(self.client.call.await_args_list[1].args[0], "cancelDownloadFile")

    async def test_cancel(self):
        self.client.call.side_effect = [asyncio.CancelledError(), {}, {}]
        with self.assertRaises(asyncio.CancelledError):
            await self.client.transfer(self.msg)
        self.client.call.assert_awaited_with("deleteFile", file_id=7)

    async def test_login(self):
        auth = Obj(
            phone=AsyncMock(return_value="+919876543210"),
            code=AsyncMock(return_value="12345"),
            password=AsyncMock(return_value="secret"),
            notify=AsyncMock(),
        )
        self.client.call.side_effect = [
            {"@type": "authorizationStateWaitPhoneNumber"}, {},
            {"@type": "authorizationStateWaitCode"}, {},
            {"@type": "authorizationStateWaitPassword", "password_hint": "pet"}, {},
            {"@type": "authorizationStateReady"}, {"id": 10}]
        await self.client.authorize(1, "hash", self.root, expected_id=10, auth=auth)
        self.client.call.assert_any_await("setAuthenticationPhoneNumber", phone_number="+919876543210")
        self.client.call.assert_any_await("checkAuthenticationCode", code="12345")
        self.client.call.assert_any_await("checkAuthenticationPassword", password="secret")
        auth.password.assert_awaited_once_with("pet")

    async def test_login_waits_for_state_transition_and_retries(self):
        auth = Obj(
            phone=AsyncMock(return_value="+919876543210"),
            code=AsyncMock(side_effect=["11111", "12345"]),
            password=AsyncMock(side_effect=["wrong", "right"]),
            notify=AsyncMock(),
        )
        self.client.call.side_effect = [
            {"@type": "authorizationStateWaitPhoneNumber"}, {},
            {"@type": "authorizationStateWaitPhoneNumber"},
            {"@type": "authorizationStateWaitCode"},
            td.TDError("checkAuthenticationCode", 400, "PHONE_CODE_INVALID"),
            {"@type": "authorizationStateWaitCode"}, {},
            {"@type": "authorizationStateWaitPassword"},
            td.TDError("checkAuthenticationPassword", 400, "PASSWORD_HASH_INVALID"),
            {"@type": "authorizationStateWaitPassword"}, {},
            {"@type": "authorizationStateReady"}, {"id": 10}]
        with patch.object(td.asyncio, "sleep", AsyncMock()):
            await self.client.authorize(1, "hash", self.root, expected_id=10, auth=auth)
        self.assertEqual(auth.phone.await_count, 1)
        self.assertEqual(auth.code.await_count, 2)
        self.assertEqual(auth.password.await_count, 2)
        self.assertEqual(auth.notify.await_count, 2)

    async def test_login_expired_code(self):
        auth = Obj(
            phone=AsyncMock(return_value="+919876543210"),
            code=AsyncMock(return_value="12345"),
            password=AsyncMock(),
            notify=AsyncMock(),
        )
        self.client.call.side_effect = [
            {"@type": "authorizationStateWaitCode"},
            td.TDError("checkAuthenticationCode", 400, "PHONE_CODE_EXPIRED")]
        with self.assertRaises(td.LoginExpired):
            await self.client.authorize(1, "hash", self.root, expected_id=10, auth=auth)

    async def test_flood_error_during_login(self):
        auth = Obj(
            phone=AsyncMock(return_value="+919876543210"),
            code=AsyncMock(return_value="12345"),
            password=AsyncMock(return_value="secret"),
            notify=AsyncMock(),
        )
        self.client.call.side_effect = [
            {"@type": "authorizationStateWaitPassword"},
            td.TDError("checkAuthenticationPassword", 400, "PHONE_PASSWORD_FLOOD")]
        with self.assertRaises(td.FloodLimit):
            await self.client.authorize(1, "hash", self.root, expected_id=10, auth=auth)

    async def test_login_cancel_cleanup_survives_close_error(self):
        db = AsyncMock()
        modules = {"config": Obj(API_ID=1, API_HASH="hash"), "devgagan.core.mongo": Obj(db=db)}
        instance = AsyncMock()
        db.get_data.return_value = None
        instance.authorize.side_effect = td.LoginCancelled("cancelled")
        instance.close.side_effect = RuntimeError("close failed")
        with patch.dict("sys.modules", modules), patch.object(Path, "home", return_value=self.root), \
                patch.object(td, "TDClient", return_value=instance):
            td.user_path(10).mkdir(parents=True)
            with self.assertRaises(td.LoginCancelled):
                async with td.account(10, Obj()):
                    self.fail("cancelled login must not yield a client")
            instance.close.assert_awaited_once_with(logout=True)
            db.clear_session_record.assert_awaited_once_with(10)
            self.assertFalse(td.user_path(10).exists())

    async def test_no_password_prompt_without_auth(self):
        self.client.call.return_value = {"@type": "authorizationStateWaitPassword"}
        with self.assertRaises(td.TwoStepRequired):
            await self.client.authorize(1, "hash", self.root, expected_id=10)

    async def test_expired_session_never_prompts(self):
        self.client.call.return_value = {"@type": "authorizationStateWaitPhoneNumber"}
        with self.assertRaises(RuntimeError):
            await self.client.authorize(1, "hash", self.root, expected_id=10)

    async def test_wrong_account(self):
        self.client.call.side_effect = [{"@type": "authorizationStateReady"}, {"id": 11}]
        with self.assertRaisesRegex(RuntimeError, "mismatch"):
            await self.client.authorize(1, "hash", self.root, expected_id=10)

    async def test_sessions(self):
        config = Obj(API_ID=1, API_HASH="hash")
        db = AsyncMock()
        db.get_data.return_value = {"session": "tdlib"}
        modules = {"config": config, "devgagan.core.mongo": Obj(db=db)}
        with patch.dict("sys.modules", modules), patch.object(Path, "home", return_value=self.root), \
                patch.object(td, "TDClient", return_value=AsyncMock()) as factory:
            td.user_path(10).mkdir(parents=True)
            td.user_path(11).mkdir()
            factory.return_value.authorize.return_value = 10
            async with td.account(10, Obj()):
                pass
            db.set_session.assert_awaited_once_with(10, 10)
            async with td.account(10):
                factory.return_value.authorize.assert_awaited_with(
                    1, "hash", td.user_path(10), expected_id=10, auth=None)
            await td.unlink_user(10)
            factory.return_value.close.assert_awaited_with(logout=True)
            self.assertFalse(td.user_path(10).exists())
            self.assertTrue(td.user_path(11).exists())

    async def test_native_start_and_reopen(self):
        try:
            import tdjson
        except ImportError:
            self.skipTest("Install tdjson for native tests")
        for _ in range(2):
            client = td.TDClient()
            try:
                with self.assertRaisesRegex(RuntimeError, "No authorized"):
                    await client.authorize(12345, "a" * 32, self.root)
            finally:
                await client.close()
            self.assertTrue(client.closed.is_set())

    async def test_login_cancel_removes_partial_session(self):
        db = AsyncMock()
        modules = {"config": Obj(API_ID=1, API_HASH="hash"), "devgagan.core.mongo": Obj(db=db)}
        instance = AsyncMock()
        db.get_data.return_value = None
        instance.authorize.side_effect = asyncio.CancelledError()
        with patch.dict("sys.modules", modules), patch.object(Path, "home", return_value=self.root), \
                patch.object(td, "TDClient", return_value=instance):
            td.user_path(10).mkdir(parents=True)
            with self.assertRaises(asyncio.CancelledError):
                async with td.account(10, Obj()):
                    self.fail("cancelled login must not yield a client")
            instance.close.assert_any_await(logout=True)
            db.clear_session_record.assert_awaited_once_with(10)
            db.set_session.assert_not_awaited()
            self.assertNotIn(10, td.authenticating)
            self.assertFalse(td.user_path(10).exists())

    async def test_archived_chat(self):
        self.client.call.side_effect = [RuntimeError(), RuntimeError(), RuntimeError(),
                                        {}, {"id": -55}]
        self.assertEqual(await self.client.resolve(-55), -55)
        self.client.call.assert_any_await("loadChats", limit=100,
                                          chat_list={"@type": "chatListArchive"})

    async def test_any_account_allowed_without_approval_and_stays_bound(self):
        db = AsyncMock()
        db.get_data.return_value = {}
        modules = {"config": Obj(API_ID=1, API_HASH="hash"), "devgagan.core.mongo": Obj(db=db)}
        instance = AsyncMock()
        instance.authorize.return_value = 22
        with patch.dict("sys.modules", modules), patch.object(Path, "home", return_value=self.root), \
                patch.object(td, "TDClient", return_value=instance):
            td.user_path(10).mkdir(parents=True)
            async with td.account(10, Obj()):
                pass
            db.set_session.assert_awaited_once_with(10, 22)
            db.get_data.return_value = {"session": "tdlib", "td_account_id": 22}
            async with td.account(10):
                instance.authorize.assert_awaited_with(
                    1, "hash", td.user_path(10), expected_id=22, auth=None)
            await td.unlink_user(10)
            instance.close.assert_awaited_with(logout=True)
            self.assertFalse(td.user_path(10).exists())
