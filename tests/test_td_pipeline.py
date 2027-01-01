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
    async def test_saved_message_to_shuklalib(self):
        package = ModuleType("devgagan")
        package.__path__ = [str(Path(__file__).resolve().parents[1] / "devgagan")]
        package.sex = MagicMock(send_message=AsyncMock(), send_file=AsyncMock())
        package.sex.on.side_effect = lambda *_: lambda fn: fn
        package.app = MagicMock(edit_message_text=AsyncMock(), send_message=AsyncMock())
        package.app.on_message.side_effect = lambda *_: lambda fn: fn
        package.app.on_callback_query.side_effect = lambda *_: lambda fn: fn
        config = SimpleNamespace(API_ID=1, API_HASH="hash", MONGO_DB="mongodb://localhost",
                                 OWNER_ID=[], LOG_GROUP=-1001234567890, STRING=None,
                                 FREEMIUM_LIMIT=2, PREMIUM_LIMIT=3, WEBSITE_URL="", AD_API="")
        with patch.dict("sys.modules", {"devgagan": package, "config": config}), \
                patch("pymongo.MongoClient"), tempfile.TemporaryDirectory() as tmp:
            from devgagan.core import get_func as pipeline
            from devgagan.modules import login, main
            decision = asyncio.get_running_loop().create_future()
            login._pending[22] = (10, "nonce", decision)
            query = SimpleNamespace(from_user=SimpleNamespace(id=10), data="link_yes_nonce",
                                    answer=AsyncMock(), message=AsyncMock())
            await login.confirm_account(package.app, query)
            self.assertFalse(decision.done())
            query.from_user.id = 22
            query.data = "link_yes_stale"
            await login.confirm_account(package.app, query)
            self.assertFalse(decision.done())
            query.data = "link_yes_nonce"
            await login.confirm_account(package.app, query)
            self.assertTrue(decision.result())
            login._pending.clear()
            bot = pipeline.telegram_bot
            bot.db.get_protected_channels = lambda: set()
            settings = {"upload_method": "Telethon", "rename_tag": "new", "custom_caption": "tag"}
            bot.db.get_user_data = lambda uid, key, default: settings.get(key, default)
            pipeline.fast_upload = AsyncMock()
            source = pipeline.td.TDClient.__new__(pipeline.td.TDClient)
            source.account_id = 10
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

            event = SimpleNamespace(sender_id=10, data=b"tdlib", edit=AsyncMock())
            bot.db.save_user_data = lambda uid, key, value: settings.update({key: value})
            await pipeline.callback_query_handler(event)
            self.assertEqual(settings["upload_method"], "TDLib")
            del settings["upload_method"]  # Exercise the default in both menu and delivery.
            event.data = b"uploadmethod"
            await pipeline.callback_query_handler(event)
            buttons = event.edit.await_args.kwargs["buttons"]
            self.assertEqual([getattr(row[0], "type", row[0]).data for row in buttons], [b"pyrogram", b"telethon", b"tdlib"])
            self.assertIn("✅", buttons[2][0].text)
            source.account_id = 22
            source.call.side_effect = [
                {"id": 22},
                {"id": 42 << 20, "chat_id": 22, "content": {"@type": "messageDocument",
                 "document": {"document": {"id": 7, "size": 4}, "file_name": "file.pdf"}}},
                {"local": {"path": str(path), "downloaded_size": 4, "is_downloading_completed": True}},
                {},
            ]
            with patch.object(pipeline.td, "account", account), patch.object(pipeline.td_upload, "upload") as upload:
                await main.get_msg(True, 10, 3, "https://t.me/me/42", 0, None)
                upload.assert_awaited_once()
                self.assertEqual(Path(upload.await_args.args[1]).name, "file new.pdf")
                self.assertEqual(upload.await_args.args[-1], config.LOG_GROUP)

                source.call.assert_any_await("getChat", chat_id=22)
                self.assertEqual(upload.await_args.args[2], 10)

            delivered = SimpleNamespace(chat=SimpleNamespace(id=10),
                                        copy=AsyncMock(side_effect=pipeline.PeerIdInvalid()))
            with self.assertLogs(level="ERROR"):
                await pipeline.copy_to_log(delivered)
            delivered.copy.assert_awaited_once_with(config.LOG_GROUP)

            package.app.send_message.reset_mock()
            source.call.side_effect = [{"id": 22}, pipeline.td.MessageUnavailable()]
            with patch.object(pipeline.td, "account", account):
                await main.get_msg(True, 10, 4, "https://t.me/me/42", 0, None)
            self.assertNotIn("/login", package.app.send_message.await_args.args[1])
            self.assertIn("42", package.app.send_message.await_args.args[1])
