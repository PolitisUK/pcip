import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError
from scripts.audit_bedrock_aws import ACCOUNT, MODEL, audit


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


def test_wrong_account_stops_before_metadata():
    factory, calls = clients(account="111111111111")
    assert audit(factory)["status"] == "blocked_wrong_or_unverified_account"
    assert len(calls) == 1


def test_reads_source_and_actual_destinations_without_runtime_client():
    factory, calls = clients()
    r = audit(factory)
    assert r["inference_calls"] == r["configuration_changes"] == 0
    assert {region for service, region, name in calls if name == "get_account_data_retention"} == {"eu-west-2", "eu-central-1"}
    assert {service for service, _, _ in calls} == {"sts", "iam", "bedrock"}


def test_unexpected_destinations_are_reported_without_contacting_them():
    factory, calls = clients(destinations=[f"arn:aws:bedrock:us-east-1::foundation-model/{MODEL}"])
    assert audit(factory)["checks"]["profile"]["status"] == "blocked_unexpected_destinations"
    assert all(region != "us-east-1" for _, region, _ in calls)


def test_missing_role_reports_failure_without_sensitive_error_text():
    factory, _ = clients(missing_role=True)
    r = audit(factory)
    assert r["checks"]["runtime_role"]["status"] == "unverified"
    assert "sensitive" not in json.dumps(r)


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
