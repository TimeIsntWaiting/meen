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
