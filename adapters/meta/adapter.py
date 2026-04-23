import hashlib
import hmac
from datetime import datetime, timezone

import requests

from core.domain.models import InboundMessage
from core.ports.message_receiver import MessageReceiverPort
from core.ports.notifier import NotifierPort

_GRAPH_API_BASE = "https://graph.facebook.com/v18.0"


class MetaAdapter(MessageReceiverPort, NotifierPort):
    """Implements both MessageReceiverPort and NotifierPort for Meta WhatsApp Cloud API."""

    def __init__(
        self,
        app_secret: str,
        verify_token: str,
        access_token: str,
        phone_number_id: str,
    ) -> None:
        self._app_secret = app_secret
        self._verify_token = verify_token
        self._access_token = access_token
        self._phone_number_id = phone_number_id

    # ------------------------------------------------------------------
    # MessageReceiverPort
    # ------------------------------------------------------------------

    def parse_inbound(self, raw_payload: dict) -> InboundMessage:
        """Parse and validate a Meta webhook payload into an InboundMessage.

        raw_payload keys:
          - body      (dict)  : parsed JSON payload
          - headers   (dict)  : HTTP request headers
          - raw_body  (bytes) : optional raw request body for HMAC verification
        """
        headers: dict = raw_payload.get("headers", {})
        body: dict = raw_payload.get("body", {})
        raw_body: bytes | None = raw_payload.get("raw_body")

        # Validate HMAC-SHA256 signature when raw_body is provided
        signature_header = headers.get("X-Hub-Signature-256") or headers.get(
            "x-hub-signature-256"
        )
        if raw_body is not None:
            if not signature_header:
                raise ValueError("Missing X-Hub-Signature-256 header")
            self._verify_signature(raw_body, signature_header)

        # Validate object type
        if body.get("object") != "whatsapp_business_account":
            raise ValueError(
                f"Unexpected object type: {body.get('object')!r}"
            )

        # Extract message from nested structure
        try:
            entry = body["entry"][0]
            change = entry["changes"][0]
            value = change["value"]
            messages = value.get("messages")
            if not messages:
                raise ValueError("No messages in payload")
            message = messages[0]
            phone_number: str = message["from"]
            text: str = message["text"]["body"]
            ts_raw: str = message["timestamp"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError(f"Invalid webhook payload structure: {exc}") from exc

        timestamp = datetime.fromtimestamp(int(ts_raw), tz=timezone.utc)
        return InboundMessage(
            phone_number=phone_number,
            text=text,
            timestamp=timestamp,
        )

    def verify_webhook(self, params: dict) -> str:
        """Validate hub.verify_token and return hub.challenge.

        Raises ValueError if the token does not match.
        """
        token = params.get("hub.verify_token")
        challenge = params.get("hub.challenge")
        if token != self._verify_token:
            raise ValueError(
                f"Verify token mismatch: received {token!r}"
            )
        return challenge

    # ------------------------------------------------------------------
    # NotifierPort
    # ------------------------------------------------------------------

    def send_message(self, phone_number: str, text: str) -> None:
        """Send a WhatsApp text message via the Meta Graph API."""
        url = f"{_GRAPH_API_BASE}/{self._phone_number_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": phone_number,
            "type": "text",
            "text": {"body": text},
        }
        response = requests.post(
            url,
            json=payload,
            headers=self._auth_headers(),
            timeout=10,
        )
        response.raise_for_status()

    def place_call(self, phone_number: str, message: str) -> str:
        """Place a voice call via the Meta Graph API calls endpoint.

        Returns 'answered' or 'unanswered' based on the response status field.
        """
        url = f"{_GRAPH_API_BASE}/{self._phone_number_id}/calls"
        payload = {
            "messaging_product": "whatsapp",
            "to": phone_number,
            "message": message,
        }
        response = requests.post(
            url,
            json=payload,
            headers=self._auth_headers(),
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        status = data.get("status", "")
        return "answered" if status == "answered" else "unanswered"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _auth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self._access_token}"}

    def _verify_signature(self, raw_body: bytes, signature_header: str) -> None:
        """Raise ValueError if the HMAC-SHA256 signature does not match."""
        expected_prefix = "sha256="
        if not signature_header.startswith(expected_prefix):
            raise ValueError(
                f"Unexpected signature format: {signature_header!r}"
            )
        received_digest = signature_header[len(expected_prefix):]
        computed_digest = hmac.new(
            self._app_secret.encode(),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(computed_digest, received_digest):
            raise ValueError("X-Hub-Signature-256 verification failed")
