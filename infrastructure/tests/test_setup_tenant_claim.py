"""The setup script must never reset Cognito settings it doesn't mean to change.

UpdateUserPool resets every field it isn't sent. These tests use botocore's
Stubber: no network, and the test fails unless the update request carries
every existing setting with only the trigger changed.
"""

import sys
from pathlib import Path

import boto3
import pytest
from botocore.stub import Stubber

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cognito"))

import setup_tenant_claim as script  # noqa: E402

POOL_ID = "us-east-2_TESTPOOL"
LAMBDA_ARN = (
    "arn:aws:lambda:us-east-2:111122223333:function:enterprise-mind-pre-token-generation-dev"
)

EXISTING_POOL = {
    "Id": POOL_ID,
    "Name": "enterprise-mind",
    "Policies": {"PasswordPolicy": {"MinimumLength": 12, "RequireSymbols": True}},
    "MfaConfiguration": "OPTIONAL",
    "DeletionProtection": "ACTIVE",
    "AutoVerifiedAttributes": ["email"],
    "UserPoolTier": "ESSENTIALS",
    "VerificationMessageTemplate": {"DefaultEmailOption": "CONFIRM_WITH_CODE"},
    "EmailVerificationMessage": "Your code is {####}",  # legacy duplicate
    "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True, "UnusedAccountValidityDays": 7},
    "LambdaConfig": {},
    "EstimatedNumberOfUsers": 3,
}


def make_setup(apply: bool):
    setup = object.__new__(script.Setup)  # skip __init__: it calls STS
    setup.apply = apply
    setup.pool_id = POOL_ID
    setup.cognito = boto3.client(
        "cognito-idp",
        region_name="us-east-2",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    return setup


def test_trigger_update_keeps_every_other_pool_setting():
    setup = make_setup(apply=True)
    updated_pool = {
        **EXISTING_POOL,
        "LambdaConfig": {
            "PreTokenGenerationConfig": {"LambdaVersion": "V2_0", "LambdaArn": LAMBDA_ARN}
        },
    }

    with Stubber(setup.cognito) as stub:
        stub.add_response(
            "describe_user_pool", {"UserPool": EXISTING_POOL}, {"UserPoolId": POOL_ID}
        )
        stub.add_response(
            "update_user_pool",
            {},
            {
                "UserPoolId": POOL_ID,
                "Policies": {"PasswordPolicy": {"MinimumLength": 12, "RequireSymbols": True}},
                "MfaConfiguration": "OPTIONAL",
                "DeletionProtection": "ACTIVE",
                "AutoVerifiedAttributes": ["email"],
                "UserPoolTier": "ESSENTIALS",
                "VerificationMessageTemplate": {"DefaultEmailOption": "CONFIRM_WITH_CODE"},
                "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True},
                "LambdaConfig": {
                    "PreTokenGenerationConfig": {"LambdaVersion": "V2_0", "LambdaArn": LAMBDA_ARN}
                },
            },
        )
        stub.add_response("describe_user_pool", {"UserPool": updated_pool}, {"UserPoolId": POOL_ID})

        setup.trigger(LAMBDA_ARN)

        stub.assert_no_pending_responses()


def test_trigger_is_skipped_when_already_configured():
    setup = make_setup(apply=True)
    configured = {
        **EXISTING_POOL,
        "LambdaConfig": {
            "PreTokenGenerationConfig": {"LambdaVersion": "V2_0", "LambdaArn": LAMBDA_ARN}
        },
    }

    with Stubber(setup.cognito) as stub:
        # Only a describe is expected. An update call would fail the test.
        stub.add_response("describe_user_pool", {"UserPool": configured}, {"UserPoolId": POOL_ID})
        setup.trigger(LAMBDA_ARN)
        stub.assert_no_pending_responses()


def test_plan_mode_never_calls_update():
    setup = make_setup(apply=False)

    with Stubber(setup.cognito) as stub:
        stub.add_response(
            "describe_user_pool", {"UserPool": EXISTING_POOL}, {"UserPoolId": POOL_ID}
        )
        setup.trigger(LAMBDA_ARN)
        stub.assert_no_pending_responses()


def test_unexpected_drift_stops_the_script():
    before = {"MfaConfiguration": "OPTIONAL", "LambdaConfig": {}}
    after = {"MfaConfiguration": "OFF", "LambdaConfig": {"x": 1}}

    with pytest.raises(SystemExit):
        script.Setup.assert_only_changed(before, after, allowed={"LambdaConfig"})


SCHEMA = [
    {"Name": "sub", "Mutable": False},
    {"Name": "email", "Mutable": True},
    {"Name": "email_verified", "Mutable": True},
    {"Name": "custom:tenant_id", "Mutable": True},
]
LOCKED_CLIENT = {
    "UserPoolId": POOL_ID,
    "ClientId": "locked",
    "ClientName": "web",
    "WriteAttributes": ["email"],
    "CallbackURLs": ["http://localhost:5173/auth/callback"],
}
OPEN_CLIENT = {
    "UserPoolId": POOL_ID,
    "ClientId": "open",
    "ClientName": "leftover",
    "CallbackURLs": ["http://localhost:3000/"],
}


def test_locks_every_app_client_and_leaves_locked_ones_alone():
    setup = make_setup(apply=True)
    pool = {**EXISTING_POOL, "SchemaAttributes": SCHEMA}
    clients = [
        {"ClientId": "locked", "UserPoolId": POOL_ID, "ClientName": "web"},
        {"ClientId": "open", "UserPoolId": POOL_ID, "ClientName": "leftover"},
    ]

    with Stubber(setup.cognito) as stub:
        stub.add_response("describe_user_pool", {"UserPool": pool}, {"UserPoolId": POOL_ID})
        stub.add_response(
            "list_user_pool_clients",
            {"UserPoolClients": clients},
            {"UserPoolId": POOL_ID, "MaxResults": 60},
        )
        locked_args = {"UserPoolId": POOL_ID, "ClientId": "locked"}
        open_args = {"UserPoolId": POOL_ID, "ClientId": "open"}
        stub.add_response(
            "describe_user_pool_client", {"UserPoolClient": LOCKED_CLIENT}, locked_args
        )
        stub.add_response("describe_user_pool_client", {"UserPoolClient": OPEN_CLIENT}, open_args)
        # Only the open client is updated: its settings kept, writes narrowed to email.
        stub.add_response(
            "update_user_pool_client",
            {},
            {
                "UserPoolId": POOL_ID,
                "ClientId": "open",
                "ClientName": "leftover",
                "CallbackURLs": ["http://localhost:3000/"],
                "WriteAttributes": ["email"],
            },
        )
        stub.add_response(
            "describe_user_pool_client",
            {"UserPoolClient": {**OPEN_CLIENT, "WriteAttributes": ["email"]}},
            open_args,
        )

        setup.client_write_attributes()

        stub.assert_no_pending_responses()


def test_source_arn_reads_the_condition_lambda_writes():
    scoped = {"Condition": {"ArnLike": {"AWS:SourceArn": "arn:aws:cognito-idp:x:1:userpool/p"}}}

    assert script.source_arn(scoped) == "arn:aws:cognito-idp:x:1:userpool/p"
    assert script.source_arn({"Principal": {"Service": "cognito-idp.amazonaws.com"}}) is None
