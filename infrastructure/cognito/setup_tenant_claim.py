"""Put a signed tenant_id claim in Cognito access tokens.

Idempotent: every step checks the current state and only acts when needed.
Without --apply it prints the plan and changes nothing.

    set -a; source backend/.env; set +a
    python infrastructure/cognito/setup_tenant_claim.py                 # plan
    python infrastructure/cognito/setup_tenant_claim.py --apply         # do it
    python infrastructure/cognito/setup_tenant_claim.py --apply --assign-existing-users demo

Steps:
1. Add the custom:tenant_id attribute to the user pool. Irreversible:
   Cognito can't delete a custom attribute.
2. Remove custom:tenant_id, the *_verified flags and identities from every app client's
   WriteAttributes, so users can't change their own tenant.
3. Create the Lambda's IAM role and the Pre Token Generation Lambda.
4. Allow Cognito, and only this user pool, to invoke the Lambda.
5. Set the Lambda as the pool's Pre Token Generation trigger (V2 event).
6. Optionally give existing users without a tenant a tenant.

Watch out: UpdateUserPool and UpdateUserPoolClient reset every setting you
don't pass. This script sends the full current config back with one change,
then re-reads it and fails if anything else moved.
"""

import argparse
import copy
import io
import json
import os
import ssl
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import boto3
import certifi
from botocore.exceptions import ClientError

TENANT_ATTRIBUTE = "tenant_id"  # Cognito adds the "custom:" prefix
TENANT_ATTRIBUTE_FULL = f"custom:{TENANT_ATTRIBUTE}"
LAMBDA_NAME = "enterprise-mind-pre-token-generation-dev"
ROLE_NAME = f"{LAMBDA_NAME}-role"
PERMISSION_SID = "cognito-pre-token-generation"
HANDLER_FILE = Path(__file__).with_name("pre_token_generation.py")
LAMBDA_SETTINGS = {
    "Runtime": "python3.13",
    "Architectures": ["arm64"],
    "Handler": "pre_token_generation.handler",
    "Timeout": 3,
    "MemorySize": 128,
}
# Users must never edit these themselves: their tenant, verification flags, and
# links to external identity providers.
NEVER_USER_WRITABLE = {
    TENANT_ATTRIBUTE_FULL,
    "email_verified",
    "phone_number_verified",
    "identities",
}


def source_arn(statement: dict) -> str | None:
    """The SourceArn a Lambda policy statement is limited to, if any."""
    condition = statement.get("Condition", {})
    for operator in ("ArnLike", "ArnEquals", "StringEquals", "StringLike"):
        arn = condition.get(operator, {}).get("AWS:SourceArn")
        if arn:
            return arn
    return None


class Setup:
    def __init__(self, session: boto3.Session, pool_id: str, apply: bool):
        self.apply = apply
        self.pool_id = pool_id
        self.cognito = session.client("cognito-idp")
        self.iam = session.client("iam")
        self.lambda_ = session.client("lambda")
        self.account = session.client("sts").get_caller_identity()["Account"]
        self.region = session.region_name
        self.pool_arn = f"arn:aws:cognito-idp:{self.region}:{self.account}:userpool/{pool_id}"
        self.lambda_arn = f"arn:aws:lambda:{self.region}:{self.account}:function:{LAMBDA_NAME}"

    # helpers

    def step(self, name: str, needed: bool, detail: str = "") -> bool:
        state = ("WILL CHANGE" if not self.apply else "CHANGING") if needed else "ok"
        print(f"[{state:>11}] {name}{f': {detail}' if detail else ''}")
        return needed and self.apply

    def describe_pool(self) -> dict:
        return self.cognito.describe_user_pool(UserPoolId=self.pool_id)["UserPool"]

    def describe_client(self, client_id: str) -> dict:
        return self.cognito.describe_user_pool_client(UserPoolId=self.pool_id, ClientId=client_id)[
            "UserPoolClient"
        ]

    def client_ids(self) -> list[str]:
        paginator = self.cognito.get_paginator("list_user_pool_clients")
        return [
            client["ClientId"]
            for page in paginator.paginate(UserPoolId=self.pool_id, MaxResults=60)
            for client in page["UserPoolClients"]
        ]

    def full_update_params(self, operation: str, current: dict) -> dict:
        """Copy every field of `current` that `operation` accepts, so nothing resets."""
        accepted = self.cognito.meta.service_model.operation_model(operation).input_shape.members
        return {k: copy.deepcopy(v) for k, v in current.items() if k in accepted}

    @staticmethod
    def assert_only_changed(before: dict, after: dict, allowed: set[str]) -> None:
        ignore = allowed | {"LastModifiedDate", "EstimatedNumberOfUsers"}
        changed = [
            k
            for k in before.keys() | after.keys()
            if k not in ignore and before.get(k) != after.get(k)
        ]
        if changed:
            for key in sorted(changed):
                print(f"  {key}:\n    before: {before.get(key)!r}\n    after:  {after.get(key)!r}")
            sys.exit(
                "STOPPED: the update was applied, but the settings above also moved. Review them."
            )
        print("            verified: no other setting changed")

    # steps

    def preflight_iam(self) -> bool:
        """Check for IAM access before changing anything, so --apply can't stop halfway."""
        try:
            self.iam.get_role(RoleName=ROLE_NAME)
        except self.iam.exceptions.NoSuchEntityException:
            pass  # allowed to look; the role just doesn't exist yet
        except ClientError as error:
            if error.response["Error"]["Code"] != "AccessDenied":
                raise
            message = (
                "this identity can't use IAM, and the Lambda needs an IAM role\n"
                "(PowerUserAccess deliberately excludes IAM). Use an administrator\n"
                "profile for this one-off setup:  --profile <admin-profile>"
            )
            if self.apply:
                sys.exit(f"ABORT before any change: {message}")
            print(f"[    BLOCKED] {message}")
            return False
        return True

    def custom_attribute(self) -> None:
        names = {a["Name"] for a in self.describe_pool()["SchemaAttributes"]}
        if self.step("custom attribute custom:tenant_id", TENANT_ATTRIBUTE_FULL not in names):
            self.cognito.add_custom_attributes(
                UserPoolId=self.pool_id,
                CustomAttributes=[
                    {
                        "Name": TENANT_ATTRIBUTE,
                        "AttributeDataType": "String",
                        "Mutable": True,  # admins must be able to move a user
                        "StringAttributeConstraints": {"MinLength": "1", "MaxLength": "64"},
                    }
                ],
            )

    def client_write_attributes(self) -> None:
        """Every app client, not just the app's: an attribute a user changes through
        any client applies to that user everywhere."""
        pool = self.describe_pool()
        mutable = {a["Name"] for a in pool["SchemaAttributes"] if a.get("Mutable")}
        wanted = sorted(mutable - NEVER_USER_WRITABLE)

        for client_id in self.client_ids():
            current = self.describe_client(client_id)
            existing = current.get("WriteAttributes")
            open_to_users = sorted(NEVER_USER_WRITABLE & set(existing or mutable))
            name = f"app client {current['ClientName']!r} blocks user writes to tenant"
            detail = f"users can write {open_to_users}" if open_to_users else ""
            if self.step(name, bool(open_to_users), detail):
                params = self.full_update_params("UpdateUserPoolClient", current)
                params["WriteAttributes"] = wanted
                self.cognito.update_user_pool_client(**params)
                after = self.describe_client(client_id)
                self.assert_only_changed(current, after, {"WriteAttributes"})

    def role(self) -> str:
        try:
            arn = self.iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]
            self.step(f"IAM role {ROLE_NAME}", False)
            return arn
        except self.iam.exceptions.NoSuchEntityException:
            pass
        if not self.step(f"IAM role {ROLE_NAME}", True):
            return f"arn:aws:iam::{self.account}:role/{ROLE_NAME}"
        arn = self.iam.create_role(
            RoleName=ROLE_NAME,
            AssumeRolePolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Principal": {"Service": "lambda.amazonaws.com"},
                            "Action": "sts:AssumeRole",
                        }
                    ],
                }
            ),
            Description="Pre Token Generation Lambda: CloudWatch Logs only",
        )["Role"]["Arn"]
        # Least privilege: the function only needs to write its own logs.
        self.iam.attach_role_policy(
            RoleName=ROLE_NAME,
            PolicyArn="arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
        )
        return arn

    @staticmethod
    def build_zip() -> bytes:
        # Fixed timestamp so the same code always gives the same hash.
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            info = zipfile.ZipInfo("pre_token_generation.py", date_time=(2020, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            zf.writestr(info, HANDLER_FILE.read_bytes())
        return buffer.getvalue()

    def deployed_code(self) -> bytes | None:
        """The handler file as deployed, however it was packaged (script or console)."""
        location = self.lambda_.get_function(FunctionName=LAMBDA_NAME)["Code"]["Location"]
        # python.org builds of Python on macOS don't use the system certificate
        # store; certifi's CA bundle (installed with boto3) works everywhere.
        tls = ssl.create_default_context(cafile=certifi.where())
        with urllib.request.urlopen(location, timeout=10, context=tls) as response:
            archive = zipfile.ZipFile(io.BytesIO(response.read()))
        try:
            return archive.read(HANDLER_FILE.name)
        except KeyError:
            return None

    def function_drift(self, config: dict, role_arn: str) -> list[str]:
        wanted = {
            "Handler": LAMBDA_SETTINGS["Handler"],
            "Runtime": LAMBDA_SETTINGS["Runtime"],
            "Role": role_arn,
            "Architectures": LAMBDA_SETTINGS["Architectures"],
        }
        drift = [
            f"{k} is {config.get(k)!r}, want {v!r}" for k, v in wanted.items() if config.get(k) != v
        ]
        code = self.deployed_code()
        if code is None:
            drift.append(f"no {HANDLER_FILE.name} in the deployed code")
        elif code.strip() != HANDLER_FILE.read_bytes().strip():
            drift.append(f"deployed code differs from {HANDLER_FILE.name}")
        return drift

    def function(self, role_arn: str) -> str:
        try:
            config = self.lambda_.get_function_configuration(FunctionName=LAMBDA_NAME)
        except self.lambda_.exceptions.ResourceNotFoundException:
            config = None

        if config is None:
            if self.step(f"Lambda {LAMBDA_NAME}", True, "create"):
                # A brand-new IAM role takes a few seconds to become assumable.
                for attempt in range(10):
                    try:
                        self.lambda_.create_function(
                            FunctionName=LAMBDA_NAME,
                            Role=role_arn,
                            Code={"ZipFile": self.build_zip()},
                            Description="Copies custom:tenant_id into Cognito access tokens",
                            **LAMBDA_SETTINGS,
                        )
                        break
                    except ClientError as error:
                        if "cannot be assumed" not in str(error) or attempt == 9:
                            raise
                        time.sleep(3)
                self.lambda_.get_waiter("function_active_v2").wait(FunctionName=LAMBDA_NAME)
            return self.lambda_arn

        drift = self.function_drift(config, role_arn)
        if self.step(f"Lambda {LAMBDA_NAME}", bool(drift), "; ".join(drift)):
            self.lambda_.update_function_code(
                FunctionName=LAMBDA_NAME,
                ZipFile=self.build_zip(),
                Architectures=LAMBDA_SETTINGS["Architectures"],
            )
            self.lambda_.get_waiter("function_updated_v2").wait(FunctionName=LAMBDA_NAME)
            settings = {k: v for k, v in LAMBDA_SETTINGS.items() if k != "Architectures"}
            self.lambda_.update_function_configuration(
                FunctionName=LAMBDA_NAME, Role=role_arn, **settings
            )
            self.lambda_.get_waiter("function_updated_v2").wait(FunctionName=LAMBDA_NAME)
        return self.lambda_arn

    def invoke_permission(self) -> None:
        """Cognito may invoke the Lambda, but only on behalf of this user pool.

        A statement for the Cognito service without a SourceArn would let any
        user pool, in any account, invoke the function (the confused deputy problem).
        """
        try:
            policy = json.loads(self.lambda_.get_policy(FunctionName=LAMBDA_NAME)["Policy"])
            statements = policy["Statement"]
        except self.lambda_.exceptions.ResourceNotFoundException:
            statements = []

        cognito = [
            s
            for s in statements
            if s.get("Principal", {}).get("Service") == "cognito-idp.amazonaws.com"
        ]
        scoped = [s for s in cognito if source_arn(s) == self.pool_arn]
        too_broad = [s["Sid"] for s in cognito if source_arn(s) is None]

        if too_broad:
            print(f"[    WARNING] statements let ANY user pool invoke the Lambda: {too_broad}")

        if self.step("Cognito may invoke the Lambda (this pool only)", not scoped):
            self.lambda_.add_permission(
                FunctionName=LAMBDA_NAME,
                StatementId=PERMISSION_SID,
                Action="lambda:InvokeFunction",
                Principal="cognito-idp.amazonaws.com",
                SourceArn=self.pool_arn,  # stops other user pools from invoking it
                SourceAccount=self.account,
            )

    def trigger(self, lambda_arn: str) -> None:
        current = self.describe_pool()
        config = (current.get("LambdaConfig") or {}).get("PreTokenGenerationConfig") or {}
        needed = config.get("LambdaArn") != lambda_arn or config.get("LambdaVersion") != "V2_0"
        if self.step("pool Pre Token Generation trigger (V2)", needed):
            params = self.full_update_params("UpdateUserPool", current)
            params["UserPoolId"] = self.pool_id
            # Legacy duplicates that Cognito rejects when the newer field is also sent.
            if "VerificationMessageTemplate" in params:
                for legacy in (
                    "EmailVerificationMessage",
                    "EmailVerificationSubject",
                    "SmsVerificationMessage",
                ):
                    params.pop(legacy, None)
            params.get("AdminCreateUserConfig", {}).pop("UnusedAccountValidityDays", None)
            lambda_config = params.setdefault("LambdaConfig", {})
            lambda_config.pop("PreTokenGeneration", None)
            lambda_config["PreTokenGenerationConfig"] = {
                "LambdaVersion": "V2_0",
                "LambdaArn": lambda_arn,
            }
            self.cognito.update_user_pool(**params)
            self.assert_only_changed(current, self.describe_pool(), {"LambdaConfig"})

    def assign_existing_users(self, tenant_id: str) -> None:
        paginator = self.cognito.get_paginator("list_users")
        for page in paginator.paginate(UserPoolId=self.pool_id):
            for user in page["Users"]:
                attributes = {a["Name"]: a["Value"] for a in user["Attributes"]}
                has_tenant = TENANT_ATTRIBUTE_FULL in attributes
                label = f"user {user['Username'][:8]}... tenant"
                if self.step(
                    label, not has_tenant, f"set to {tenant_id!r}" if not has_tenant else ""
                ):
                    self.cognito.admin_update_user_attributes(
                        UserPoolId=self.pool_id,
                        Username=user["Username"],
                        UserAttributes=[{"Name": TENANT_ATTRIBUTE_FULL, "Value": tenant_id}],
                    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--apply", action="store_true", help="make the changes (default: plan only)"
    )
    parser.add_argument(
        "--assign-existing-users", metavar="TENANT", help="tenant for users that have none"
    )
    parser.add_argument("--profile", default=os.getenv("AWS_PROFILE") or None)
    parser.add_argument("--region", default=os.getenv("AWS_REGION"))
    parser.add_argument("--user-pool-id", default=os.getenv("COGNITO_USER_POOL_ID"))
    args = parser.parse_args()

    if not (args.region and args.user_pool_id):
        sys.exit("Set AWS_REGION and COGNITO_USER_POOL_ID (source backend/.env).")

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    setup = Setup(session, args.user_pool_id, args.apply)

    print(
        "APPLYING changes" if args.apply else "PLAN only (run with --apply to make these changes)"
    )
    iam_ok = setup.preflight_iam()
    setup.custom_attribute()
    setup.client_write_attributes()
    if iam_ok:
        lambda_arn = setup.function(setup.role())
        setup.invoke_permission()
    else:
        print("[    SKIPPED] IAM role, Lambda and invoke permission (need IAM access)")
        lambda_arn = setup.lambda_arn
    setup.trigger(lambda_arn)
    if args.assign_existing_users:
        setup.assign_existing_users(args.assign_existing_users)


if __name__ == "__main__":
    main()
