"""Exercise the real handlers without starting Telegram or connecting to MongoDB."""
import asyncio
import importlib.util
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


@unittest.skipUnless(importlib.util.find_spec("pyrogram"), "Install requirements.txt")
class Pipeline(unittest.IsolatedAsyncioTestCase):
    async def test_saved_message_to_spylib(self):
        package = ModuleType("devgagan")
        package.__path__ = [str(Path(__file__).resolve().parents[1] / "devgagan")]
        package.sex = MagicMock(send_message=AsyncMock(), send_file=AsyncMock())
        package.app = MagicMock(edit_message_text=AsyncMock(), send_message=AsyncMock())
        config = SimpleNamespace(API_ID=1, API_HASH="hash", MONGO_DB="mongodb://localhost",
                                 OWNER_ID=[], CHANNEL_ID=0, LOG_GROUP=-1001234567890, STRING=None,
                                 FREEMIUM_LIMIT=2, PREMIUM_LIMIT=3, WEBSITE_URL="", AD_API="")
        with patch.dict("sys.modules", {"devgagan": package, "config": config}), \
                patch("pymongo.MongoClient"), tempfile.TemporaryDirectory() as tmp:
            from devgagan.core import get_func as pipeline
            from devgagan.modules import login, main
            self.assertTrue(callable(login.generate_session))
            bot = pipeline.telegram_bot
            bot.db.get_protected_channels = lambda: set()
            settings = {"upload_method": "Telethon", "rename_tag": "new", "custom_caption": "tag"}
            bot.db.get_user_data = lambda uid, key, default: settings.get(key, default)
            pipeline.fast_upload = AsyncMock()
            source = pipeline.td.TDClient.__new__(pipeline.td.TDClient)
            source.locks = [asyncio.Lock()]
            path = Path(tmp) / "video"
            path.write_bytes(b"test")
            source.call = AsyncMock(side_effect=[
                {"id": 10},
                {"id": 44 << 20, "chat_id": 10, "content": {"@type": "messageVideo",
                 "caption": {"text": "hello"}, "video": {"video": {"id": 6, "size": 4},
                 "file_name": "film.mp4", "width": 300, "height": 200}}},
                {"local": {"path": str(path), "downloaded_size": 4, "is_downloading_completed": True}},
                {},
            ])

            @asynccontextmanager
            async def account(uid):
                self.assertEqual(uid, 10)
                yield source

            with patch.object(pipeline.td, "account", account), patch.object(pipeline, "screenshot", AsyncMock(), create=True):
                await main.get_msg(True, 10, 2, "tg://openmessage?user_id=me&message_id=42",
                                   2, SimpleNamespace(chat=SimpleNamespace(id=10)))
            pipeline.fast_upload.assert_awaited_once()
            self.assertEqual(pipeline.fast_upload.await_args.kwargs["name"], "film new.mp4")
            sent = package.sex.send_file.await_args_list
            self.assertEqual([item.args[0] for item in sent], [10, config.LOG_GROUP])
            self.assertEqual(sent[0].kwargs["caption"], "hello\n\ntag")
            self.assertFalse(Path(pipeline.fast_upload.await_args.args[1]).exists())
