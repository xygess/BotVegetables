from vkbottle import GroupEventType
from vkbottle.bot import Message, MessageEvent
from vkbottle.dispatch.rules.base import PayloadContainsRule

from loader import adm, bot
from services.dialog import dialog_lock
from services.events import callback_payload
from services.notifications import Delivery, notify
from states import SuperStates
from storage import read_order, read_pizzeria, veg, write_order, write_pizzeria


def is_admin(sender_id: object) -> bool:
    return type(sender_id) is int and sender_id in adm


async def valid_address_input(message: Message, expected: SuperStates) -> bool:
    if not is_admin(message.from_id):
        return False
    state = await bot.state_dispenser.get(message.peer_id)
    if state is None or state.state != str(expected):
        return False
    if not isinstance(message.text, str) or not message.text.strip():
        await message.answer("Введите адрес точки")
        return False
    return True


@bot.on.message(text=["создать точку", "Создать точку"], peer_ids=adm)
async def create_pizzeria(message: Message) -> None:
    if not is_admin(message.from_id):
        return
    async with dialog_lock(message.peer_id):
        await bot.state_dispenser.set(message.peer_id, SuperStates.CREATE)
    await message.answer("Введите адрес точки для добавления")


@bot.on.message(state=SuperStates.CREATE)
async def create_handler(message: Message) -> None:
    async with dialog_lock(message.peer_id):
        if not await valid_address_input(message, SuperStates.CREATE):
            return
        piz = read_pizzeria()
        piz.append(message.text)
        piz.sort()
        write_pizzeria(piz)
        await bot.state_dispenser.delete(message.peer_id)
    await message.answer(f"Пиццерия по адресу {message.text} успешно добавлена")


@bot.on.message(text=["удалить точку", "Удалить точку"], peer_ids=adm)
async def delete_pizzeria(message: Message) -> None:
    if not is_admin(message.from_id):
        return
    async with dialog_lock(message.peer_id):
        await bot.state_dispenser.set(message.peer_id, SuperStates.DELETE)
    await message.answer("Введите адрес точки для удаления")


@bot.on.message(state=SuperStates.DELETE)
async def delete_handler(message: Message) -> None:
    async with dialog_lock(message.peer_id):
        if not await valid_address_input(message, SuperStates.DELETE):
            return
        piz = read_pizzeria()
        if message.text not in piz:
            await message.answer(
                f"Пиццерия по адресу {message.text} не найдена.\nОтправьте адрес заново"
            )
            return
        piz.remove(message.text)
        write_pizzeria(piz)
        await bot.state_dispenser.delete(message.peer_id)
    await message.answer(f"Пиццерия по адресу {message.text} успешно удалена")


@bot.on.message(fuzzy=["показать сводку"], peer_ids=adm)
async def show_stat(message: Message) -> None:
    if not is_admin(message.from_id):
        return
    order = read_order()
    total = {i: 0 for i in veg}
    total_text = "ИТОГО:\n"
    text = ""
    for i in order:
        if not order[i].get("pizzeria"):
            continue
        if order[i]["status"] == "approve":
            text += order[i]["pizzeria"] + ":\n"
            for j in order[i]["cart"]:
                text += j + " - " + str(order[i]["cart"][j]) + " кг\n"
                total[j] += order[i]["cart"][j]
            text += "\n"
    if not text:
        text = "Сводка пуста"
    await message.answer(text)
    for i in total:
        total_text += i + " - " + str(total[i]) + " кг\n"
    await message.answer(total_text)


@bot.on.message(fuzzy=["очистить сводку"], peer_ids=adm)
async def clear_stat(message: Message) -> None:
    if not is_admin(message.from_id):
        return
    order = read_order()
    for ord in order:
        order[ord]["status"] = "history"
    write_order(order)
    await message.answer("Сводка очищена")


@bot.on.raw_event(
    GroupEventType.MESSAGE_EVENT, MessageEvent, PayloadContainsRule({"cmd": "approve"})
)
async def send_answer(event: MessageEvent) -> None:
    payload = await callback_payload(event, "approve")
    if payload is None or not is_admin(event.object.user_id):
        return
    action = payload.get("action")
    order_id = payload.get("order_id")
    if (
        action not in ("approve", "decline")
        or type(order_id) is not int
        or order_id < 0
    ):
        return

    orders = read_order()
    order = orders.get(str(order_id))
    if order is None or order.get("status") != "pending":
        await notify(
            "decision_stale",
            event.object.peer_id,
            "Заказ больше не ожидает согласования.",
            order_id=order_id,
        )
        return

    order["status"] = action
    write_order(orders)
    answer = "принят" if action == "approve" else "отклонен"
    await notify(
        "decision_admin",
        event.object.peer_id,
        f"Заказ для {order['pizzeria']} {answer}",
        order_id=order_id,
    )
    result = await notify(
        "decision_client", order["user_id"], f"Ваш заказ {answer}", order_id=order_id
    )
    if result is not Delivery.SENT:
        await notify(
            "decision_alert",
            event.object.peer_id,
            f"Не удалось уведомить пользователя.\nЗаказ всё равно {answer}",
            order_id=order_id,
        )
