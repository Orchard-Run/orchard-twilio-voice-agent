import base64
import logging
from typing import cast

import httpx

from app.retry import retry_request
from app.twilio import (
    TWILIO_ACCOUNT_SID,
    TWILIO_API_URL,
    TWILIO_AUTH_TOKEN,
    TWILIO_PHONE_NUMBER,
)

logger = logging.getLogger(__name__)


def _auth_header() -> str:
    auth = base64.b64encode(
        f"{TWILIO_ACCOUNT_SID}:{TWILIO_AUTH_TOKEN}".encode(),
    ).decode()
    return f"Basic {auth}"


def _to_whatsapp(phone: str) -> str:
    if phone.startswith("whatsapp:"):
        return phone
    return f"whatsapp:{phone}"


async def send_twilio_audio_message(
    to_phone: str,
    audio_url: str,
) -> dict[str, object]:
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await retry_request(lambda: client.post(
            f"{TWILIO_API_URL}/Messages.json",
            headers={"Authorization": _auth_header()},
            data={
                "From": _to_whatsapp(TWILIO_PHONE_NUMBER),
                "To": _to_whatsapp(to_phone),
                "MediaUrl": audio_url,
            },
        ))
        if response.is_error:
            logger.error(
                "send_twilio_audio_message failed [%s]: %s",
                response.status_code,
                response.text,
            )
        _ = response.raise_for_status()
        return cast("dict[str, object]", response.json())


async def send_twilio_text_message(
    to_phone: str,
    body: str,
) -> dict[str, object]:
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await retry_request(lambda: client.post(
            f"{TWILIO_API_URL}/Messages.json",
            headers={"Authorization": _auth_header()},
            data={
                "From": _to_whatsapp(TWILIO_PHONE_NUMBER),
                "To": _to_whatsapp(to_phone),
                "Body": body,
            },
        ))
        if response.is_error:
            logger.error(
                "send_twilio_text_message failed [%s]: %s",
                response.status_code,
                response.text,
            )
        _ = response.raise_for_status()
        return cast("dict[str, object]", response.json())
