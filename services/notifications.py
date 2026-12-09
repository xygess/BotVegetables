import logging
from enum import Enum, auto

from aiohttp import ClientConnectionError, ClientPayloadError
from vkbottle import Keyboard
from vkbottle.exception_factory import VKAPIError

from keyboards import build_approve_keyboard
from loader import adm, bot
from services.prepare_data import order_text

logger = logging.getLogger(__name__)


def _omit_vk_error_parameters(record: logging.LogRecord) -> bool:
    # VKBottle 4.9.0 logs the raw extra response fields here, before raising.
    return not (record.module == "base_exceptions" and record.funcName == "__init__")


def configure_notification_logging() -> None:
    logging.getLogger("vkbottle").addFilter(_omit_vk_error_parameters)
    logger.setLevel(logging.INFO)
    if not logger.hasHandlers():
        logger.addHandler(logging.StreamHandler())


class Delivery(Enum):
    SENT = auto()
    DENIED = auto()
    FAILED = auto()


def log_failure(
    operation: str, peer_id: int, order_id: int | None, exc: Exception
) -> Delivery:
    code = None
    if isinstance(exc, VKAPIError):
        category = "vk"
        code = getattr(exc, "code", None)
    elif isinstance(exc, (OSError, ClientConnectionError, ClientPayloadError)):
        category = "network"
    else:
        category = "unknown"
    logger.warning(
        "operation=%s peer_id=%s order_id=%s result=failed category=%s vk_code=%s",
        operation,
        peer_id,
        order_id,
        category,
        code,
    )
    return Delivery.DENIED if code == 901 else Delivery.FAILED


async def notify(
    operation: str,
    peer_id: int,
    message: str,
    *,
    order_id: int | None = None,
    keyboard: Keyboard | None = None,
) -> Delivery:
    options = {"keyboard": keyboard} if keyboard is not None else {}
    try:
        await bot.api.messages.send(
            peer_id=peer_id, message=message, random_id=0, **options
        )
    except Exception as exc:
        return log_failure(operation, peer_id, order_id, exc)
    logger.info(
        "operation=%s peer_id=%s order_id=%s result=sent", operation, peer_id, order_id
    )
    return Delivery.SENT


async def send_to_adm(order_id: int, payload: dict) -> int:
    keyboard = build_approve_keyboard(order_id)
    cart = order_text(payload["cart"])
    message = f"""Новый заказ для {payload["pizzeria"]}
[id{payload["user_id"]}|Связаться]
{cart}"""
    delivered = 0
    for user_id in adm:
        result = await notify(
            "new_order", user_id, message, order_id=order_id, keyboard=keyboard
        )
        if result is Delivery.SENT:
            delivered += 1
    return delivered
