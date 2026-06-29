import logging
import os
import uuid
from typing import cast

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import Response

from app.pipeline import convert_to_ogg, llm_chat
from app.providers.llm.base import BaseLLMProvider
from app.providers.loader import load_provider
from app.providers.stt.base import BaseSTTProvider
from app.providers.tts.base import BaseTTSProvider
from app.twilio.receiver import (
    download_twilio_audio,
    parse_twilio_webhook,
    verify_twilio_signature,
)
from app.twilio.sender import send_twilio_audio_message, send_twilio_text_message

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="Twilio WhatsApp Voice Agent")

TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")
audio_store: dict[str, bytes] = {}

stt_provider = cast(
    "BaseSTTProvider",
    load_provider("stt", "STT_PROVIDER", "orchardrun", BaseSTTProvider),
)
llm_provider = cast(
    "BaseLLMProvider",
    load_provider("llm", "LLM_PROVIDER", "openai", BaseLLMProvider),
)
tts_provider = cast(
    "BaseTTSProvider",
    load_provider("tts", "TTS_PROVIDER", "orchardrun", BaseTTSProvider),
)

logger.info(
    "Providers loaded: STT=%s LLM=%s TTS=%s",
    os.environ.get("STT_PROVIDER", "orchardrun"),
    os.environ.get("LLM_PROVIDER", "openai"),
    os.environ.get("TTS_PROVIDER", "orchardrun"),
)


@app.get("/webhook/twilio")
async def verify_twilio_webhook() -> Response:
    return Response(content="<Response></Response>", media_type="text/xml")


@app.post("/webhook/twilio")
async def receive_twilio_message(
    request: Request,
    background_tasks: BackgroundTasks,
) -> Response:
    form_data = cast("dict[str, str]", dict(await request.form()))

    if TWILIO_AUTH_TOKEN:
        signature = request.headers.get("X-Twilio-Signature", "")
        url = str(request.url)
        base_url = os.environ.get("BASE_URL", "")
        if base_url and request.url.path:
            url = f"{base_url.rstrip('/')}{request.url.path}"
        if not verify_twilio_signature(signature, url, form_data):
            logger.warning("Invalid Twilio signature for %s", url)
            return Response(
                content="<Response></Response>",
                media_type="text/xml",
                status_code=403,
            )

    try:
        payload = parse_twilio_webhook(form_data)
    except ValueError as e:
        logger.info("Skipping invalid Twilio message: %s", e)
        return Response(content="<Response></Response>", media_type="text/xml")

    if payload.message_type == "audio":
        logger.info(
            "Twilio audio message from %s (sid=%s)",
            payload.sender_phone,
            payload.message_sid,
        )
    else:
        logger.info(
            "Twilio text message from %s: %s",
            payload.sender_phone,
            payload.text_body[:200],
        )

    background_tasks.add_task(
        _process_twilio_message,
        message_type=payload.message_type,
        sender_phone=payload.sender_phone,
        media_url=payload.media_url,
        text_body=payload.text_body,
        _message_sid=payload.message_sid,
    )
    return Response(content="<Response></Response>", media_type="text/xml")


@app.get("/audio/{audio_id}.ogg")
async def serve_audio(audio_id: str) -> Response:
    audio_bytes = audio_store.pop(audio_id, None)
    if audio_bytes is None:
        raise HTTPException(status_code=404, detail="audio not found")
    return Response(content=audio_bytes, media_type="audio/ogg")


RESPONSE_TYPE = os.environ.get("RESPONSE_TYPE", "audio")


async def _process_twilio_message(
    message_type: str,
    sender_phone: str,
    media_url: str,
    text_body: str,
    _message_sid: str,
) -> None:
    try:
        if message_type == "audio":
            audio_bytes = await download_twilio_audio(media_url)
            logger.info("Downloaded %d bytes of audio", len(audio_bytes))
            user_text = await stt_provider.transcribe(audio_bytes)
            logger.info("STT result: %s", user_text[:200])
        else:
            user_text = text_body

        response_text = await llm_chat(user_text, sender_phone, llm_provider)

        if RESPONSE_TYPE == "text":
            _ = await send_twilio_text_message(sender_phone, response_text)
            logger.info("Sent text response to %s", sender_phone)
            return

        audio_response = await tts_provider.synthesize(response_text)
        logger.info("TTS generated %d bytes", len(audio_response))

        ogg_audio = convert_to_ogg(audio_response)

        audio_id = str(uuid.uuid4())
        audio_store[audio_id] = ogg_audio

        base_url = os.environ.get("BASE_URL", "").rstrip("/")
        audio_public_url = f"{base_url}/audio/{audio_id}.ogg"

        _ = await send_twilio_audio_message(sender_phone, audio_public_url)
        logger.info("Sent audio response to %s", sender_phone)
    except Exception:
        logger.exception("Failed to process Twilio message for %s", sender_phone)
