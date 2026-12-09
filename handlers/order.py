import re
from asyncio import to_thread
from math import isfinite
from uuid import uuid4

from vkbottle import GroupEventType
from vkbottle.bot import Message, MessageEvent
from vkbottle.dispatch.rules.base import PayloadContainsRule

from keyboards import build_start_keyboard
from loader import adm, bot
from services.dialog import dialog_lock
from services.events import STALE_ORDER, CallbackEnvelope, callback_draft, draft_for
from services.notifications import Delivery, log_failure, notify, send_to_adm
from services.order import (
    create_order,
    has_submission,
    replace_message,
    send_vegetables,
)
from services.renders import render_cart, render_pizzeria_menu
from states import SuperStates
from storage import read_order, read_pizzeria, save_client, veg

bot.on.raw_event_view.register_middleware(CallbackEnvelope)


@bot.on.message(fuzzy=["/start", "начать"])
async def start_handler(message):
    async with dialog_lock(message.peer_id):
        save_client(message.peer_id)
        await bot.state_dispenser.set(
            message.peer_id, SuperStates.START_STATE, page=None
        )
    await message.answer(
        "Нажмите на кнопку ниже, чтоб сделать новый заказ",
        keyboard=build_start_keyboard(),
    )


@bot.on.message(fuzzy=["новый заказ"])
async def choice_of_pizzeria(message):
    async with dialog_lock(message.peer_id):
        save_client(message.peer_id)
        await bot.state_dispenser.set(
            message.peer_id,
            SuperStates.CHOICE_OF_PIZZERIA,
            draft_id=str(uuid4()),
            pizzeria=None,
            current_product=None,
            cart={i: 0 for i in veg},
            page=0,
        )
    await render_pizzeria_menu(message.peer_id)


@bot.on.message(regex=r"^\d+(?:[.,]\d+)?$", state=SuperStates.ENTER_QUANTITY)
async def quantity_handler(message: Message) -> None:
    async with dialog_lock(message.peer_id):
        payload = await draft_for(message.peer_id, SuperStates.ENTER_QUANTITY)
        if payload is None:
            await message.answer(STALE_ORDER)
            return
        if not isinstance(message.text, str) or not re.fullmatch(
            r"\d+(?:[.,]\d+)?", message.text
        ):
            return
        quant = round(float(message.text.replace(",", ".")), 1)
        if not isfinite(quant):
            return
        payload["cart"] = {**payload["cart"], payload["current_product"]: quant}
        payload["current_product"] = None
        await bot.state_dispenser.set(message.peer_id, SuperStates.ORDERING, **payload)
    await render_cart(payload, peer_id=message.peer_id)
    await send_vegetables(message.peer_id)


@bot.on.raw_event(
    GroupEventType.MESSAGE_EVENT, MessageEvent, PayloadContainsRule({"cmd": "ordering"})
)
async def send_cart(event: MessageEvent) -> None:
    async with dialog_lock(event.object.peer_id):
        draft = await callback_draft(event, "ordering", SuperStates.CHOICE_OF_PIZZERIA)
        if draft is None:
            return
        pizzeria = event.object.payload.get("pizzeria")
        if pizzeria not in await to_thread(read_pizzeria):
            return
        draft["pizzeria"] = pizzeria
        await bot.state_dispenser.set(
            event.object.peer_id, SuperStates.ORDERING, **draft
        )
    await render_cart(draft, event)
    await send_vegetables(event.object.peer_id)


@bot.on.raw_event(
    GroupEventType.MESSAGE_EVENT,
    MessageEvent,
    PayloadContainsRule({"cmd": "send_order"}),
)
async def send_order(event: MessageEvent) -> None:
    peer_id = event.object.peer_id
    async with dialog_lock(peer_id):
        draft = await callback_draft(event, "send_order", SuperStates.ORDERING)
        if draft is None:
            return
        draft_id = draft.get("draft_id")
        if (
            not isinstance(draft_id, str)
            or not draft_id
            or event.object.payload.get("draft_id") != draft_id
        ):
            await bot.api.messages.send(
                peer_id=peer_id, random_id=0, message=STALE_ORDER
            )
            return
        payload = {
            "draft_id": draft_id,
            "cart": draft["cart"],
            "pizzeria": draft["pizzeria"],
            "user_id": event.object.user_id,
            "status": "pending",
        }
        try:
            order_id = create_order(payload)
        except OSError:
            # replace() may already have published the order before directory fsync failed.
            if has_submission(read_order(), draft_id):
                await bot.state_dispenser.delete(peer_id)
            raise
        await bot.state_dispenser.delete(peer_id)

    if order_id is None:
        return
    try:
        await event.ctx_api.messages.delete(
            peer_id=peer_id,
            cmids=event.object.conversation_message_id + 1,
            delete_for_all=True,
        )
    except Exception as exc:
        log_failure("delete_cart_message", peer_id, order_id, exc)
    delivered = await send_to_adm(order_id, payload)
    confirmation = (
        "Ваш заказ отправлен на согласование"
        if delivered
        else "Ваша заявка сохранена, но уведомить администраторов не удалось."
    )
    result = await notify(
        "order_confirmation", payload["user_id"], confirmation, order_id=order_id
    )
    if result is not Delivery.SENT:
        for admin_id in adm:
            await notify(
                "confirmation_alert",
                admin_id,
                "Не удалось уведомить пользователя о статусе согласования.",
                order_id=order_id,
            )


@bot.on.raw_event(
    GroupEventType.MESSAGE_EVENT,
    MessageEvent,
    PayloadContainsRule({"cmd": "choice_of_vegetable"}),
)
async def quantity(event: MessageEvent) -> None:
    async with dialog_lock(event.object.peer_id):
        draft = await callback_draft(event, "choice_of_vegetable", SuperStates.ORDERING)
        if draft is None:
            return
        vegetable = event.object.payload.get("vegetable")
        if not isinstance(vegetable, str) or vegetable not in draft["cart"]:
            return
        draft["current_product"] = vegetable
        await bot.state_dispenser.set(
            event.object.peer_id, SuperStates.ENTER_QUANTITY, **draft
        )
    await replace_message(
        event, "Введите количество в килограммах, например - 10, 5.5, 0.1", None
    )


@bot.on.raw_event(
    GroupEventType.MESSAGE_EVENT,
    MessageEvent,
    PayloadContainsRule({"cmd": "choice_of_pizzeria"}),
)
async def pagination(event: MessageEvent) -> None:
    async with dialog_lock(event.object.peer_id):
        draft = await callback_draft(
            event, "choice_of_pizzeria", SuperStates.CHOICE_OF_PIZZERIA
        )
        if draft is None:
            return
        action = event.object.payload.get("action")
        if type(action) is not int or action not in (-1, 1):
            return
        page = draft["page"] + action
        addresses = await to_thread(read_pizzeria)
        if not 0 <= page * 5 < len(addresses):
            return
        draft["page"] = page
        await bot.state_dispenser.set(
            event.object.peer_id, SuperStates.CHOICE_OF_PIZZERIA, **draft
        )
    await render_pizzeria_menu(event.object.peer_id, page, event)
