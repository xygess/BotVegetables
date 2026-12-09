# Регистрация при импорте: сначала напоминания, затем заказы и администрирование.
# isort: off
from loader import bot
import reminders  # noqa: F401
import handlers.order
import handlers.admin  # noqa: F401
from services.notifications import configure_notification_logging
# isort: on

configure_notification_logging()
bot.run_forever()
