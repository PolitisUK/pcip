"""Metadata-only AWS audit for GitHub; never imports the application or database."""
import json
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

ACCOUNT = "989524731482"
TENANT = "dcfddcfb-bdb4-473d-b8bc-30527ff788fc"
SOURCE = "eu-west-2"
MODEL = "anthropic.claude-sonnet-4-6"
PROFILE = "eu." + MODEL
REGIONS = {"eu-west-2", "eu-west-1", "eu-west-3", "eu-central-1",
           "eu-north-1", "eu-south-1", "eu-south-2"}
ROLE = "citizen-centric-bedrock-staging"


def audit(client):
    report = {"checked_at": datetime.now(timezone.utc).isoformat(),
              "inference_calls": 0, "configuration_changes": 0, "checks": {},
              "limitations": ["Does not prove Azure workload federation or effective runtime permissions.",
                              "Does not approve routing, supplier terms, or model quality."]}
    checks = report["checks"]

    def read(name, operation, **kwargs):
        try:
            result = operation(**kwargs)
            checks[name] = {"status": "read"}
            return result
        except (ClientError, BotoCoreError) as error:
            # Never emit exception messages, headers or credential material.
            checks[name] = {"status": "unverified", "error_category": type(error).__name__}
            return None

    caller = read("account", client("sts", SOURCE).get_caller_identity)
    if not caller or caller.get("Account") != ACCOUNT:
        report["status"] = "blocked_wrong_or_unverified_account"
        return report
    report["account"] = ACCOUNT
    iam = client("iam", SOURCE)
    role = read("runtime_role", iam.get_role, RoleName=ROLE)
    if role:
        info = role["Role"]
        checks["runtime_role"].update({"arn": info["Arn"],
            "trust": info["AssumeRolePolicyDocument"],
            "boundary": info.get("PermissionsBoundary")})
        inline = read("inline_policies", iam.list_role_policies, RoleName=ROLE)
        attached = read("attached_policies", iam.list_attached_role_policies, RoleName=ROLE)
        if inline:
            checks["inline_policies"]["names"] = inline["PolicyNames"]
            for name in inline["PolicyNames"]:
                p = read("inline:" + name, iam.get_role_policy, RoleName=ROLE, PolicyName=name)
                if p:
                    checks["inline:" + name]["document"] = p["PolicyDocument"]
            if inline.get("IsTruncated"):
                checks["inline_policies"]["status"] = "unverified_truncated"
        arns = [p["PolicyArn"] for p in (attached or {}).get("AttachedPolicies", [])]
        if attached and attached.get("IsTruncated"):
            checks["attached_policies"]["status"] = "unverified_truncated"
        boundary = info.get("PermissionsBoundary", {}).get("PermissionsBoundaryArn")
        for arn in sorted(set(arns + ([boundary] if boundary else []))):
            p = read("policy:" + arn, iam.get_policy, PolicyArn=arn)
            if p:
                v = read("version:" + arn, iam.get_policy_version, PolicyArn=arn,
                         VersionId=p["Policy"]["DefaultVersionId"])
                if v:
                    checks["version:" + arn]["document"] = v["PolicyVersion"]["Document"]
    oidc = read("entra_oidc", iam.get_open_id_connect_provider,
                OpenIDConnectProviderArn=f"arn:aws:iam::{ACCOUNT}:oidc-provider/sts.windows.net/{TENANT}/")
    if oidc:
        checks["entra_oidc"].update({"url": oidc["Url"], "audiences": oidc["ClientIDList"]})
    control = client("bedrock", SOURCE)
    profile = read("profile", control.get_inference_profile, inferenceProfileIdentifier=PROFILE)
    regions = {SOURCE}
    if profile:
        arns = [item["modelArn"] for item in profile.get("models", [])]
        checks["profile"].update({"profile_arn": profile.get("inferenceProfileArn"),
                                  "profile_status": profile.get("status"), "destinations": arns})
        if not arns or any(arn not in {f"arn:aws:bedrock:{r}::foundation-model/{MODEL}" for r in REGIONS} for arn in arns):
            checks["profile"]["status"] = "blocked_unexpected_destinations"
        else:
            regions.update(arn.split(":")[3] for arn in arns)
    for region in sorted(regions):
        b = client("bedrock", region)
        availability = read(region + ":availability", b.get_foundation_model_availability, modelId=MODEL)
        if availability:
            checks[region + ":availability"]["values"] = {
                k: availability.get(k) for k in ("authorizationStatus", "entitlementAvailability", "regionAvailability")}
            checks[region + ":availability"]["agreement_status"] = availability.get("agreementAvailability", {}).get("status")
        retention = read(region + ":retention", b.get_account_data_retention)
        if retention is not None:
            checks[region + ":retention"].update({"mode": retention.get("mode"), "meets_requirement": retention.get("mode") == "none"})
        logging = read(region + ":logging", b.get_model_invocation_logging_configuration)
        if logging is not None:
            checks[region + ":logging"].update({"configured": bool(logging.get("loggingConfig")), "meets_requirement": not bool(logging.get("loggingConfig"))})
    report["status"] = "metadata_collected_review_required"
    return report


def main():
    config = Config(connect_timeout=5, read_timeout=15,
                    retries={"total_max_attempts": 1}, ignore_configured_endpoint_urls=True)
    session = boto3.Session()
    report = audit(lambda service, region: session.client(service, region_name=region, config=config))
    Path("bedrock-aws-audit.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"status": report["status"], "inference_calls": 0,
                      "unverified_checks": sum(c["status"] != "read" for c in report["checks"].values())}))
    return 1 if report["status"].startswith("blocked") or any(
        c["status"] != "read" or c.get("meets_requirement") is False
        or ("values" in c and c["values"] != {
            "authorizationStatus": "AUTHORIZED", "entitlementAvailability": "AVAILABLE",
            "regionAvailability": "AVAILABLE"})
        or ("agreement_status" in c and c["agreement_status"] != "AVAILABLE")
        or ("profile_status" in c and c["profile_status"] != "ACTIVE")
        for c in report["checks"].values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
