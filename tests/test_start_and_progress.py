"""Offline tests for /start redesign, styled buttons, owner guards, and smooth progress."""
import importlib.util
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

root = Path(__file__).resolve().parents[1] / "devgagan"


def load_module(name, path, modules=None):
    spec = importlib.util.spec_from_file_location(name, root / path)
    mod = importlib.util.module_from_spec(spec)
    with patch.dict("sys.modules", modules or {}):
        spec.loader.exec_module(mod)
    return mod


class _Filter:
    def __and__(self, other):
        return self


class _ParseMode:
    HTML = "HTML"


class _MessageNotModified(Exception):
    pass


class _Button:
    def __init__(self, text, callback_data=None, url=None):
        self.text = text
        self.callback_data = callback_data
        self.url = url


class _Markup:
    def __init__(self, keyboard):
        self.inline_keyboard = keyboard


class _BotCommand:
    def __init__(self, command, description):
        self.command = command
        self.description = description


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.prog = load_module("prog_test", "core/progress.py")

    def test_humanbytes_and_duration(self):
        self.assertEqual(self.prog.humanbytes(0), "0 B")
        self.assertEqual(self.prog.humanbytes(512), "512 B")
        self.assertEqual(self.prog.humanbytes(1024 * 1024), "1.00 MB")
        self.assertEqual(self.prog.format_duration(0), "0s")
        self.assertEqual(self.prog.format_duration(65), "1m 5s")
        self.assertEqual(self.prog.format_duration(-1), "--")

    def test_tracker_throttle_smoothing_and_backoff(self):
        tracker = self.prog.ProgressTracker(interval=3.0)
        key = (1, 2)
        self.assertTrue(tracker.should_update(key, 100, 1000, now=101.0))
        text1 = tracker.render("DL", 100, 1000, 100.0, key=key, now=101.0)
        self.assertIn("10.0%", text1)
        self.assertIn("100 B / 1000 B", text1)
        # Before 3s elapsed -> throttled
        self.assertFalse(tracker.should_update(key, 200, 1000, now=102.5))
        # After 3s elapsed -> allowed
        self.assertTrue(tracker.should_update(key, 400, 1000, now=104.5))
        text2 = tracker.render("DL", 400, 1000, 100.0, key=key, now=104.5)
        self.assertIn("40.0%", text2)
        # Backoff suppresses intermediate edits, not final 100%
        tracker.record_backoff(key, 10.0, now=105.0)
        self.assertFalse(tracker.should_update(key, 500, 1000, now=110.0))
        self.assertTrue(tracker.should_update(key, 1000, 1000, now=110.0))
        # Clamps over 100% and clears state
        text_done = tracker.render("DL", 1200, 1000, 100.0, key=key, now=110.0)
        self.assertIn("100.0%", text_done)
        self.assertNotIn(key, tracker._state)


class UiAndStartTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.app = MagicMock(
            send_message=AsyncMock(),
            edit_message_text=AsyncMock(),
            set_bot_commands=AsyncMock(),
            get_messages=AsyncMock(side_effect=AssertionError("Must not fetch external channel!")),
        )
        self.app.on_message.side_effect = lambda *_: lambda fn: fn
        self.app.on_callback_query.side_effect = lambda *_: lambda fn: fn
        self.db = AsyncMock()
        self.db.get_data.return_value = None
        self.td = load_module("td_ui_test", "core/td_download.py")
        self.prog = load_module("prog_ui_test", "core/progress.py")
        fake_aiohttp = ModuleType("aiohttp")
        self.ui = load_module("ui_test", "core/ui.py", {"aiohttp": fake_aiohttp})
        self.filters = Obj(private=_Filter(), command=lambda *_: _Filter(), regex=lambda *_: _Filter())
        self.pyrogram = Obj(Client=object, filters=self.filters)
        self.pyrogram_enums = Obj(ParseMode=_ParseMode)
        self.pyrogram_errors = Obj(MessageNotModified=_MessageNotModified)
        self.pyrogram_types = Obj(
            InlineKeyboardButton=_Button,
            InlineKeyboardMarkup=_Markup,
            BotCommand=_BotCommand,
        )
        self.config = Obj(API_ID=1, API_HASH="hash", BOT_TOKEN="", OWNER_ID=[99],
                          MONGO_DB="mongodb://localhost", WEBSITE_URL="example.com", AD_API="key", LOG_GROUP=0)
        self.main_stub = Obj(users_loop={}, batch_link=AsyncMock())
        self.plans_db_stub = Obj(check_premium=AsyncMock(return_value=None), premium_users=AsyncMock(return_value=[]))
        self.users_db_stub = Obj(get_users=AsyncMock(return_value=[]))
        self.start_modules = {
            "config": self.config,
            "pyrogram": self.pyrogram,
            "pyrogram.enums": self.pyrogram_enums,
            "pyrogram.errors": self.pyrogram_errors,
            "pyrogram.types": self.pyrogram_types,
            "devgagan": Obj(app=self.app),
            "devgagan.core": Obj(td_download=self.td),
            "devgagan.core.func": Obj(),
            "devgagan.core.progress": self.prog,
            "devgagan.core.ui": self.ui,
            "devgagan.core.mongo": Obj(db=self.db),
            "devgagan.core.mongo.plans_db": self.plans_db_stub,
            "devgagan.core.mongo.users_db": self.users_db_stub,
            "devgagan.modules": Obj(main=self.main_stub),
            "devgagan.modules.main": self.main_stub,
        }
        self.start = load_module("start_test", "modules/start.py", self.start_modules)

    def test_btn_styles_and_pyrogram_conversion(self):
        b = self.ui.btn("Login", callback_data="ui_login", style="success")
        self.assertEqual(b["style"], "success")
        invalid = self.ui.btn("X", callback_data="x", style="neon")
        self.assertNotIn("style", invalid)
        with patch.dict("sys.modules", {"pyrogram.types": self.pyrogram_types}):
            markup = self.ui.to_pyrogram_markup([[b, invalid]])
        self.assertEqual(markup.inline_keyboard[0][0].text, "Login")
        self.assertEqual(markup.inline_keyboard[0][0].callback_data, "ui_login")

    async def test_send_styled_falls_back_to_pyrogram(self):
        with patch.dict("sys.modules", {
            "config": self.config,
            "pyrogram.enums": self.pyrogram_enums,
            "pyrogram.types": self.pyrogram_types,
        }):
            await self.ui.send_styled(self.app, 10, "<b>Hi</b>", [[self.ui.btn("Go", callback_data="go", style="primary")]])
        self.app.send_message.assert_awaited_once()
        self.assertEqual(self.app.send_message.await_args.kwargs["parse_mode"], "HTML")

    async def test_home_view_buttons_and_owner_gate(self):
        with patch.dict("sys.modules", self.start_modules), \
                patch.object(Path, "home", return_value=self.home), \
                patch.dict("sys.modules", {"devgagan.modules.shrink": Obj(is_user_verified=AsyncMock(return_value=False))}):
            text, rows = await self.start.build_home_view(10, "<b>Ali</b>")
        self.assertIn("&lt;b&gt;Ali&lt;/b&gt;", text)
        flat = [item for row in rows for item in row]
        self.assertEqual(next(b for b in flat if b["callback_data"] == "ui_login")["style"], "success")
        self.assertFalse(any(b["callback_data"] == "ui_owner" for b in flat))

        # Logged-in owner with active batch sees Logout (danger), Cancel Batch (danger), Owner Panel
        self.db.get_data.return_value = {"session": "tdlib", "td_account_id": 99}
        self.main_stub.users_loop[99] = "batch"
        with patch.dict("sys.modules", self.start_modules), patch.object(Path, "home", return_value=self.home):
            self.td.user_path(99).mkdir(parents=True)
            text, rows = await self.start.build_home_view(99, "Boss")
        flat = [item for row in rows for item in row]
        self.assertIn("Connected", text)
        self.assertIn("Owner", text)
        self.assertEqual(next(b for b in flat if b["callback_data"] == "ui_logout")["style"], "danger")
        self.assertEqual(next(b for b in flat if b["callback_data"] == "ui_cancel")["style"], "danger")
        self.assertTrue(any(b["callback_data"] == "ui_owner" for b in flat))

    async def test_non_owner_blocked_from_owner_callbacks(self):
        query = Obj(
            data="ui_setcmds",
            from_user=Obj(id=10, first_name="User"),
            message=Obj(id=5, chat=Obj(id=10), reply=AsyncMock(), reply_text=AsyncMock()),
            answer=AsyncMock(),
        )
        with patch.dict("sys.modules", self.start_modules):
            await self.start.handle_ui_callback(self.app, query)
        self.app.set_bot_commands.assert_not_awaited()
        query.answer.assert_awaited_once_with("Not authorized.", show_alert=True)

    async def test_start_command_does_not_fetch_external_channel(self):
        motor_stub = Obj(AsyncIOMotorClient=MagicMock(return_value={"telegram_bot": {"tokens": AsyncMock()}}))
        shrink_modules = {
            **self.start_modules,
            "requests": ModuleType("requests"),
            "aiohttp": ModuleType("aiohttp"),
            "motor": ModuleType("motor"),
            "motor.motor_asyncio": motor_stub,
            "devgagan.modules.start": self.start,
        }
        shrink = load_module("shrink_test", "modules/shrink.py", shrink_modules)
        msg = Obj(id=1, chat=Obj(id=10), from_user=Obj(id=10, first_name="Raj"), command=["start"], reply=AsyncMock())
        with patch.dict("sys.modules", shrink_modules), \
                patch.object(Path, "home", return_value=self.home), \
                patch.object(self.start, "send_home", AsyncMock()) as send_home:
            await shrink.token_handler(self.app, msg)
        self.app.get_messages.assert_not_awaited()
        send_home.assert_awaited_once_with(self.app, msg)

    async def test_ui_login_uses_clicking_user_not_bot(self):
        login_stub = Obj(generate_session=AsyncMock())
        query = Obj(
            data="ui_login",
            from_user=Obj(id=42, first_name="Alice"),
            message=Obj(id=7, chat=Obj(id=42), from_user=Obj(id=999, first_name="Bot"),
                        reply=AsyncMock(), reply_text=AsyncMock()),
            answer=AsyncMock(),
        )
        with patch.dict("sys.modules", {**self.start_modules, "devgagan.modules.login": login_stub}):
            await self.start.handle_ui_callback(self.app, query)
            await self.start._bg_tasks.copy().pop() if self.start._bg_tasks else None
        passed_msg = login_stub.generate_session.await_args.args[1]
        self.assertEqual(passed_msg.from_user.id, 42)
