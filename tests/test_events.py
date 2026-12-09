import asyncio
import json
import os
import stat
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest

pytestmark = pytest.mark.asyncio

ORDER = {"status": "pending", "pizzeria": "А", "cart": {"Лук": 1}, "user_id": 25}
DRAFT = {"pizzeria": "А", "cart": {"Лук": 0}, "page": 0, "current_product": None}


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
    draft_id = (await app.fsm.get(10)).payload["draft_id"]
    await app.order.send_order(
        callback(app, dict(CALLBACKS["send_order"], draft_id=draft_id))
    )
    assert app.storage.read_order()["1"] == dict(
        ORDER, cart={"Лук": 2.5}, pizzeria="Е", user_id=10, draft_id=draft_id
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


async def ready_order(app, peer=10):
    draft_id = str(uuid4())
    await app.fsm.set(peer, app.states.ORDERING, **DRAFT, draft_id=draft_id)
    return callback(app, {"cmd": "send_order", "draft_id": draft_id}, peer, peer)


@asynccontextmanager
async def during_delivery(send, operation):
    entered, release = asyncio.Event(), asyncio.Event()

    async def pause_first(*args, **kwargs):
        if not entered.is_set():
            entered.set()
            await release.wait()

    with patch.object(send, "side_effect", pause_first):
        first = asyncio.create_task(operation)
        try:
            async with asyncio.timeout(3):
                await entered.wait()
                yield
        finally:
            release.set()
            await first


async def test_two_submissions_one_draft(app):
    event = await ready_order(app)
    with patch.object(app.order, "send_to_adm", new_callable=AsyncMock) as notify:
        async with during_delivery(notify, app.order.send_order(event)):
            await app.order.send_order(event)
        assert notify.await_count == 1
    assert len(app.storage.read_order()) == 2


async def test_sequential_repeat(app):
    event = await ready_order(app)
    await app.order.send_order(event)
    before = app.storage.read_order()
    assert len(before) == 2
    await app.order.send_order(event)
    assert app.storage.read_order() == before


async def test_identical_carts_distinct_submissions(app):
    for _ in range(2):
        await app.order.send_order(await ready_order(app))
    assert len(app.storage.read_order()) == 3


@pytest.mark.parametrize("legacy", [True, False])
async def test_previous_button(app, legacy):
    old = await ready_order(app)
    if legacy:
        del old.object.payload["draft_id"]
    await ready_order(app)
    current = await app.fsm.get(10)
    await app.order.send_order(old)
    assert app.storage.read_order() == {"0": ORDER}
    assert await app.fsm.get(10) == current
    assert "Начните новый заказ" in app.messages.send.await_args.kwargs["message"]


async def test_simultaneous_different_peers(app):
    first, second = await ready_order(app, 11), await ready_order(app, 12)
    with patch.object(app.order, "send_to_adm", new_callable=AsyncMock) as notify:
        async with during_delivery(notify, app.order.send_order(first)):
            await app.order.send_order(second)
    orders = app.storage.read_order()
    assert [o["user_id"] for o in orders.values()] == [25, 11, 12]


def decision(app, action):
    return app.admin.send_answer(
        callback(app, {"cmd": "approve", "order_id": 0, "action": action})
    )


@pytest.mark.parametrize("other", ["decline", "clear", "create"])
async def test_other_operation_during_approval(app, other):
    event = await ready_order(app, 11)
    app.storage.write_order({"0": dict(ORDER, pizzeria="Б")})
    async with during_delivery(app.messages.send, decision(app, "approve")):
        if other == "decline":
            await decision(app, "decline")
        elif other == "clear":
            await app.admin.clear_stat(message())
        else:
            await app.order.send_order(event)
    orders = app.storage.read_order()
    assert orders["0"]["status"] == ("history" if other == "clear" else "approve")
    if other == "create":
        assert orders["1"]["user_id"] == 11
    decisions = [
        c.kwargs["message"]
        for c in app.messages.send.await_args_list
        if c.kwargs["peer_id"] == 25
    ]
    assert decisions == ["Ваш заказ принят"]


async def test_delivery_failure_then_repeat(app):
    event = await ready_order(app)
    with patch.object(app.order, "send_to_adm", side_effect=OSError("delivery")):
        with pytest.raises(OSError, match="delivery"):
            await app.order.send_order(event)
    published = app.storage.read_order()
    assert len(published) == 2
    await app.order.send_order(event)
    assert app.storage.read_order() == published


@pytest.mark.parametrize("published", [False, True])
async def test_retry_after_storage_failure(app, published):
    event = await ready_order(app)
    sync = os.fsync

    def fail_sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("directory sync")
        sync(fd)

    failure = (
        patch.object(os, "fsync", fail_sync)
        if published
        else patch.object(os, "replace", side_effect=OSError("replace"))
    )
    with failure, pytest.raises(OSError):
        await app.order.send_order(event)
    assert len(app.storage.read_order()) == (2 if published else 1)
    if not published:
        assert (await app.fsm.get(10)).payload["draft_id"] == event.object.payload[
            "draft_id"
        ]
    await app.order.send_order(event)
    assert len(app.storage.read_order()) == 2


async def test_new_draft_during_delivery(app):
    event = await ready_order(app)
    with patch.object(app.order, "send_to_adm", new_callable=AsyncMock) as notify:
        async with during_delivery(notify, app.order.send_order(event)):
            await app.order.choice_of_pizzeria(message())
            new = await app.fsm.get(10)
    assert new is not None
    assert await app.fsm.get(10) == new


async def test_new_draft_identifier_and_button(app):
    identifiers = set()
    for _ in range(2):
        await app.order.choice_of_pizzeria(message())
        draft = (await app.fsm.get(10)).payload
        identifiers.add(UUID(draft["draft_id"]))
        await app.order.send_cart(callback(app, CALLBACKS["send_cart"]))
        cart_message = app.messages.send.await_args_list[-2].kwargs
        button = json.loads(cart_message["keyboard"])["buttons"][0][0]
        assert button["action"]["payload"]["draft_id"] == draft["draft_id"]
    assert len(identifiers) == 2


async def test_already_published_draft_in_fsm(app):
    event = await ready_order(app)
    app.storage.write_order(
        {"0": dict(ORDER, draft_id=event.object.payload["draft_id"])}
    )
    before = app.storage.read_order()
    await app.order.send_order(event)
    assert app.storage.read_order() == before
    assert await app.fsm.get(10) is None


async def test_unreadable_orders_after_publication(app):
    event = await ready_order(app)
    sync = os.fsync

    def fail_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("directory sync failed")
        sync(fd)

    with (
        patch.object(os, "fsync", fail_directory),
        patch.object(app.order, "read_order", side_effect=OSError("cannot verify")),
        pytest.raises(OSError, match="cannot verify"),
    ):
        await app.order.send_order(event)
    before = app.storage.read_order()
    assert len(before) == 2
    assert (await app.fsm.get(10)).payload["draft_id"] == event.object.payload[
        "draft_id"
    ]
    app.messages.send.assert_not_awaited()
    await app.order.send_order(event)
    assert app.storage.read_order() == before
    assert await app.fsm.get(10) is None
    app.messages.send.assert_not_awaited()


async def test_admin_transition_during_product_selection(app):
    await ready_order(app)
    checked, proceed, started = asyncio.Event(), asyncio.Event(), asyncio.Event()
    real_draft = app.order.callback_draft

    async def pause_validated(*args):
        draft = await real_draft(*args)
        checked.set()
        await proceed.wait()
        return draft

    async def begin_admin():
        await checked.wait()
        started.set()
        await app.admin.create_pizzeria(message())

    with patch.object(app.order, "callback_draft", pause_validated):
        async with asyncio.timeout(3), asyncio.TaskGroup() as group:
            group.create_task(app.order.quantity(callback(app, CALLBACKS["quantity"])))
            group.create_task(begin_admin())
            await started.wait()
            proceed.set()
    assert (await app.fsm.get(10)).state == app.states.CREATE


async def test_send_button_payload_size_is_independent_of_cart(app):
    draft_id = "12345678-1234-4321-8123-123456789abc"
    full_cart = {
        "Перец болгарский": 2.5,
        "Капуста белокочанная": 4,
        "Лук репчатый": 3,
        "Помидоры черри": 1.5,
        "Огурцы свежие": 2,
        "Морковь": 5,
    }

    async def button_payload(cart):
        await app.order.render_cart(
            dict(DRAFT, cart=cart, draft_id=draft_id), peer_id=10
        )
        keyboard = json.loads(app.messages.send.await_args.kwargs["keyboard"])
        return keyboard["buttons"][0][0]["action"]["payload"]

    full = await button_payload(full_cart)
    empty = await button_payload({})
    serialized = json.dumps(full, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    assert len(serialized) == 70
    assert full == empty == {"cmd": "send_order", "draft_id": draft_id}


@pytest.mark.parametrize("failed,all_failed", [({10}, False), ({10, 11}, True)])
async def test_admin_order_delivery(app, failed, all_failed):
    app.order.adm.append(11)
    event = await ready_order(app, 22)

    async def send(peer_id, **kwargs):
        if peer_id in failed:
            raise ConnectionError("fixture")

    app.messages.send.side_effect = send
    await app.order.send_order(event)
    assert [c.kwargs["peer_id"] for c in app.messages.send.await_args_list] == [
        10,
        11,
        22,
    ]
    text = app.messages.send.await_args.kwargs["message"].lower()
    if all_failed:
        assert "сохран" in text and "не удалось" in text
    else:
        assert text == "ваш заказ отправлен на согласование"
    published = app.storage.read_order()
    assert len(published) == 2
    await app.order.send_order(event)
    assert app.storage.read_order() == published
    assert (
        sum(c.kwargs["peer_id"] in (10, 11) for c in app.messages.send.await_args_list)
        == 2
    )


@pytest.mark.parametrize(
    "failed,expected",
    [({10}, [10, 25]), ({25}, [10, 25, 10]), ({10, 25}, [10, 25, 10])],
)
async def test_decision_delivery_isolated(app, failed, expected):
    async def send(peer_id, **kwargs):
        if peer_id in failed:
            raise TimeoutError("fixture")

    app.messages.send.side_effect = send
    await decision(app, "approve")
    assert app.storage.read_order()["0"]["status"] == "approve"
    assert [c.kwargs["peer_id"] for c in app.messages.send.await_args_list] == expected


async def test_safe_delivery_logs(app, caplog):
    import logging

    from vkbottle.exception_factory import VKAPIError

    from services.notifications import configure_notification_logging

    configure_notification_logging()
    caplog.set_level(logging.INFO)
    app.storage.write_order({"0": dict(ORDER, pizzeria="PRIVATE_ORDER")})

    async def send(peer_id, **kwargs):
        if peer_id == 10:
            raise VKAPIError[902](
                error_msg="PRIVATE_ERROR",
                extra_field="PRIVATE_RESPONSE",
                request_params=[{"key": "access_token", "value": "PRIVATE_TOKEN"}],
            )

    app.messages.send.side_effect = send
    await decision(app, "approve")
    log = caplog.text
    for secret in (
        "PRIVATE_TOKEN",
        "PRIVATE_ORDER",
        "PRIVATE_ERROR",
        "PRIVATE_RESPONSE",
    ):
        assert secret not in log
    for field in (
        "order_id=0",
        "peer_id=10",
        "vk_code=902",
        "category=vk",
        "result=failed",
        "result=sent",
    ):
        assert field in log


async def test_order_confirmation_and_fallback_failures(app):
    app.order.adm.append(11)
    event = await ready_order(app, 22)

    async def send(peer_id, message, **kwargs):
        if peer_id == 22 or (peer_id == 10 and message.startswith("Не удалось")):
            raise TimeoutError("fixture")

    app.messages.send.side_effect = send
    await app.order.send_order(event)
    assert [c.kwargs["peer_id"] for c in app.messages.send.await_args_list] == [
        10,
        11,
        22,
        10,
        11,
    ]
    assert len(app.storage.read_order()) == 2
