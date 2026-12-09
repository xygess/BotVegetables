import importlib
import json
import sys
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from vkbottle.dispatch.dispenser.builtin import BuiltinStateDispenser
from vkbottle.framework.labeler.bot import BotLabeler

pytestmark = pytest.mark.asyncio

ORDER = {"status": "pending", "pizzeria": "А", "cart": {"Лук": 1}, "user_id": 25}
DRAFT = {"pizzeria": "А", "cart": {"Лук": 0}, "page": 0, "current_product": None}


@pytest.fixture
def app(tmp_path, monkeypatch):
    for name, value in {
        "orders": {"0": ORDER},
        "adress": {"0": "А"},
        "vegetables": ["Лук"],
        "users": {"users": []},
    }.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    bot = Mock()
    bot.state_dispenser = BuiltinStateDispenser()
    bot.api.messages = AsyncMock()
    bot.on = BotLabeler()
    with patch.dict(sys.modules, loader=SimpleNamespace(adm=[10], bot=bot)):
        settings = importlib.import_module("settings")
        monkeypatch.setattr(
            settings, "get_settings", lambda: SimpleNamespace(data_dir=tmp_path)
        )
        yield SimpleNamespace(
            admin=importlib.import_module("handlers.admin"),
            order=importlib.import_module("handlers.order"),
            storage=importlib.import_module("storage"),
            states=importlib.import_module("states").SuperStates,
            fsm=bot.state_dispenser,
            messages=bot.api.messages,
            raw=bot.on.raw_event_view,
            api=bot.api,
        )


def message(sender=10, peer=10, text="Б"):
    return SimpleNamespace(from_id=sender, peer_id=peer, text=text, answer=AsyncMock())


def callback(app, payload, sender=10, peer=10, cmid=1):
    return SimpleNamespace(
        object=SimpleNamespace(
            payload=payload,
            user_id=sender,
            peer_id=peer,
            event_id="test",
            conversation_message_id=cmid,
        ),
        ctx_api=SimpleNamespace(messages=app.messages),
    )


@pytest.mark.parametrize(
    "handler",
    [
        "create_pizzeria",
        "delete_pizzeria",
        "create_handler",
        "delete_handler",
        "show_stat",
        "clear_stat",
    ],
)
async def test_admin_message_denied(app, handler):
    await app.fsm.set(
        10, app.states.DELETE if "delete" in handler else app.states.CREATE
    )
    before = await app.fsm.get(10)
    msg = message(sender=99, text="А")
    await getattr(app.admin, handler)(msg)
    assert app.storage.read_order() == {"0": ORDER}
    assert app.storage.read_pizzeria() == ["А"]
    assert await app.fsm.get(10) == before
    for call in msg.answer.await_args_list:
        assert all(
            term not in call.args[0]
            for term in ("ИТОГО", "Сводка", "Введите", "успешно")
        )


async def test_admin_message_flow(app):
    msg = message()
    await app.admin.create_pizzeria(msg)
    assert (await app.fsm.get(10)).state == app.states.CREATE
    await app.admin.create_handler(msg)
    assert app.storage.read_pizzeria() == ["А", "Б"]
    await app.admin.delete_pizzeria(msg)
    assert (await app.fsm.get(10)).state == app.states.DELETE
    await app.admin.delete_handler(msg)
    assert app.storage.read_pizzeria() == ["А"]
    app.storage.write_order({"0": dict(ORDER, status="approve")})
    await app.admin.show_stat(msg)
    assert "Лук - 1 кг" in msg.answer.await_args.args[0]
    await app.admin.clear_stat(msg)
    assert app.storage.read_order()["0"]["status"] == "history"


@pytest.mark.parametrize("action", ["approve", "decline"])
@pytest.mark.parametrize("sender,peer,allowed", [(99, 10, False), (10, 99, True)])
async def test_decision_by_sender(app, action, sender, peer, allowed):
    event = callback(
        app, {"cmd": "approve", "action": action, "order_id": 0}, sender, peer
    )
    await app.admin.send_answer(event)
    assert app.storage.read_order() == {
        "0": dict(ORDER, status=action if allowed else "pending")
    }
    recipients = [c.kwargs["peer_id"] for c in app.messages.send.await_args_list]
    assert (ORDER["user_id"] in recipients) == allowed
    app.messages.send_message_event_answer.assert_awaited_once_with(
        event_id="test", user_id=sender, peer_id=peer
    )


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"cmd": "approve"},
        {"cmd": "approve", "order_id": 0},
        {"cmd": "other", "action": "approve", "order_id": 0},
        *[
            {"cmd": "approve", "action": "approve", "order_id": v}
            for v in (1, False, "0", [], -1)
        ],
        *[{"cmd": "approve", "action": v, "order_id": 0} for v in ("history", [])],
    ],
)
async def test_invalid_decision(app, payload):
    await app.admin.send_answer(callback(app, payload))
    assert app.storage.read_order() == {"0": ORDER}
    assert all(
        c.kwargs["peer_id"] == 10
        and "принят" not in c.kwargs["message"]
        and "отклонен" not in c.kwargs["message"]
        for c in app.messages.send.await_args_list
    )
    app.messages.send_message_event_answer.assert_awaited_once()


@pytest.mark.parametrize("status", ["approve", "decline", "history", "replaced"])
async def test_closed_order(app, status):
    before = {"0": dict(ORDER, status=status)}
    app.storage.write_order(before)
    await app.admin.send_answer(
        callback(app, {"cmd": "approve", "action": "approve", "order_id": 0})
    )
    assert app.storage.read_order() == before
    assert [c.kwargs["message"] for c in app.messages.send.await_args_list] == [
        "Заказ больше не ожидает согласования."
    ]


CALLBACKS = {
    "send_cart": {"cmd": "ordering", "pizzeria": "А"},
    "quantity": {"cmd": "choice_of_vegetable", "vegetable": "Лук"},
    "pagination": {"cmd": "choice_of_pizzeria", "action": 1},
    "send_order": {"cmd": "send_order"},
}


@pytest.mark.parametrize("handler", [*CALLBACKS, "quantity_handler"])
@pytest.mark.parametrize("state_kind", ["missing", "incomplete", "wrong_stage"])
async def test_invalid_state(app, handler, state_kind):
    if state_kind != "missing":
        stage = {
            "quantity_handler": app.states.ENTER_QUANTITY,
            "pagination": app.states.CHOICE_OF_PIZZERIA,
            "send_cart": app.states.CHOICE_OF_PIZZERIA,
        }.get(handler, app.states.ORDERING)
        await app.fsm.set(
            10,
            app.states.CREATE if state_kind == "wrong_stage" else stage,
            **(deepcopy(DRAFT) if state_kind == "wrong_stage" else {}),
        )
    before = deepcopy(await app.fsm.get(10))
    if handler == "quantity_handler":
        await app.order.quantity_handler(message(text="2"))
    else:
        await getattr(app.order, handler)(callback(app, CALLBACKS[handler]))
        app.messages.send_message_event_answer.assert_awaited_once()
        assert app.messages.send.await_count <= 1
    assert await app.fsm.get(10) == before
    assert app.storage.read_order() == {"0": ORDER}
    app.messages.delete.assert_not_awaited()


@pytest.mark.parametrize(
    "handler,payload",
    [
        ("send_cart", {"cmd": "ordering", "pizzeria": "Нет"}),
        ("quantity", {"cmd": "choice_of_vegetable", "vegetable": []}),
        ("pagination", {"cmd": "choice_of_pizzeria", "action": True}),
        ("pagination", {"cmd": "choice_of_pizzeria", "action": -1}),
        *[(name, None) for name in CALLBACKS],
    ],
)
async def test_bad_button(app, handler, payload):
    selecting = handler in ("pagination", "send_cart")
    await app.fsm.set(
        10,
        app.states.CHOICE_OF_PIZZERIA if selecting else app.states.ORDERING,
        **dict(DRAFT, pizzeria=None if selecting else "А"),
    )
    before = deepcopy(await app.fsm.get(10))
    await getattr(app.order, handler)(callback(app, payload))
    assert await app.fsm.get(10) == before
    assert app.storage.read_order() == {"0": ORDER}
    app.messages.delete.assert_not_awaited()
    app.messages.send_message_event_answer.assert_awaited_once()


async def test_user_order_flow(app):
    app.storage.write_pizzeria(["А", "Б", "В", "Г", "Д", "Е"])
    await app.order.choice_of_pizzeria(message())
    await app.order.pagination(callback(app, CALLBACKS["pagination"]))
    assert (await app.fsm.get(10)).payload["page"] == 1
    await app.order.send_cart(callback(app, dict(CALLBACKS["send_cart"], pizzeria="Е")))
    await app.order.quantity(callback(app, CALLBACKS["quantity"]))
    await app.order.quantity_handler(message(text="2,5"))
    await app.order.send_order(callback(app, CALLBACKS["send_order"]))
    assert app.storage.read_order()["1"] == dict(
        ORDER, cart={"Лук": 2.5}, pizzeria="Е", user_id=10
    )
    assert await app.fsm.get(10) is None


@pytest.mark.parametrize(
    "fields,ack",
    [
        ({}, True),
        ({"payload": []}, True),
        ({"payload": {"cmd": []}}, True),
        ({"user_id": "10"}, False),
        ({"peer_id": True}, False),
        ({"conversation_message_id": "1"}, True),
    ],
)
async def test_malformed_raw_callback(app, fields, ack):
    obj = {"event_id": "test", "user_id": 10, "peer_id": 10, **fields}
    await app.raw.handle_event(
        {"type": "message_event", "object": obj}, app.api, app.fsm
    )
    assert app.storage.read_order() == {"0": ORDER}
    assert app.messages.send_message_event_answer.await_count == int(ack)
    app.messages.send.assert_not_awaited()


async def test_valid_raw_callback(app):
    obj = {
        "event_id": "test",
        "user_id": 10,
        "peer_id": 20,
        "payload": {"cmd": "approve", "order_id": 0, "action": "decline"},
    }
    await app.raw.handle_event(
        {"type": "message_event", "object": obj}, app.api, app.fsm
    )
    assert app.storage.read_order() == {"0": dict(ORDER, status="decline")}
    app.messages.send_message_event_answer.assert_awaited_once()


@pytest.mark.parametrize(
    "changes",
    [
        {"cart": {"Лук": True}},
        {"cart": {"Лук": float("inf")}},
        {"cart": {"Другой": 1}},
        {"cart": []},
        {"pizzeria": "Удалена"},
        {"page": "0"},
        {"current_product": []},
    ],
)
async def test_corrupt_cart_cannot_submit(app, changes):
    await app.fsm.set(10, app.states.ORDERING, **(DRAFT | changes))
    before = deepcopy(await app.fsm.get(10))
    await app.order.send_order(callback(app, CALLBACKS["send_order"]))
    assert app.storage.read_order() == {"0": ORDER}
    assert await app.fsm.get(10) == before
    app.messages.delete.assert_not_awaited()
    assert app.messages.send.await_count == 1


@pytest.mark.parametrize("handler", ["create_handler", "delete_handler"])
async def test_admin_address_requires_matching_state(app, handler):
    await getattr(app.admin, handler)(message(text="А"))
    assert app.storage.read_pizzeria() == ["А"]


async def test_legacy_menu_state(app):
    await app.fsm.set(10, app.states.ORDERING, **dict(DRAFT, pizzeria=None))
    await app.order.send_cart(callback(app, CALLBACKS["send_cart"]))
    assert (await app.fsm.get(10)).payload == DRAFT


async def test_notification_after_save(app):
    async def verify_saved(**kwargs):
        assert app.storage.read_order()["0"]["status"] == "approve"
        if kwargs["peer_id"] == ORDER["user_id"]:
            raise OSError("test delivery failure")

    app.messages.send.side_effect = verify_saved
    await app.admin.send_answer(
        callback(app, {"cmd": "approve", "order_id": 0, "action": "approve"})
    )
    assert "Не удалось уведомить" in app.messages.send.await_args.kwargs["message"]
