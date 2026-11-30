import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError
from scripts.audit_bedrock_aws import ACCOUNT, AUDIT_ROLE, MODEL, REGIONS, ROLE, audit, safe_error


def clients(account=ACCOUNT, destinations=None, retention="none", logging=False, missing_role=False):
    calls = []
    destinations = destinations if destinations is not None else [
        f"arn:aws:bedrock:eu-central-1::foundation-model/{MODEL}"]

    def factory(service, region):
        def read(name, result):
            def call(**kwargs):
                calls.append((service, region, name))
                if name == "get_role" and missing_role:
                    raise ClientError({"Error": {"Code": "NoSuchEntity", "Message": "sensitive"}}, name)
                return result
            return call
        methods = {
            "get_caller_identity": {"Account": account},
            "describe_regions": {"Regions": [{"RegionName": r, "OptInStatus": "opt-in-not-required"} for r in REGIONS]},
            "get_role": {"Role": {"Arn": "test", "AssumeRolePolicyDocument": {}}},
            "list_role_policies": {"PolicyNames": []},
            "list_attached_role_policies": {"AttachedPolicies": []},
            "get_open_id_connect_provider": {"Url": "issuer", "ClientIDList": ["audience"]},
            "get_inference_profile": {"models": [{"modelArn": a} for a in destinations], "status": "ACTIVE"},
            "get_foundation_model_availability": {"authorizationStatus": "AUTHORIZED", "entitlementAvailability": "AVAILABLE", "regionAvailability": "AVAILABLE", "agreementAvailability": {"status": "AVAILABLE"}},
            "get_account_data_retention": {"mode": retention},
            "get_model_invocation_logging_configuration": {"loggingConfig": {"textDataDeliveryEnabled": True}} if logging else {},
        }
        return SimpleNamespace(**{k: read(k, v) for k, v in methods.items()})
    return factory, calls


@pytest.mark.parametrize("account", ["111111111111", None])
def test_wrong_account_stops_before_metadata(account):
    factory, calls = clients(account=account)
    assert audit(factory)["status"] == "blocked_wrong_or_unverified_account"
    assert len(calls) == 1


def test_reads_source_and_actual_destinations_without_runtime_client():
    factory, calls = clients()
    r = audit(factory)
    assert r["inference_calls"] == r["configuration_changes"] == 0
    assert {region for service, region, name in calls if name == "get_account_data_retention"} == {"eu-west-2", "eu-central-1"}
    assert {service for service, _, _ in calls} == {"sts", "iam", "bedrock", "ec2"}


def test_unexpected_destinations_are_reported_without_contacting_them():
    factory, calls = clients(destinations=[f"arn:aws:bedrock:us-east-1::foundation-model/{MODEL}"])
    assert audit(factory)["checks"]["profile"]["status"] == "blocked_unexpected_destinations"
    assert all(region != "us-east-1" for _, region, _ in calls)


def test_missing_role_reports_failure_without_sensitive_error_text():
    factory, _ = clients(missing_role=True)
    r = audit(factory)
    assert r["checks"]["runtime_role"]["status"] == "unverified"
    assert "sensitive" not in json.dumps(r)


@pytest.mark.parametrize("code,status", [("AccessDeniedException", 403), ("AuthFailure", 401),
                                       ("OptInRequired", 403), ("UnknownOperationException", 404)])
def test_error_diagnostics_keep_safe_codes_without_message_headers_or_request_ids(code, status):
    error = ClientError({"Error": {"Code": code, "Message": "secret-body"},
                         "ResponseMetadata": {"HTTPStatusCode": status,
                                              "RequestId": "secret-id",
                                              "HTTPHeaders": {"token": "secret-token"}}}, "test")
    value = safe_error(error)
    assert value["aws_error_code"] == code and value["http_status"] == status
    assert "secret" not in json.dumps(value)


def test_unrecognised_error_code_cannot_exfiltrate_content():
    value = safe_error(ClientError({"Error": {"Code": "secret-body", "Message": "secret"},
                                   "ResponseMetadata": {"HTTPStatusCode": "secret"}}, "test"))
    assert value["aws_error_code"] == "OtherClientError"
    assert "http_status" not in value and "secret" not in json.dumps(value)


def test_missing_region_status_fails_closed_and_audit_role_is_read():
    factory, calls = clients()
    def missing_region(service, region):
        value = factory(service, region)
        if service == "ec2":
            value.describe_regions = lambda **kw: {"Regions": []}
        return value
    report = audit(missing_region)
    assert report["checks"]["region_opt_in"]["status"] == "unverified_incomplete"
    assert report["checks"]["audit_role"]["status"] == "read"
    assert sum(name == "get_role" for _, _, name in calls) == 2


@pytest.mark.parametrize("retention,logging", [("default", False), ("none", True)])
def test_privacy_mismatch_is_explicit(retention, logging):
    factory, _ = clients(retention=retention, logging=logging)
    checks = audit(factory)["checks"]
    assert any(c.get("meets_requirement") is False for c in checks.values())


def test_proposed_role_denies_all_nonmetadata_actions():
    policy = json.loads(Path("docs/bedrock/github-audit-permissions.proposed.json").read_text())
    deny = policy["Statement"][0]
    assert deny["Effect"] == "Deny"
    assert all("Invoke" not in a and "CountTokens" not in a for a in deny["NotAction"])
    workflow = Path(".github/workflows/bedrock-aws-audit.yml").read_text()
    assert "workflow_dispatch:" in workflow and "pull_request:" not in workflow
    assert "github.ref == 'refs/heads/main'" in workflow


def test_every_audit_allow_is_metadata_only_and_no_mutating_or_content_api_is_exempted():
    policy = json.loads(Path("docs/bedrock/github-audit-permissions.proposed.json").read_text())
    exempt = set(policy["Statement"][0]["NotAction"])
    grants = {action for statement in policy["Statement"] if statement["Effect"] == "Allow"
              for action in statement["Action"]}
    assert grants == exempt
    assert all(action.startswith(("sts:Get", "iam:Get", "iam:List", "bedrock:Get"))
               or action == "ec2:DescribeRegions" for action in grants)
    for forbidden in ("bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream",
                      "bedrock:CountTokens", "bedrock:PutAccountDataRetention",
                      "bedrock:DeleteModelInvocationLoggingConfiguration",
                      "aws-marketplace:Subscribe", "iam:PutRolePolicy", "sts:AssumeRole"):
        assert forbidden not in exempt


def test_region_diagnostic_grant_cannot_describe_instances_or_use_other_endpoints():
    policy = json.loads(Path("docs/bedrock/github-audit-permissions.proposed.json").read_text())
    grant = next(s for s in policy["Statement"] if s.get("Sid") == "ReadRegionOptInOnly")
    assert grant["Action"] == ["ec2:DescribeRegions"]
    assert grant["Resource"] == "*"
    assert grant["Condition"] == {"StringEquals": {"aws:RequestedRegion": "eu-west-2"}}


def credentials_step():
    workflow = Path(".github/workflows/bedrock-aws-audit.yml").read_text()
    match = re.search(r"^      - uses: aws-actions/configure-aws-credentials@([^\s]+).*\n"
                      r"(?P<body>(?:^        .*\n|^          .*\n|^            .*\n)+)",
                      workflow, re.MULTILINE)
    assert match, "Expected a pinned AWS credentials step"
    inputs = dict(re.findall(r"^          ([a-z][a-z0-9-]+): (.+)$",
                             match["body"], re.MULTILINE))
    return match[1], inputs, match["body"]


def test_credentials_inputs_match_pinned_action_contract():
    # Input names were extracted from this immutable upstream action.yml, not
    # inferred from the workflow. Update the snapshot when reviewing a new SHA.
    contract = json.loads(Path("checks/fixtures/configure-aws-credentials-inputs.json").read_text())
    revision, inputs, _ = credentials_step()
    assert revision == contract["revision"]
    assert inputs.keys() <= set(contract["inputs"])
    assert "allowed-account-ids" not in inputs
    assert inputs["audience"] == "sts.amazonaws.com"
    assert inputs["disable-retry"] == "true"
    assert inputs["unset-current-credentials"] == "true"
    assert inputs["role-duration-seconds"] == "900"


def test_exact_existing_audit_role_is_distinct_from_runtime_role():
    _, inputs, _ = credentials_step()
    audit_arn = "arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly"
    assert inputs["role-to-assume"] == audit_arn
    assert ROLE == "citizen-centric-bedrock-staging"
    policy = json.loads(Path("docs/bedrock/github-audit-permissions.proposed.json").read_text())
    role_read = next(s for s in policy["Statement"] if "iam:GetRole" in s.get("Action", []))
    assert set(role_read["Resource"]) == {f"arn:aws:iam::{ACCOUNT}:role/{ROLE}", audit_arn}
    assert AUDIT_ROLE != ROLE
    guide = Path("docs/bedrock/GITHUB_AUDIT_SETUP.md").read_text()
    assert audit_arn in guide
    assert "citizen-centric-github-bedrock-audit" not in guide


def test_manual_environment_gate_and_metadata_session_scope_are_preserved():
    workflow = Path(".github/workflows/bedrock-aws-audit.yml").read_text()
    assert re.search(r"^on:\n  workflow_dispatch:\npermissions:", workflow, re.MULTILINE)
    assert "github.repository == 'PolitisUK/pcip' && github.ref == 'refs/heads/main'" in workflow
    assert "    environment: bedrock-audit\n" in workflow
    assert "      id-token: write\n" in workflow
    _, _, body = credentials_step()
    session = json.loads(re.search(r"^            (\{.+\})$", body, re.MULTILINE)[1])
    policy = json.loads(Path("docs/bedrock/github-audit-permissions.proposed.json").read_text())
    assert session["Statement"][0]["Effect"] == "Allow"
    assert set(session["Statement"][0]["Action"]) == set(policy["Statement"][0]["NotAction"])
    trust = json.loads(Path("docs/bedrock/github-audit-trust.proposed.json").read_text())
    statement = trust["Statement"][0]
    assert statement["Action"] == "sts:AssumeRoleWithWebIdentity"
    assert statement["Principal"]["Federated"] == f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com"
    assert statement["Condition"]["StringEquals"] == {
        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
        "token.actions.githubusercontent.com:sub": "repo:PolitisUK@307562415/pcip@1307661072:environment:bedrock-audit",
    }
