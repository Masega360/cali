"""Lambda entry points for the Cali WhatsApp Calendar Assistant.

webhook_handler  — receives inbound WhatsApp messages and webhook verifications.
notification_handler — invoked by EventBridge Scheduler to fire notifications,
                       retries, and escalations.
"""
from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

# ---------------------------------------------------------------------------
# Environment variable helpers
# ---------------------------------------------------------------------------

def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _optional_env(name: str, default: str) -> str:
    return os.environ.get(name, default)


# ---------------------------------------------------------------------------
# Adapter / use-case factory (built once per cold start)
# ---------------------------------------------------------------------------

def _build_use_cases():
    """Instantiate all adapters and wire them into use cases."""
    from adapters.meta.adapter import MetaAdapter
    from adapters.bedrock.adapter import BedrockAdapter
    from adapters.dynamodb.adapter import DynamoDBAdapter
    from adapters.eventbridge.adapter import EventBridgeAdapter

    from core.usecases.delete_event import DeleteEventUseCase
    from core.usecases.escalate import EscalateUseCase
    from core.usecases.handle_acknowledgement import HandleAcknowledgementUseCase
    from core.usecases.receive_message import ReceiveMessageUseCase
    from core.usecases.trigger_notification import TriggerNotificationUseCase

    # -- Adapters ------------------------------------------------------------
    meta_adapter = MetaAdapter(
        app_secret=_require_env("META_APP_SECRET"),
        verify_token=_require_env("META_VERIFY_TOKEN"),
        access_token=_require_env("META_ACCESS_TOKEN"),
        phone_number_id=_require_env("META_PHONE_NUMBER_ID"),
    )

    bedrock_adapter = BedrockAdapter(
        phone_number="",  # overridden per-message inside ReceiveMessageUseCase
        model_id=_optional_env(
            "BEDROCK_MODEL_ID",
            "anthropic.claude-3-haiku-20240307-v1:0",
        ),
    )

    dynamodb_adapter = DynamoDBAdapter(
        table_name=_optional_env("DYNAMODB_TABLE_NAME", "cali-events"),
    )

    eventbridge_adapter = EventBridgeAdapter(
        lambda_arn=_require_env("EVENTBRIDGE_LAMBDA_ARN"),
        role_arn=_require_env("EVENTBRIDGE_ROLE_ARN"),
    )

    # -- Use cases -----------------------------------------------------------
    delete_event_uc = DeleteEventUseCase(
        event_store=dynamodb_adapter,
        scheduler=eventbridge_adapter,
    )

    handle_ack_uc = HandleAcknowledgementUseCase(
        event_store=dynamodb_adapter,
        scheduler=eventbridge_adapter,
        notifier=meta_adapter,
    )

    escalate_uc = EscalateUseCase(
        event_store=dynamodb_adapter,
        notifier=meta_adapter,
    )

    trigger_notification_uc = TriggerNotificationUseCase(
        event_store=dynamodb_adapter,
        scheduler=eventbridge_adapter,
        notifier=meta_adapter,
        escalate_use_case=escalate_uc,
    )

    receive_message_uc = ReceiveMessageUseCase(
        message_receiver=meta_adapter,
        ai_parser=bedrock_adapter,
        event_store=dynamodb_adapter,
        scheduler=eventbridge_adapter,
        notifier=meta_adapter,
        handle_acknowledgement_use_case=handle_ack_uc,
        delete_event_use_case=delete_event_uc,
    )

    return meta_adapter, receive_message_uc, trigger_notification_uc, escalate_uc


# ---------------------------------------------------------------------------
# webhook_handler
# ---------------------------------------------------------------------------

def webhook_handler(event: dict, context) -> dict:
    """API Gateway proxy Lambda handler for inbound WhatsApp webhooks.

    Routes:
      GET  /webhook  — Meta webhook verification challenge
      POST /webhook  — Inbound WhatsApp message

    Returns HTTP 200 within 5 seconds; HTTP 400 on unparseable payload.

    Requirements: 1.2, 1.3, 1.4, 8.6
    """
    meta_adapter, receive_message_uc, _, _ = _build_use_cases()

    http_method = event.get("httpMethod", "")

    # -- GET: webhook verification -------------------------------------------
    if http_method == "GET":
        params = event.get("queryStringParameters") or {}
        try:
            challenge = meta_adapter.verify_webhook(params)
        except ValueError as exc:
            logger.warning("Webhook verification failed: %s", exc)
            return {"statusCode": 403, "body": str(exc)}
        return {"statusCode": 200, "body": challenge}

    # -- POST: inbound message -----------------------------------------------
    if http_method == "POST":
        raw_body = event.get("body") or ""
        headers = event.get("headers") or {}

        try:
            body = json.loads(raw_body)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning("Failed to parse request body: %s", exc)
            return {"statusCode": 400, "body": "Invalid JSON body"}

        payload = {
            "body": body,
            "headers": headers,
            "raw_body": raw_body.encode() if isinstance(raw_body, str) else raw_body,
        }

        try:
            receive_message_uc.execute(payload)
        except ValueError as exc:
            logger.warning("Failed to process inbound message: %s", exc)
            return {"statusCode": 400, "body": str(exc)}
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected error processing message: %s", exc)
            return {"statusCode": 200, "body": "OK"}

        return {"statusCode": 200, "body": "OK"}

    # -- Unsupported method --------------------------------------------------
    logger.warning("Unsupported HTTP method: %s", http_method)
    return {"statusCode": 405, "body": "Method Not Allowed"}


# ---------------------------------------------------------------------------
# notification_handler
# ---------------------------------------------------------------------------

def notification_handler(event: dict, context) -> None:
    """EventBridge Scheduler Lambda handler for notifications, retries, and escalations.

    Expected payload format:
      {
        "type": "NOTIFICATION" | "RETRY" | "ESCALATION",
        "event_id": "...",
        "notification_id": "...",
        "retry_count": 0
      }

    Requirements: 4.2, 6.1, 7.1
    """
    _, _, trigger_notification_uc, escalate_uc = _build_use_cases()

    notification_type = event.get("type")
    event_id = event.get("event_id")
    notification_id = event.get("notification_id")
    retry_count = event.get("retry_count", 0)

    if notification_type in ("NOTIFICATION", "RETRY"):
        logger.info(
            "Triggering notification: event_id=%s notification_id=%s retry_count=%s",
            event_id,
            notification_id,
            retry_count,
        )
        trigger_notification_uc.execute(event_id, notification_id, retry_count)

    elif notification_type == "ESCALATION":
        logger.info(
            "Escalating notification: event_id=%s notification_id=%s",
            event_id,
            notification_id,
        )
        escalate_uc.execute(event_id, notification_id)

    else:
        logger.warning("Unknown notification type: %s", notification_type)
