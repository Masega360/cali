"""Unit tests for MetaAdapter — Requirements 1.1, 1.3, 1.4."""
import hashlib
import hmac
import json
from datetime import datetime, timezone

import pytest

from adapters.meta.adapter import MetaAdapter
from core.domain.models import InboundMessage

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

APP_SECRET = "test_app_secret"
VERIFY_TOKEN = "test_verify_token"
ACCESS_TOKEN = "test_access_token"
PHONE_NUMBER_ID = "123456789"


@pytest.fixture
def adapter() -> MetaAdapter:
    return MetaAdapter(
        app_secret=APP_SECRET,
        verify_token=VERIFY_TOKEN,
        access_token=ACCESS_TOKEN,
        phone_number_id=PHONE_NUMBER_ID,
    )


def _make_body(phone: str = "15550001234", text: str = "Hello", ts: int = 1700000000) -> dict:
    """Build a minimal valid WhatsApp webhook body."""
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "from": phone,
                                    "timestamp": str(ts),
                                    "text": {"body": text},
                                }
                            ]
                        }
                    }
                ]
            }
        ],
    }


def _sign(body_bytes: bytes, secret: str = APP_SECRET) -> str:
    digest = hmac.new(secret.encode(), body_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


# ---------------------------------------------------------------------------
# parse_inbound tests
# ---------------------------------------------------------------------------

class TestParseInbound:
    def test_valid_payload_with_correct_signature(self, adapter: MetaAdapter):
        """Validates Requirement 1.1 — extract phone number and text from a valid payload."""
        body = _make_body(phone="15550001234", text="Meeting tomorrow at 10am", ts=1700000000)
        raw_body = json.dumps(body).encode()
        sig = _sign(raw_body)

        result = adapter.parse_inbound({
            "body": body,
            "headers": {"X-Hub-Signature-256": sig},
            "raw_body": raw_body,
        })

        assert isinstance(result, InboundMessage)
        assert result.phone_number == "15550001234"
        assert result.text == "Meeting tomorrow at 10am"
        assert result.timestamp == datetime.fromtimestamp(1700000000, tz=timezone.utc)

    def test_missing_signature_header_raises(self, adapter: MetaAdapter):
        """Validates Requirement 1.4 — missing signature when raw_body present raises ValueError."""
        body = _make_body()
        raw_body = json.dumps(body).encode()

        with pytest.raises(ValueError, match="Missing X-Hub-Signature-256"):
            adapter.parse_inbound({
                "body": body,
                "headers": {},
                "raw_body": raw_body,
            })

    def test_incorrect_signature_raises(self, adapter: MetaAdapter):
        """Validates Requirement 1.4 — wrong HMAC signature raises ValueError."""
        body = _make_body()
        raw_body = json.dumps(body).encode()
        bad_sig = _sign(raw_body, secret="wrong_secret")

        with pytest.raises(ValueError, match="X-Hub-Signature-256 verification failed"):
            adapter.parse_inbound({
                "body": body,
                "headers": {"X-Hub-Signature-256": bad_sig},
                "raw_body": raw_body,
            })

    def test_malformed_body_missing_messages_raises(self, adapter: MetaAdapter):
        """Validates Requirement 1.4 — payload without messages key raises ValueError."""
        body = {
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"value": {}}]}],
        }

        with pytest.raises(ValueError):
            adapter.parse_inbound({"body": body, "headers": {}})

    def test_wrong_object_type_raises(self, adapter: MetaAdapter):
        """Validates Requirement 1.4 — unexpected object type raises ValueError."""
        body = _make_body()
        body["object"] = "instagram"

        with pytest.raises(ValueError, match="Unexpected object type"):
            adapter.parse_inbound({"body": body, "headers": {}})


# ---------------------------------------------------------------------------
# verify_webhook tests
# ---------------------------------------------------------------------------

class TestVerifyWebhook:
    def test_matching_token_returns_challenge(self, adapter: MetaAdapter):
        """Validates Requirement 1.3 — correct token returns the challenge string."""
        result = adapter.verify_webhook({
            "hub.verify_token": VERIFY_TOKEN,
            "hub.challenge": "abc123",
        })
        assert result == "abc123"

    def test_non_matching_token_raises(self, adapter: MetaAdapter):
        """Validates Requirement 1.3 — wrong token raises ValueError."""
        with pytest.raises(ValueError, match="Verify token mismatch"):
            adapter.verify_webhook({
                "hub.verify_token": "wrong_token",
                "hub.challenge": "abc123",
            })
