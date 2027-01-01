"""Load the TDLib pair without starting bot clients."""
from PIL import Image, JpegImagePlugin
import asyncio
import importlib
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch

package = ModuleType("test_core")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "devgagan/core")]
with patch.dict("sys.modules", {"test_core": package}):
    up = importlib.import_module("test_core.td_upload")


class Uploads(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = SimpleNamespace(call=AsyncMock(), send_updates=set(), closed=asyncio.Event())
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "clip.mp4"
        self.path.write_bytes(b"data")
        self.thumb = self.path.with_suffix(".jpg")
        up.Image.new("RGB", (640, 400)).save(self.thumb)
        self.msg = SimpleNamespace(kind="video", metadata={"duration": 5, "width": 20})
        self.status = AsyncMock()

    async def upload(self):
        with patch.object(up.td, "client", return_value=self.bot):
            await up.upload(self.msg, self.path, 123, None, "clip", self.thumb,
                            self.status, "-1001234567890")

    async def test_delivery_before_reply_and_log_copy(self):
        async def call(method, **params):
            if method == "parseTextEntities":
                return {"@type": "formattedText", "text": params["text"]}
            if method != "sendMessage":
                return {}
            chat = params["chat_id"]
            for callback in self.bot.send_updates:
                for mid in (8, 9):
                    callback({"@type": "updateMessageSendSucceeded", "old_message_id": mid,
                              "message": {"id": mid + 100, "chat_id": chat}})
            return {"id": 9, "sending_state": {"@type": "messageSendingStatePending"}}
        self.bot.call.side_effect = call
        await asyncio.wait_for(self.upload(), 2)
        first, copy = [item.kwargs for item in self.bot.call.await_args_list if item.args == ("sendMessage",)]
        video = first["input_message_content"]
        self.assertEqual(video["video"]["video"]["path"], str(self.path))
        self.assertEqual(video["video"]["duration"], 5)
        self.assertEqual(video["video"]["thumbnail"]["@type"], "inputThumbnail")
        self.assertEqual(video["caption"]["text"], "clip")
        self.assertEqual(copy["chat_id"], -1001234567890)
        self.assertEqual(copy["input_message_content"]["message_id"], 109)
        self.assertFalse(self.bot.send_updates)

    async def test_flood_limit_no_retry(self):
        async def send(method, **params):
            for callback in self.bot.send_updates:
                callback({"@type": "updateMessageSendFailed", "old_message_id": 1,
                          "message": {"chat_id": -55}, "error": {"code": 429}})
            return {"id": 1, "sending_state": {"@type": "messageSendingStatePending"}}
        self.bot.call.side_effect = send
        with self.assertRaises(up.td.FloodLimit):
            await asyncio.wait_for(up.deliver(self.bot, -55, {}, topic=5), 2)
        self.bot.call.assert_awaited_once()
        self.assertEqual(self.bot.call.await_args.kwargs["topic_id"]["forum_topic_id"], 5)
        self.assertFalse(self.bot.send_updates)

    async def test_log_failure_does_not_resend(self):
        self.bot.call.side_effect = [{}, {"text": "clip"}, {"id": 9}, {}, RuntimeError()]
        with self.assertLogs(level="ERROR"):
            await self.upload()
        sends = [c.kwargs["chat_id"] for c in self.bot.call.await_args_list if c.args == ("sendMessage",)]
        self.assertEqual(sends, [123, -1001234567890])

    async def test_cancel_detaches_listener(self):
        self.bot.call.return_value = {"id": 1, "sending_state": {"@type": "messageSendingStatePending"}}
        task = asyncio.create_task(up.deliver(self.bot, 123, {}))
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.bot.send_updates)

    def test_media_shapes(self):
        for kind in ("audio", "document", "photo", "animation", "voice_note", "video_note", "sticker"):
            payload = up.content(kind, self.path, {}, {}, None)
            self.assertEqual(payload[kind][kind]["@type"], "inputFileLocal")

    async def test_status_error_and_public_log_group(self):
        self.status.edit.side_effect = RuntimeError("status unavailable")
        self.bot.call.side_effect = [
            {}, {"id": 17}, {"type": {"@type": "chatTypeSupergroup"}, "id": -1001234567890},
            {"id": 18}]
        with patch.object(up.td, "client", return_value=self.bot):
            await up.upload(self.msg, self.path, 123, None, "", None, self.status, "@logchannel")
        self.bot.call.assert_any_await("searchPublicChat", username="logchannel")
        self.assertEqual(self.bot.call.await_args.kwargs["chat_id"], -1001234567890)
