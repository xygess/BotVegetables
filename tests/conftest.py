import importlib
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from vkbottle.dispatch.dispenser.builtin import BuiltinStateDispenser
from vkbottle.framework.labeler.bot import BotLabeler


@pytest.fixture
def app(tmp_path, monkeypatch):
    for name, value in {
        "orders": {
            "0": {
                "status": "pending",
                "pizzeria": "А",
                "cart": {"Лук": 1},
                "user_id": 25,
            }
        },
        "adress": {"0": "А"},
        "vegetables": ["Лук"],
        "users": {"users": []},
    }.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    bot = Mock()
    bot.state_dispenser = BuiltinStateDispenser()
    bot.api.messages = AsyncMock()
    bot.on = BotLabeler()
    bot.loop_wrapper.interval.return_value = lambda handler: handler
    with patch.dict(sys.modules, loader=SimpleNamespace(adm=[10], bot=bot)):
        settings = importlib.import_module("settings")
        monkeypatch.setattr(
            settings, "get_settings", lambda: SimpleNamespace(data_dir=tmp_path)
        )
        yield SimpleNamespace(
            reminders=importlib.import_module("reminders"),
            admin=importlib.import_module("handlers.admin"),
            order=importlib.import_module("handlers.order"),
            storage=importlib.import_module("storage"),
            states=importlib.import_module("states").SuperStates,
            fsm=bot.state_dispenser,
            messages=bot.api.messages,
            raw=bot.on.raw_event_view,
            api=bot.api,
        )
