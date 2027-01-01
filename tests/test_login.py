"""Offline tests for the /login conversation handler."""
import importlib.util
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

root = Path(__file__).resolve().parents[1] / "devgagan"


def load_module(name, path, modules=None):
    spec = importlib.util.spec_from_file_location(name, root / path)
    mod = importlib.util.module_from_spec(spec)
    with patch.dict("sys.modules", modules or {}):
        spec.loader.exec_module(mod)
    return mod


td = load_module("td_login_test", "core/td_download.py")


class _Filter:
    def __and__(self, other):
        return self


class ListenerTimeout(Exception):
    pass


class LoginHandler(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = MagicMock(ask=AsyncMock())
        self.app.on_message.side_effect = lambda *_: lambda fn: fn
        self.db = AsyncMock()
        self.db.get_data.return_value = None
        filters = Obj(
            private=_Filter(),
            command=lambda *_: _Filter(),
            text=object(),
        )
        pyrogram = Obj(filters=filters)
        pyrogram_errors = Obj(ListenerTimeout=ListenerTimeout)
        modules = {
            "pyrogram": pyrogram,
            "pyrogram.errors": pyrogram_errors,
            "devgagan": Obj(app=self.app),
            "devgagan.core": Obj(td_download=td),
            "devgagan.core.mongo": Obj(db=self.db),
        }
        self.login = load_module("login_handler_test", "modules/login.py", modules)
        self.message = Obj(from_user=Obj(id=10), reply=AsyncMock())

    async def test_no_approve_handler(self):
        self.assertFalse(hasattr(self.login, "approve_account"))
        self.assertFalse(hasattr(self.login, "confirm_account"))
        self.assertFalse(hasattr(self.login, "_pending"))

    async def test_phone_code_and_2fa_flow(self):
        pw_msg = Obj(text="my pass", delete=AsyncMock())
        self.app.ask.side_effect = [
            Obj(text="+919876543210"),
            Obj(text="1 2 3 4 5"),
            pw_msg,
        ]
        client = td.TDClient.__new__(td.TDClient)
        client.call = AsyncMock(side_effect=[
            {"@type": "authorizationStateWaitPhoneNumber"}, {},
            {"@type": "authorizationStateWaitCode"}, {},
            {"@type": "authorizationStateWaitPassword"}, {},
            {"@type": "authorizationStateReady"}, {"id": 22},
        ])
        client.close = AsyncMock()
        config = Obj(API_ID=1, API_HASH="hash")
        with patch.dict("sys.modules", {"config": config, "devgagan.core.mongo": Obj(db=self.db)}), \
                patch.object(Path, "home", return_value=self.root), \
                patch.object(td, "TDClient", return_value=client):
            await self.login.generate_session(self.app, self.message)

        prompts = [call.args[1] for call in self.app.ask.await_args_list]
        self.assertEqual(prompts, [
            "Enter your phone number with country code.",
            "Enter your Telegram login code.",
            "Enter your two-step verification password.",
        ])
        client.call.assert_any_await("setAuthenticationPhoneNumber", phone_number="+919876543210")
        client.call.assert_any_await("checkAuthenticationCode", code="12345")
        client.call.assert_any_await("checkAuthenticationPassword", password="my pass")
        pw_msg.delete.assert_awaited_once()
        self.db.set_session.assert_awaited_once_with(10, 22)
        self.message.reply.assert_awaited_with("✅ Logged in successfully!")

    async def test_phone_and_code_without_2fa(self):
        self.app.ask.side_effect = [
            Obj(text="+91 98765 43210"),
            Obj(text="1 2 3 4 5"),
        ]
        client = td.TDClient.__new__(td.TDClient)
        client.call = AsyncMock(side_effect=[
            {"@type": "authorizationStateWaitPhoneNumber"}, {},
            {"@type": "authorizationStateWaitCode"}, {},
            {"@type": "authorizationStateReady"}, {"id": 10},
        ])
        client.close = AsyncMock()
        config = Obj(API_ID=1, API_HASH="hash")
        with patch.dict("sys.modules", {"config": config, "devgagan.core.mongo": Obj(db=self.db)}), \
                patch.object(Path, "home", return_value=self.root), \
                patch.object(td, "TDClient", return_value=client):
            await self.login.generate_session(self.app, self.message)

        self.assertEqual(self.app.ask.await_count, 2)
        client.call.assert_any_await("setAuthenticationPhoneNumber", phone_number="+919876543210")
        client.call.assert_any_await("checkAuthenticationCode", code="12345")
        self.message.reply.assert_awaited_with("✅ Logged in successfully!")

    async def test_cancel_during_login(self):
        self.app.ask.return_value = Obj(text="/cancel")
        client = td.TDClient.__new__(td.TDClient)
        client.call = AsyncMock(return_value={"@type": "authorizationStateWaitPhoneNumber"})
        client.close = AsyncMock()
        config = Obj(API_ID=1, API_HASH="hash")
        with patch.dict("sys.modules", {"config": config, "devgagan.core.mongo": Obj(db=self.db)}), \
                patch.object(Path, "home", return_value=self.root), \
                patch.object(td, "TDClient", return_value=client):
            await self.login.generate_session(self.app, self.message)

        client.close.assert_any_await(logout=True)
        self.db.clear_session_record.assert_awaited_once_with(10)
        self.message.reply.assert_awaited_with("Login cancelled.")

    async def test_already_logged_in_reports_clearly(self):
        client = td.TDClient.__new__(td.TDClient)
        client.call = AsyncMock(side_effect=[
            {"@type": "authorizationStateReady"}, {"id": 10},
        ])
        client.close = AsyncMock()
        config = Obj(API_ID=1, API_HASH="hash")
        with patch.dict("sys.modules", {"config": config, "devgagan.core.mongo": Obj(db=self.db)}), \
                patch.object(Path, "home", return_value=self.root), \
                patch.object(td, "TDClient", return_value=client):
            await self.login.generate_session(self.app, self.message)

        self.app.ask.assert_not_awaited()
        self.message.reply.assert_awaited_with("✅ Already logged in! Use /logout first to switch accounts.")

    async def test_cancel_at_password_does_not_delete_cancel_message(self):
        cancel_msg = Obj(text="/cancel", delete=AsyncMock())
        self.app.ask.side_effect = [
            Obj(text="+919876543210"),
            Obj(text="1 2 3 4 5"),
            cancel_msg,
        ]
        client = td.TDClient.__new__(td.TDClient)
        client.call = AsyncMock(side_effect=[
            {"@type": "authorizationStateWaitPhoneNumber"}, {},
            {"@type": "authorizationStateWaitCode"}, {},
            {"@type": "authorizationStateWaitPassword"},
        ])
        client.close = AsyncMock()
        config = Obj(API_ID=1, API_HASH="hash")
        with patch.dict("sys.modules", {"config": config, "devgagan.core.mongo": Obj(db=self.db)}), \
                patch.object(Path, "home", return_value=self.root), \
                patch.object(td, "TDClient", return_value=client):
            await self.login.generate_session(self.app, self.message)

        cancel_msg.delete.assert_not_awaited()
        self.db.clear_session_record.assert_awaited_once_with(10)
        self.message.reply.assert_awaited_with("Login cancelled.")

    async def test_logout_blocked_while_locked(self):
        lock = td.user_lock(10)
        await lock.acquire()
        try:
            await self.login.clear_db(self.app, self.message)
        finally:
            lock.release()
        self.db.remove_session.assert_not_awaited()
        self.message.reply.assert_awaited_with(
            "A login or download is in progress. Send /cancel first, then run /logout.")
