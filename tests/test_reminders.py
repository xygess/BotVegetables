import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from vkbottle.exception_factory import VKAPIError

pytestmark = pytest.mark.asyncio


def peers(app):
    return [c.kwargs["peer_id"] for c in app.messages.send.await_args_list]


async def test_reminders_success(app):
    app.storage.write_clients({"users": [20, 21]})
    await app.reminders.send_reminders()
    assert peers(app) == [20, 21]
    assert app.storage.read_clients() == {"users": [20, 21]}


@pytest.mark.parametrize(
    "error,removed",
    [
        *[
            (VKAPIError[code](error_msg="fixture"), code == 901)
            for code in (901, 902, 6, 9, 10, 900)
        ],
        (ConnectionError(), False),
        (TimeoutError(), False),
        (RuntimeError("901"), False),
    ],
)
async def test_reminder_error(app, error, removed):
    app.storage.write_clients({"users": [20, 21]})

    async def send(peer_id, **kwargs):
        if peer_id == 20:
            raise error

    app.messages.send.side_effect = send
    await app.reminders.send_reminders()
    assert peers(app) == [20, 10, 21]
    assert app.storage.read_clients()["users"] == ([21] if removed else [20, 21])


async def test_admin_alert_failure(app):
    app.order.adm.append(11)
    app.storage.write_clients({"users": [20, 21]})

    async def send(peer_id, **kwargs):
        if peer_id in (20, 10):
            raise VKAPIError[901](error_msg="fixture")

    app.messages.send.side_effect = send
    await app.reminders.send_reminders()
    assert peers(app) == [20, 10, 11, 21]
    assert app.storage.read_clients()["users"] == [21]


@pytest.mark.parametrize(
    "peer,command",
    [(21, "choice_of_pizzeria"), (20, "start_handler"), (20, "choice_of_pizzeria")],
)
async def test_subscribe_during_reminder(app, peer, command):
    app.storage.write_clients({"users": [20]})
    entered, registering, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def send(peer_id, message, **kwargs):
        if peer_id == 20 and message.startswith("Не забудьте"):
            entered.set()
            await release.wait()
            raise VKAPIError[901](error_msg="fixture")

    async def subscribe():
        await entered.wait()
        registering.set()
        await getattr(app.order, command)(
            SimpleNamespace(peer_id=peer, answer=AsyncMock())
        )

    app.messages.send.side_effect = send
    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        group.create_task(app.reminders.send_reminders())
        group.create_task(subscribe())
        await registering.wait()
        release.set()
    assert app.storage.read_clients()["users"] == [peer]


async def test_remove_absent(app):
    app.storage.save_client(20)
    app.storage.remove_client(20)
    app.storage.remove_client(20)
    assert app.storage.read_clients() == {"users": []}


async def test_cancel_reminder(app):
    app.storage.save_client(20)
    app.messages.send.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await app.reminders.send_reminders()
    assert app.storage.read_clients() == {"users": [20]}


@pytest.mark.parametrize(
    "day,hour,minute,due",
    [
        (7, 12, 0, True),
        (10, 12, 0, True),
        (8, 12, 0, False),
        (7, 12, 1, False),
        (10, 11, 0, False),
    ],
)
async def test_schedule(app, day, hour, minute, due):
    with (
        patch.object(app.reminders, "datetime") as clock,
        patch.object(app.reminders, "send_reminders") as deliver,
    ):
        clock.now.return_value = datetime(2026, 12, day, hour, minute)
        await app.reminders.reminders_scheduler()
    assert clock.now.call_args.args[0].key == "Europe/Moscow"
    assert deliver.await_count == int(due)
