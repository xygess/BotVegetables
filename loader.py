from vkbottle.bot import Bot

from settings import get_settings


settings = get_settings()
adm = settings.vk_admin_ids
bot = Bot(token=settings.vk_token)
