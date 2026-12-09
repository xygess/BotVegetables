from datetime import datetime
from zoneinfo import ZoneInfo

from loader import adm, bot
from services.dialog import dialog_lock
from services.notifications import Delivery, notify
from storage import read_clients, remove_client


@bot.loop_wrapper.interval(minutes=1)
async def reminders_scheduler():
    now = datetime.now(ZoneInfo("Europe/Moscow"))

    if now.weekday() in (0, 3) and now.hour == 12 and now.minute == 0:
        await send_reminders()


async def send_reminders() -> None:
    for peer_id in read_clients()["users"]:
        async with dialog_lock(peer_id):
            result = await notify(
                "reminder", peer_id, "Не забудьте отправить новый заказ!"
            )
            removed = result is Delivery.DENIED and remove_client(peer_id)
        if result is Delivery.SENT:
            continue
        message = f"Не удалось отправить напоминание [id{peer_id}|пользователю]."
        if removed:
            message += "\nПользователь удален из рассылки."
        for admin_id in adm:
            await notify("reminder_alert", admin_id, message)
