# Регистрация при импорте: сначала напоминания, затем заказы и администрирование.
# isort: off
from loader import bot
import reminders  # noqa: F401
import handlers.order
import handlers.admin  # noqa: F401
# isort: on

bot.run_forever()
