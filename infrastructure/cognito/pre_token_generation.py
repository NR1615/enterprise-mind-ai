"""Cognito Pre Token Generation trigger (V2 event format).

Cognito calls this at every sign-in and token refresh, just before it signs
the tokens. It copies the user's custom:tenant_id attribute into the access
token as a `tenant_id` claim. Cognito then signs the token, so the API can
trust the claim without looking anything up.

If the user has no tenant, no claim is added and the API rejects the
user's requests (fail closed). The Lambda never invents a tenant.
"""

TENANT_ATTRIBUTE = "custom:tenant_id"
TENANT_CLAIM = "tenant_id"


def handler(event, context):
    tenant_id = event["request"]["userAttributes"].get(TENANT_ATTRIBUTE)

    if tenant_id:
        event["response"]["claimsAndScopeOverrideDetails"] = {
            "accessTokenGeneration": {
                "claimsToAddOrOverride": {TENANT_CLAIM: tenant_id},
            },
        }

    return event
