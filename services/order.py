from keyboards import build_vegetable_keyboard
from loader import bot
from services.prepare_data import prepare_json
from storage import read_order, write_order


def _replace_orders(orders: dict, pizzeria: str, previous_status: str) -> None:
    for order in orders.values():
        if order.get("pizzeria") == pizzeria and order.get("status") == previous_status:
            order["status"] = "replaced"


def has_submission(orders: dict, draft_id: str) -> bool:
    return any(order.get("draft_id") == draft_id for order in orders.values())


def create_order(payload: dict) -> int | None:
    # Keep the entire read/modify/write synchronous on the bot's event loop.
    orders = read_order()
    if has_submission(orders, payload["draft_id"]):
        return None
    prepare_json(orders)
    _replace_orders(orders, payload["pizzeria"], "pending")
    order_id = int(next(reversed(orders))) + 1 if orders else 0
    orders[order_id] = payload
    write_order(orders)
    return order_id


def decide_order(order_id: int, action: str) -> dict | None:
    if action not in ("approve", "decline"):
        raise ValueError("Недопустимое решение по заказу")
    orders = read_order()
    order = orders.get(str(order_id))
    if order is None or order.get("status") != "pending":
        return None
    if action == "approve":
        _replace_orders(orders, order["pizzeria"], "approve")
    order["status"] = action
    write_order(orders)
    return order


def archive_approved_orders() -> None:
    orders = read_order()
    for order in orders.values():
        if order.get("status") == "approve":
            order["status"] = "history"
    write_order(orders)


async def send_vegetables(peer_id):
    keyboard = build_vegetable_keyboard()
    await bot.api.messages.send(
        peer_id=peer_id, random_id=0, message="Выберите товар", keyboard=keyboard
    )


async def replace_message(event, text, keyboard):
    await event.ctx_api.messages.delete(
        peer_id=event.object.peer_id,
        cmids=event.object.conversation_message_id,
        delete_for_all=True,
    )
    await bot.api.messages.send(
        peer_id=event.object.peer_id, message=text, random_id=0, keyboard=keyboard
    )
