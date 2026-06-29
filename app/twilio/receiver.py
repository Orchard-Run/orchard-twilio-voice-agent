import base64
import hashlib
import hmac
import logging
import os
from dataclasses import dataclass

import httpx

from app.retry import retry_request
from app.twilio import TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN

logger = logging.getLogger(__name__)


def verify_twilio_signature(
    signature: str,
    url: str,
    params: dict[str, str],
) -> bool:
    auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "")
    if not auth_token or not signature:
        return False

    sorted_params = sorted(params.items(), key=lambda item: item[0].lower())
    payload = url
    for key, value in sorted_params:
        payload += key + value

    expected = base64.b64encode(
        hmac.new(
            auth_token.encode(),
            payload.encode(),
            hashlib.sha1,
        ).digest(),
    ).decode()

    return hmac.compare_digest(signature, expected)


@dataclass
class TwilioPayload:
    sender_phone: str
    message_type: str  # "text" | "audio"
    message_sid: str
    text_body: str = ""
    media_url: str = ""
    media_mime_type: str = ""


def parse_twilio_webhook(form_data: dict[str, str]) -> TwilioPayload:
    raw_from = form_data.get("From", "")
    sender_phone = raw_from.removeprefix("whatsapp:")

    message_sid = form_data.get("MessageSid", "")

    if not sender_phone:
        msg = "missing From in Twilio payload"
        raise ValueError(msg)
    if not message_sid:
        msg = "missing MessageSid in Twilio payload"
        raise ValueError(msg)

    num_media_str = form_data.get("NumMedia", "0")
    num_media = int(num_media_str)

    if num_media > 0:
        media_url = form_data.get("MediaUrl0", "")
        if not media_url:
            msg = "missing MediaUrl0 in Twilio audio payload"
            raise ValueError(msg)
        return TwilioPayload(
            sender_phone=sender_phone,
            message_type="audio",
            message_sid=message_sid,
            media_url=media_url,
            media_mime_type=form_data.get("MediaContentType0", "audio/ogg"),
        )

    text_body = form_data.get("Body", "")
    if not text_body:
        msg = "missing Body in Twilio text payload"
        raise ValueError(msg)
    return TwilioPayload(
        sender_phone=sender_phone,
        message_type="text",
        message_sid=message_sid,
        text_body=text_body,
    )


async def download_twilio_audio(media_url: str) -> bytes:
    account_sid = TWILIO_ACCOUNT_SID
    auth_token = TWILIO_AUTH_TOKEN
    auth = base64.b64encode(
        f"{account_sid}:{auth_token}".encode(),
    ).decode()

    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        response = await retry_request(lambda: client.get(
            media_url,
            headers={"Authorization": f"Basic {auth}"},
        ))
        _ = response.raise_for_status()
        return response.content
