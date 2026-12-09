from asyncio import to_thread
from math import isfinite
from typing import Any

from vkbottle import BaseMiddleware
from vkbottle.bot import MessageEvent

from loader import bot
from states import SuperStates
from storage import read_pizzeria, veg

STALE_ORDER = "Этот заказ уже устарел. Начните новый заказ."


class CallbackEnvelope(BaseMiddleware[dict]):
    """Проверка сырых данных до построения типизированного MessageEvent."""

    async def pre(self) -> None:
        if self.event.get("type") != "message_event":
            return
        obj = self.event.get("object")
        if not isinstance(obj, dict):
            self.stop()
        user_id, peer_id, event_id = (
            obj.get("user_id"),
            obj.get("peer_id"),
            obj.get("event_id"),
        )
        if (
            type(user_id) is not int
            or user_id <= 0
            or type(peer_id) is not int
            or peer_id <= 0
            or not isinstance(event_id, str)
            or not event_id
        ):
            self.stop()
        payload = obj.get("payload")
        cmid = obj.get("conversation_message_id")
        if (
            not isinstance(payload, dict)
            or payload.get("cmd")
            not in (
                "ordering",
                "send_order",
                "choice_of_vegetable",
                "choice_of_pizzeria",
                "approve",
            )
            or (cmid is not None and (type(cmid) is not int or cmid <= 0))
        ):
            await bot.api.messages.send_message_event_answer(
                event_id=event_id, user_id=user_id, peer_id=peer_id
            )
            self.stop()


async def callback_payload(event: MessageEvent, command: str) -> dict | None:
    obj = event.object
    await event.ctx_api.messages.send_message_event_answer(
        event_id=obj.event_id, user_id=obj.user_id, peer_id=obj.peer_id
    )
    if isinstance(obj.payload, dict) and obj.payload.get("cmd") == command:
        return obj.payload
    return None


def valid_weight(value: object) -> bool:
    return (
        type(value) is int or (type(value) is float and isfinite(value))
    ) and value >= 0


async def draft_for(peer_id: int, stage: SuperStates) -> dict[str, Any] | None:
    state = await bot.state_dispenser.get(peer_id)
    if state is None:
        return None
    data = state.payload
    if not isinstance(data, dict) or not {"pizzeria", "current_product"} <= data.keys():
        return None
    # Меню старой версии оставляло ORDERING ещё до выбора точки.
    legacy_menu = (
        stage == SuperStates.CHOICE_OF_PIZZERIA and state.state == SuperStates.ORDERING
    )
    if state.state != str(stage) and not legacy_menu:
        return None
    cart = data.get("cart")
    if (
        not isinstance(cart, dict)
        or cart.keys() != set(veg)
        or not all(valid_weight(v) for v in cart.values())
    ):
        return None
    page = data.get("page")
    if type(page) is not int or page < 0:
        return None
    current = data.get("current_product")
    if stage == SuperStates.ENTER_QUANTITY:
        if not isinstance(current, str) or current not in cart:
            return None
    elif current is not None:
        return None
    if stage == SuperStates.CHOICE_OF_PIZZERIA:
        if data.get("pizzeria") is not None:
            return None
    elif data.get("pizzeria") not in await to_thread(read_pizzeria):
        return None
    return data.copy()


async def callback_draft(
    event: MessageEvent, command: str, stage: SuperStates
) -> dict | None:
    payload = await callback_payload(event, command)
    cmid = event.object.conversation_message_id
    if payload is None or type(cmid) is not int or cmid < 1:
        return None
    if type(event.object.user_id) is not int or event.object.user_id <= 0:
        return None
    draft = await draft_for(event.object.peer_id, stage)
    if draft is None:
        await bot.api.messages.send(
            peer_id=event.object.peer_id, random_id=0, message=STALE_ORDER
        )
    return draft
