import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cognito"))

from pre_token_generation import handler  # noqa: E402


def make_event(user_attributes: dict) -> dict:
    # Shape of a real V2 event, trimmed to the fields Cognito always sends.
    return {
        "version": "2",
        "triggerSource": "TokenGeneration_HostedAuth",
        "request": {"userAttributes": user_attributes, "groupConfiguration": {}},
        "response": {"claimsAndScopeOverrideDetails": None},
    }


def test_copies_tenant_attribute_into_the_access_token():
    event = handler(make_event({"sub": "u1", "custom:tenant_id": "acme"}), None)

    claims = event["response"]["claimsAndScopeOverrideDetails"]
    assert claims == {"accessTokenGeneration": {"claimsToAddOrOverride": {"tenant_id": "acme"}}}


def test_adds_no_claim_when_the_user_has_no_tenant():
    event = handler(make_event({"sub": "u1"}), None)

    assert event["response"]["claimsAndScopeOverrideDetails"] is None
