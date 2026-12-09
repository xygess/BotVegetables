import re
from asyncio import to_thread
from math import isfinite

from vkbottle import GroupEventType
from vkbottle.bot import Message, MessageEvent
from vkbottle.dispatch.rules.base import PayloadContainsRule

from keyboards import build_start_keyboard
from loader import adm, bot
from services.events import STALE_ORDER, CallbackEnvelope, callback_draft, draft_for
from services.notifications import send_to_adm
from services.order import check_replaced, replace_message, send_vegetables
from services.prepare_data import prepare_json
from services.renders import render_cart, render_pizzeria_menu
from states import SuperStates
from storage import read_order, read_pizzeria, save_client, veg, write_order

bot.on.raw_event_view.register_middleware(CallbackEnvelope)


@bot.on.message(fuzzy=["/start", "начать"])
async def start_handler(message):
    save_client(message.peer_id)
    await bot.state_dispenser.set(message.peer_id, SuperStates.START_STATE, page=None)
    await message.answer(
        "Нажмите на кнопку ниже, чтоб сделать новый заказ",
        keyboard=build_start_keyboard(),
    )


@bot.on.message(fuzzy=["новый заказ"])
async def choice_of_pizzeria(message):
    save_client(message.peer_id)
    await bot.state_dispenser.set(
        message.peer_id,
        SuperStates.CHOICE_OF_PIZZERIA,
        pizzeria=None,
        current_product=None,
        cart={i: 0 for i in veg},
        page=0,
    )
    await render_pizzeria_menu(message.peer_id)


@bot.on.message(regex=r"^\d+(?:[.,]\d+)?$", state=SuperStates.ENTER_QUANTITY)
async def quantity_handler(message: Message) -> None:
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
    draft = await callback_draft(event, "ordering", SuperStates.CHOICE_OF_PIZZERIA)
    if draft is None:
        return
    pizzeria = event.object.payload.get("pizzeria")
    if pizzeria not in await to_thread(read_pizzeria):
        return
    draft["pizzeria"] = pizzeria
    await bot.state_dispenser.set(event.object.peer_id, SuperStates.ORDERING, **draft)
    await render_cart(draft, event)
    await send_vegetables(event.object.peer_id)


@bot.on.raw_event(
    GroupEventType.MESSAGE_EVENT,
    MessageEvent,
    PayloadContainsRule({"cmd": "send_order"}),
)
async def send_order(event: MessageEvent) -> None:
    draft = await callback_draft(event, "send_order", SuperStates.ORDERING)
    if draft is None:
        return
    payload = {
        "cart": draft["cart"],
        "pizzeria": draft["pizzeria"],
        "user_id": event.object.user_id,
        "status": "pending",
    }
    await event.ctx_api.messages.delete(
        peer_id=event.object.peer_id,
        cmids=event.object.conversation_message_id + 1,
        delete_for_all=True,
    )
    ord = read_order()
    ord = prepare_json(ord)
    ord = await check_replaced(ord, payload["pizzeria"])
    order_id = int(list(ord.keys())[-1]) + 1 if list(ord.keys()) else 0
    ord[order_id] = payload
    write_order(ord)
    await send_to_adm(order_id, payload)
    await bot.state_dispenser.delete(event.object.peer_id)
    try:
        await bot.api.messages.send(
            peer_id=payload["user_id"],
            message="Ваш заказ отправлен на согласование",
            random_id=0,
        )
    except Exception:
        for i in adm:
            await bot.api.messages.send(
                peer_id=i,
                message="Не удалось уведомить пользователя о статусе согласования.",
                random_id=0,
            )


@bot.on.raw_event(
    GroupEventType.MESSAGE_EVENT,
    MessageEvent,
    PayloadContainsRule({"cmd": "choice_of_vegetable"}),
)
async def quantity(event: MessageEvent) -> None:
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
