from keyboards import build_vegetable_keyboard
from loader import bot


async def check_replaced(order, pizzeria):
    for ord in order:
        if order[ord]["pizzeria"] == pizzeria and order[ord]["status"] != "history":
            order[ord]["status"] = "replaced"
    return order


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
