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
AUDIT_ROLE = "CitizenCentricGitHubBedrockAuditReadOnly"
# Finite enum: a provider-supplied string must never become an output channel.
ERROR_CODES = {
    "AccessDenied", "AccessDeniedException", "UnauthorizedOperation",
    "AuthFailure", "UnrecognizedClientException", "InvalidClientTokenId",
    "OptInRequired", "RegionDisabledException", "UnknownOperationException",
    "ValidationException", "ResourceNotFoundException", "NoSuchEntity",
    "NoSuchEntityException", "ThrottlingException", "InternalServerException",
    "ServiceUnavailableException", "ExpiredToken", "ExpiredTokenException",
    "SignatureDoesNotMatch", "InvalidSignatureException",
}


def safe_error(error):
    """Keep diagnostic enums only; never copy messages, headers or request IDs."""
    result = {"status": "unverified", "error_category": type(error).__name__}
    if isinstance(error, ClientError):
        code = error.response.get("Error", {}).get("Code")
        result["aws_error_code"] = code if code in ERROR_CODES else "OtherClientError"
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if type(status) is int and 100 <= status <= 599:
            result["http_status"] = status
    return result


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
            checks[name] = safe_error(error)
            return None

    caller = read("account", client("sts", SOURCE).get_caller_identity)
    if not caller or caller.get("Account") != ACCOUNT:
        report["status"] = "blocked_wrong_or_unverified_account"
        return report
    report["account"] = ACCOUNT
    region_info = read("region_opt_in", client("ec2", SOURCE).describe_regions,
                       AllRegions=True, RegionNames=sorted(REGIONS))
    if region_info is not None:
        values = {r.get("RegionName"): r.get("OptInStatus")
                  for r in region_info.get("Regions", [])}
        allowed = {"opt-in-not-required", "opted-in", "not-opted-in"}
        checks["region_opt_in"].update({
            "regions": {r: values.get(r) if values.get(r) in allowed else "unverified"
                        for r in sorted(REGIONS)},
            "all_region_statuses_known": all(values.get(r) in allowed for r in REGIONS),
        })
        # CRIS may route into non-opted-in Regions. This is diagnostic evidence,
        # not a requirement to enable Regions or proof of privacy compliance.
        if not checks["region_opt_in"]["all_region_statuses_known"]:
            checks["region_opt_in"]["status"] = "unverified_incomplete"
    iam = client("iam", SOURCE)

    def inspect_role(name, prefix, role_check):
        role = read(role_check, iam.get_role, RoleName=name)
        if not role:
            return
        info = role["Role"]
        checks[role_check].update({"arn": info["Arn"],
            "trust": info["AssumeRolePolicyDocument"],
            "boundary": info.get("PermissionsBoundary")})
        inline_key, attached_key = prefix + "inline_policies", prefix + "attached_policies"
        inline = read(inline_key, iam.list_role_policies, RoleName=name)
        attached = read(attached_key, iam.list_attached_role_policies, RoleName=name)
        if inline:
            checks[inline_key]["names"] = inline["PolicyNames"]
            for policy_name in inline["PolicyNames"]:
                key = prefix + "inline:" + policy_name
                p = read(key, iam.get_role_policy, RoleName=name, PolicyName=policy_name)
                if p:
                    checks[key]["document"] = p["PolicyDocument"]
            if inline.get("IsTruncated"):
                checks[inline_key]["status"] = "unverified_truncated"
        arns = [p["PolicyArn"] for p in (attached or {}).get("AttachedPolicies", [])]
        if attached and attached.get("IsTruncated"):
            checks[attached_key]["status"] = "unverified_truncated"
        boundary = info.get("PermissionsBoundary", {}).get("PermissionsBoundaryArn")
        for arn in sorted(set(arns + ([boundary] if boundary else []))):
            p = read("policy:" + arn, iam.get_policy, PolicyArn=arn)
            if p:
                v = read("version:" + arn, iam.get_policy_version, PolicyArn=arn,
                         VersionId=p["Policy"]["DefaultVersionId"])
                if v:
                    checks["version:" + arn]["document"] = v["PolicyVersion"]["Document"]
    inspect_role(ROLE, "", "runtime_role")
    inspect_role(AUDIT_ROLE, "audit_", "audit_role")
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
