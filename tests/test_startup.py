import importlib
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock, patch

import vkbottle.bot


def test_registration_before_polling(tmp_path: Path) -> None:
    for name, value in {
        "adress": {},
        "orders": {},
        "users": {"users": []},
        "vegetables": [],
    }.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")

    events: list[str] = []

    def record(kind: str) -> Callable:
        def register(handler: Callable) -> Callable:
            events.append(f"{kind} {handler.__module__}.{handler.__name__}")
            return handler

        return register

    bot = Mock()
    bot.on.message.return_value.side_effect = record("message")
    bot.on.raw_event.return_value.side_effect = record("raw_event")
    bot.loop_wrapper.interval.return_value.side_effect = record("interval")
    bot.run_forever.side_effect = lambda: events.append("run_forever")

    def create_bot(*, token: str) -> Mock:
        assert token == "startup-fixture"
        events.append("Bot")
        return bot

    env = dict(
        APP_ENV="test",
        VK_TOKEN="startup-fixture",
        VK_ADMIN_IDS="1",
        BOT_DATA_DIR=str(tmp_path),
    )
    app_modules = {
        "main",
        "loader",
        "reminders",
        "handlers",
        "services",
        "states",
        "keyboards",
        "storage",
        "settings",
    }
    with patch.dict(sys.modules), patch.dict(os.environ, env, clear=True):
        for name in tuple(sys.modules):
            if name.partition(".")[0] in app_modules:
                del sys.modules[name]
        settings = importlib.import_module("settings")
        with (
            patch.object(settings, "PROJECT_DIR", tmp_path),
            patch.object(vkbottle.bot, "Bot", create_bot),
        ):
            importlib.import_module("main")

    bot.loop_wrapper.interval.assert_called_once_with(minutes=1)
    assert events == [
        "Bot",
        "interval reminders.reminders_scheduler",
        "message handlers.order.start_handler",
        "message handlers.order.choice_of_pizzeria",
        "message handlers.order.quantity_handler",
        "raw_event handlers.order.send_cart",
        "raw_event handlers.order.send_order",
        "raw_event handlers.order.quantity",
        "raw_event handlers.order.pagination",
        "message handlers.admin.create_pizzeria",
        "message handlers.admin.create_handler",
        "message handlers.admin.delete_pizzeria",
        "message handlers.admin.delete_handler",
        "message handlers.admin.show_stat",
        "message handlers.admin.clear_stat",
        "raw_event handlers.admin.send_answer",
        "run_forever",
    ]
