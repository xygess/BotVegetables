import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

pytestmark = pytest.mark.asyncio


def row(status, weight, site="А"):
    return {"status": status, "pizzeria": site, "user_id": 25, "cart": {"Лук": weight}}


def admin_message():
    return SimpleNamespace(from_id=10, peer_id=10, answer=AsyncMock())


def button(app, order_id, action):
    return SimpleNamespace(
        ctx_api=app.api,
        object=SimpleNamespace(
            peer_id=10,
            user_id=10,
            event_id="test",
            payload={"cmd": "approve", "order_id": order_id, "action": action},
        ),
    )


async def summary(app, *items):
    msg = admin_message()
    await app.admin.show_stat(msg)
    detail = "".join(f"{site}:\nЛук - {weight} кг\n\n" for site, weight in items)
    total = sum(weight for _, weight in items)
    assert [call.args[0] for call in msg.answer.await_args_list] == [
        detail or "Сводка пуста",
        f"ИТОГО:\nЛук - {total} кг\n",
    ]


def create(app):
    return app.order.create_order(dict(row("pending", 15), draft_id="new"))


def initial():
    return {
        "0": row("approve", 10),
        "1": row("pending", 15),
        "2": row("approve", 7, "Б"),
        "3": row("decline", 1),
        "4": row("replaced", 2),
        "5": row("history", 3),
        "6": dict(row("pending", 9, "Б"), draft_id="other"),
    }


async def test_create_preserves_current_summary(app):
    before = initial()
    app.storage.write_order(before)
    assert create(app) == 7
    expected = before | {
        "1": dict(before["1"], status="replaced"),
        "7": dict(row("pending", 15), draft_id="new"),
    }
    assert app.storage.read_order() == expected
    await summary(app, ("А", 10), ("Б", 7))


async def test_superseded_button_and_duplicate_submission(app):
    app.storage.write_order({"0": row("pending", 1)})
    assert create(app) == 1
    before = app.storage.read_order()
    assert before["0"]["status"] == "replaced"
    await app.admin.send_answer(button(app, 0, "approve"))
    assert app.order.create_order(before["1"]) is None
    assert app.storage.read_order() == before
    await summary(app)


@pytest.mark.parametrize("action", ["approve", "decline"])
async def test_decision_preserves_other_records(app, action):
    before = initial()
    app.storage.write_order(before)
    with patch.object(os, "replace", wraps=os.replace) as publish:
        await app.admin.send_answer(button(app, 1, action))
    publish.assert_called_once()
    expected = before | {"1": dict(before["1"], status=action)}
    if action == "approve":
        expected["0"] = dict(before["0"], status="replaced")
    assert app.storage.read_order() == expected
    await app.admin.send_answer(
        button(app, 1, "decline" if action == "approve" else "approve")
    )
    assert app.storage.read_order() == expected
    await summary(app, ("А", 15 if action == "approve" else 10), ("Б", 7))


@pytest.mark.parametrize("action", ["approve", "decline"])
async def test_clear_then_original_button(app, action):
    before = initial()
    app.storage.write_order(before)
    event = button(app, 1, action)
    for _ in range(2):
        await app.admin.clear_stat(admin_message())
        expected = before | {
            key: dict(before[key], status="history") for key in ("0", "2")
        }
        assert app.storage.read_order() == expected
        await summary(app)
    await app.admin.send_answer(event)
    assert app.storage.read_order() == expected | {
        "1": dict(before["1"], status=action)
    }
    await summary(app, *([("А", 15)] if action == "approve" else []))


async def test_clear_empty(app):
    app.storage.write_order({})
    await app.admin.clear_stat(admin_message())
    assert app.storage.read_order() == {}
    await summary(app)


@pytest.mark.parametrize("clear_first", [True, False])
async def test_clear_and_approval_serial_orders(app, clear_first):
    app.storage.write_order({"0": row("approve", 10), "1": row("pending", 15)})
    committed, finish = asyncio.Event(), asyncio.Event()

    async def pause(*args, **kwargs):
        committed.set()
        await finish.wait()

    msg = admin_message()
    if clear_first:
        msg.answer.side_effect = pause
    else:
        app.messages.send.side_effect = pause
    clear = app.admin.clear_stat(msg)
    approve = app.admin.send_answer(button(app, 1, "approve"))
    first, second = (clear, approve) if clear_first else (approve, clear)
    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        group.create_task(first)
        await committed.wait()
        await second
        finish.set()
    orders = app.storage.read_order()
    assert orders["0"]["status"] == ("history" if clear_first else "replaced")
    assert orders["1"]["status"] == ("approve" if clear_first else "history")
    await summary(app, *([("А", 15)] if clear_first else []))


async def test_submit_during_approval_notification(app):
    app.storage.write_order({"0": row("approve", 10), "1": row("pending", 12)})
    committed, finish = asyncio.Event(), asyncio.Event()

    async def pause(**kwargs):
        committed.set()
        await finish.wait()

    app.messages.send.side_effect = pause
    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        group.create_task(app.admin.send_answer(button(app, 1, "approve")))
        await committed.wait()
        assert create(app) == 2
        finish.set()
    assert [r["status"] for r in app.storage.read_order().values()] == [
        "replaced",
        "approve",
        "pending",
    ]
    await summary(app, ("А", 12))


@pytest.mark.parametrize("operation", ["approve", "clear"])
async def test_failed_publication(app, operation):
    before = initial()
    app.storage.write_order(before)
    msg = admin_message()
    with (
        patch.object(os, "replace", side_effect=OSError("test replace")),
        pytest.raises(OSError),
    ):
        if operation == "approve":
            await app.admin.send_answer(button(app, 1, "approve"))
        else:
            await app.admin.clear_stat(msg)
    assert app.storage.read_order() == before
    msg.answer.assert_not_awaited()
    app.messages.send.assert_not_awaited()
    await summary(app, ("А", 10), ("Б", 7))


async def test_failed_notification_after_replacement(app):
    app.storage.write_order({"0": row("approve", 10), "1": row("pending", 15)})
    app.messages.send.side_effect = TimeoutError()
    await app.admin.send_answer(button(app, 1, "approve"))
    assert app.storage.read_order() == {
        "0": row("replaced", 10),
        "1": row("approve", 15),
    }
    await summary(app, ("А", 15))


@pytest.mark.parametrize("action,weight", [("approve", 15), ("decline", 10)])
async def test_lifecycle_of_new_request(app, action, weight):
    app.storage.write_order({"0": row("approve", 10)})
    order_id = create(app)
    await app.admin.send_answer(button(app, order_id, action))
    await summary(app, ("А", weight))
    assert app.storage.read_order()[str(order_id)]["status"] == action
