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
        self.bot = AsyncMock()
        self.user = AsyncMock()
        self.user.download_media.return_value = "fallback"
        self.msg = Obj(media=Obj(value="video"), chat=Obj(id=-123), id=42,
                       video=Obj(file_unique_id="same", file_id="user-id"))
        self.media = Obj(file_unique_id="same", file_id="bot-id", file_size=4)
        self.bot.get_messages.return_value = Obj(video=self.media)
        self.client = td.TDClient.__new__(td.TDClient)
        self.client.locks = [asyncio.Lock() for _ in range(64)]
        self.client.call = AsyncMock()
        self.progress = AsyncMock()
        env = patch.dict(td.os.environ, MEEN_DOWNLOAD_BACKEND="tdlib")
        env.start()
        self.addCleanup(env.stop)

    async def run_download(self):
        with patch.object(td, "client", return_value=self.client):
            return await td.download_media(self.bot, self.user, self.msg,
                                           "../test.mp4", self.progress, ())

    async def test_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache"
            path.write_bytes(b"data")
            self.client.call.side_effect = [
                {"id": 7}, {"size": 4, "local": {"path": str(path), "downloaded_size": 4,
                                                "is_downloading_completed": True}}, {}]
            result = Path(await self.run_download())
            self.addCleanup(td.shutil.rmtree, result.parent)
            self.assertEqual(result.name, "test.mp4")
            self.assertEqual(result.read_bytes(), b"data")
            self.assertEqual(self.client.call.await_args_list[0].kwargs["remote_file_id"], "bot-id")
            self.progress.assert_awaited_once_with(4, 4)
            self.client.call.assert_awaited_with("deleteFile", file_id=7)
            self.user.download_media.assert_not_awaited()

    async def test_mismatch(self):
        self.media.file_unique_id = "changed"
        self.assertEqual(await self.run_download(), "fallback")
        self.client.call.assert_not_awaited()

    async def test_private(self):
        self.bot.get_messages.side_effect = PermissionError()
        self.assertEqual(await self.run_download(), "fallback")
        self.client.call.assert_not_awaited()

    async def test_stopped(self):
        self.client.call.side_effect = [
            {"id": 7}, {"local": {"downloaded_size": 0, "is_downloading_completed": False,
                                  "is_downloading_active": False}}, {}, {}]
        self.assertEqual(await self.run_download(), "fallback")
        self.assertEqual(self.client.call.await_args_list[2].args[0], "cancelDownloadFile")

    async def test_cancel(self):
        self.client.call.side_effect = [{"id": 7}, asyncio.CancelledError(), {}, {}]
        with self.assertRaises(asyncio.CancelledError):
            await self.run_download()
        self.user.download_media.assert_not_awaited()

    async def test_disabled(self):
        with patch.dict(td.os.environ, MEEN_DOWNLOAD_BACKEND="pyrogram"):
            self.assertEqual(await self.run_download(), "fallback")
            self.bot.get_messages.assert_not_awaited()

    async def test_private_channel_uses_linked_user(self):
        self.msg.chat.id = -1001234567890
        self.msg.video.file_size = 4
        native = {"id": 71, "remote": {"unique_id": "same"}}
        post = {"chat_id": self.msg.chat.id, "content": {"video": {"video": native}}}
        self.client.call.side_effect = [{"message": None}, {}, {"message": post}]
        with patch.object(td, "user_path") as path, patch.object(td, "linked_account") as linked, \
                patch.object(td, "_transfer", return_value="private") as transfer:
            path.return_value.is_dir.return_value = True
            linked.return_value.__aenter__.return_value = self.client
            result = await td.download_media(self.bot, self.user, self.msg, "film.mp4",
                                             self.progress, (), sender=123)
            self.assertEqual(result, "private")
            linked.assert_called_once_with(123, self.user)
            transfer.assert_awaited_once_with(self.client, self.msg.video, "video", "film.mp4",
                                              self.progress, (), native)
            self.bot.get_messages.assert_not_awaited()
            self.assertEqual(self.client.call.await_args_list[0].kwargs["url"],
                             "https://t.me/c/1234567890/42")

    async def test_different_account_is_rejected(self):
        self.client.call.side_effect = [{"@type": "authorizationStateReady"}, {"id": 777}]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, "account mismatch"):
                await self.client.authorize(1, "hash", Path(tmp), expected_id=999)

    async def test_channel_changed_file(self):
        self.msg.chat.id = -1001234567890
        changed = {"remote": {"unique_id": "other"}}
        self.client.call.return_value = {"message": {
            "chat_id": self.msg.chat.id, "content": {"video": {"video": changed}}}}
        with self.assertRaisesRegex(ValueError, "file changed"):
            await self.client.channel_file(self.msg, "video", self.msg.video)

    async def test_expired_session_never_prompts_in_bot(self):
        self.client.call.return_value = {"@type": "authorizationStateWaitPhoneNumber"}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, "local sign-in"):
                await self.client.authorize(1, "hash", Path(tmp), expected_id=123)

    async def test_two_factor_terminal(self):
        states = ["WaitTdlibParameters", "WaitPhoneNumber", "WaitCode", "WaitPassword", "Ready"]
        replies = []
        for state in states:
            replies.extend([{"@type": "authorizationState" + state}, {}])
        replies[-1] = {"id": 123}
        self.client.call.side_effect = replies
        with tempfile.TemporaryDirectory() as tmp:
            result = await self.client.authorize(1, "hash", Path(tmp), prompt=lambda _: "test")
            self.assertEqual(result, 123)
            methods = [c.args[0] for c in self.client.call.await_args_list]
            self.assertIn("checkAuthenticationPassword", methods)
            self.assertNotIn("checkAuthenticationBotToken", methods)
