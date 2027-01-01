"""Offline tests for the bot handlers and MongoDB startup."""
import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from dns.resolver import NXDOMAIN
from pymongo.errors import ConfigurationError, AutoReconnect

root = Path(__file__).resolve().parents[1] / "devgagan"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, root / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


startup = load_module("startup", "core/mongo/startup.py")
td = load_module("td", "core/td_download.py")


class Startup(unittest.IsolatedAsyncioTestCase):
    async def test_transient_dns_and_reconnect(self):
        collection = AsyncMock()
        error = ConfigurationError("DNS resolution failed")
        error.__cause__ = NXDOMAIN()
        collection.create_index.side_effect = [error, AutoReconnect(), "expires_at_1"]
        with patch.object(startup.asyncio, "sleep") as sleep, self.assertLogs(level="WARNING"):
            await startup.ensure_token_index(collection)
        self.assertEqual(sleep.await_count, 2)
        collection.create_index.assert_awaited_with("expires_at", expireAfterSeconds=0)

    async def test_retries_bounded(self):
        collection = AsyncMock()
        collection.create_index.side_effect = AutoReconnect()
        with patch.object(startup.asyncio, "sleep"), self.assertLogs(level="WARNING"):
            with self.assertRaisesRegex(RuntimeError, "MONGO_DB"):
                await startup.ensure_token_index(collection)
        self.assertEqual(collection.create_index.await_count, 4)

    async def test_invalid_config_fails_immediately(self):
        collection = AsyncMock()
        collection.create_index.side_effect = ConfigurationError("invalid option")
        with self.assertRaises(ConfigurationError):
            await startup.ensure_token_index(collection)
        collection.create_index.assert_awaited_once()


class Requests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app = MagicMock(ask=AsyncMock(), send_message=AsyncMock())
        self.app.on_message.side_effect = lambda *_: lambda fn: fn
        self.message = SimpleNamespace(chat=SimpleNamespace(id=12), reply=AsyncMock())
        self.get_msg = AsyncMock()
        self.progress = AsyncMock()
        self.app.send_message.return_value = self.progress
        modules = {
            "devgagan": SimpleNamespace(app=self.app),
            "devgagan.core": SimpleNamespace(td_download=td),
            "devgagan.core.get_func": SimpleNamespace(get_msg=self.get_msg),
            "devgagan.core.func": SimpleNamespace(chk_user=AsyncMock(return_value=0)),
            "devgagan.core.mongo": SimpleNamespace(db=AsyncMock()),
            "devgagan.modules.shrink": SimpleNamespace(is_user_verified=AsyncMock()),
            "config": SimpleNamespace(FREEMIUM_LIMIT=2, PREMIUM_LIMIT=10, OWNER_ID=[]),
        }
        with patch.dict("sys.modules", modules):
            self.main = load_module("handler", "modules/main.py")
        self.main.has_td_session = AsyncMock(return_value=True)

    async def test_batch_counts_non_text_and_optional_pin(self):
        self.app.ask.side_effect = [SimpleNamespace(text=None, caption=None),
                                    SimpleNamespace(text="https://t.me/c/123/42"),
                                    SimpleNamespace(text=None), SimpleNamespace(text="3")]
        self.get_msg.side_effect = ["sent", "skipped", "failed"]
        self.progress.pin.side_effect = self.main.RPCError()
        with patch.object(self.main.asyncio, "sleep"):
            await self.main.batch_link(None, self.message)
        self.assertEqual([call.args[4] for call in self.get_msg.await_args_list], [0, 1, 2])
        self.assertIn("Sent 1 · Skipped 1 · Failed 1 · Remaining 0",
                      self.progress.edit_text.await_args.args[0])
        self.assertFalse(self.main.users_loop)

    async def test_bad_peer_stops_batch(self):
        self.app.ask.side_effect = [SimpleNamespace(text="https://t.me/news/1"), SimpleNamespace(text="4")]
        self.get_msg.return_value = "stop"
        await self.main.batch_link(None, self.message)
        self.get_msg.assert_awaited_once()
        self.assertIn("Failed 1 · Remaining 3", self.progress.edit_text.await_args.args[0])
        self.assertFalse(self.main.interval_set)

    async def test_cancel_while_waiting(self):
        self.app.ask.return_value = SimpleNamespace(text="/cancel")
        await self.main.batch_link(None, self.message)
        self.message.reply.assert_awaited_with("Batch cancelled.")
        self.get_msg.assert_not_awaited()
        self.assertFalse(self.main.users_loop)

    async def test_failed_single_has_no_cooldown(self):
        self.message.text = "https://t.me/news/42"
        self.message.matches = None
        self.get_msg.return_value = "failed"
        await self.main.single_link(None, self.message)
        self.get_msg.assert_awaited_once()
        self.assertFalse(self.main.interval_set)
        self.assertFalse(self.main.users_loop)

    async def test_rate_limit_after_delivery_reports_remaining(self):
        self.app.ask.side_effect = [SimpleNamespace(text="https://t.me/news/1"), SimpleNamespace(text="4")]
        self.get_msg.side_effect = ["sent", td.FloodLimit("Slow down")]
        with patch.object(self.main.asyncio, "sleep"):
            await self.main.batch_link(None, self.message)
        self.assertEqual(self.get_msg.await_count, 2)
        self.assertIn("Sent 1 · Skipped 0 · Failed 0 · Remaining 3", self.progress.edit_text.await_args.args[0])
        self.assertIn(12, self.main.interval_set)
