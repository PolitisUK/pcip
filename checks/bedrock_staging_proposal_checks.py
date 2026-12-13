import copy
import json
from pathlib import Path

import pytest

from scripts.render_bedrock_staging_trust import CLIENT, ISSUER, PRINCIPAL, TENANT, render


def evidence():
    # Synthetic audience/subject. Never represented as live evidence.
    return {"iss": ISSUER, "aud": "api://11111111-1111-4111-8111-111111111111",
            "sub": "22222222-2222-4222-8222-222222222222", "tid": TENANT,
            "oid": PRINCIPAL, "appid": CLIENT, "ver": "1.0"}


def test_renderer_pins_provider_and_exact_observed_subject_without_deriving_it():
    claims = evidence()
    result = render(claims)
    prefix = ISSUER.removeprefix("https://")
    trust = result["trust"]["Statement"][0]
    assert trust["Condition"] == {"StringEquals": {
        prefix + ":aud": claims["aud"], prefix + ":sub": claims["sub"]}}
    assert result["provider"]["ClientIDList"] == [claims["aud"]]
    assert trust["Action"] == "sts:AssumeRoleWithWebIdentity"
    assert claims["sub"] != PRINCIPAL


@pytest.mark.parametrize("key,value", [
    ("iss", "https://login.microsoftonline.com/common/v2.0"),
    ("tid", "11111111-1111-4111-8111-111111111111"),
    ("oid", "11111111-1111-4111-8111-111111111111"),
    ("appid", "11111111-1111-4111-8111-111111111111"),
    ("ver", "2.0"), ("aud", "sts.amazonaws.com"), ("aud", "api://*"),
    ("sub", "*"), ("sub", "REPLACE_SUBJECT"), ("sub", None),
])
def test_renderer_refuses_wrong_identity_version_wildcards_and_placeholders(key, value):
    claims = evidence()
    claims[key] = value
    with pytest.raises(ValueError):
        render(claims)


def test_raw_tokens_and_extra_fields_are_rejected():
    for value in ("raw.jwt.value", {**evidence(), "access_token": "raw.jwt.value"},
                  {k: v for k, v in evidence().items() if k != "sub"}):
        with pytest.raises(ValueError):
            render(value)


def proposal(name):
    return json.loads(Path("docs/bedrock/staging-proposals", name).read_text())


def test_initial_runtime_policy_cannot_invoke_count_subscribe_or_write():
    policy = proposal("runtime-metadata-only.proposed.json")
    deny = policy["Statement"][0]
    allowed = set(deny["NotAction"])
    assert deny["Effect"] == "Deny"
    assert all(a.startswith(("sts:Get", "bedrock:Get")) for a in allowed)
    assert all(a not in allowed for a in ["bedrock:CountTokens", "bedrock:InvokeModel",
                                         "aws-marketplace:Subscribe"])


def test_future_inference_is_profile_bound_and_counting_is_source_only():
    statements = proposal("runtime-inference.FUTURE-APPROVAL.json")["Statement"]
    routed = next(s for s in statements if s.get("Sid") == "OnlyProfileRoutedSonnet")
    profile = next(s for s in statements if s.get("Sid") == "OnlyLondonEUProfile")
    assert routed["Condition"]["StringEquals"]["bedrock:InferenceProfileArn"] == profile["Resource"]
    assert len(routed["Resource"]) == 7
    assert all(a.endswith("/anthropic.claude-sonnet-4-6") for a in routed["Resource"])
    assert not any("global." in a or "us." in a for a in routed["Resource"])
    assert profile["Condition"]["StringEquals"]["aws:RequestedRegion"] == "eu-west-2"
    counting = next(s for s in statements if s.get("Sid") == "CountExactSourceModel")
    assert counting["Action"] == ["bedrock:CountTokens"]
    assert counting["Resource"] == "arn:aws:bedrock:eu-west-2::foundation-model/anthropic.claude-sonnet-4-6"


def test_privacy_operator_has_only_exact_zero_retention_and_logging_disable_writes():
    policy = copy.deepcopy(proposal("privacy-operator.FUTURE-APPROVAL.json"))
    writes = {a for s in policy["Statement"] for a in s["Action"] if not a.startswith("bedrock:Get")}
    assert writes == {"bedrock:PutAccountDataRetention", "bedrock:DeleteModelInvocationLoggingConfiguration"}
    retention = next(s for s in policy["Statement"] if "bedrock:PutAccountDataRetention" in s["Action"])
    assert retention["Condition"]["StringEquals"]["bedrock:DataRetentionMode"] == "none"


def test_revised_privacy_grant_has_one_london_none_write_and_no_logging_deletion():
    policy = proposal("privacy-london-only.FUTURE-APPROVAL.json")
    actions = {a for s in policy["Statement"] for a in s["Action"]}
    assert actions == {"sts:GetCallerIdentity", "bedrock:GetAccountDataRetention",
                       "bedrock:GetModelInvocationLoggingConfiguration",
                       "bedrock:PutAccountDataRetention"}
    for statement in policy["Statement"]:
        assert statement["Effect"] == "Allow"
        if statement["Action"] != ["sts:GetCallerIdentity"]:
            condition = statement["Condition"]["StringEquals"]
            assert condition["aws:RequestedRegion"] == "eu-west-2"
            if "bedrock:PutAccountDataRetention" in statement["Action"]:
                assert condition["bedrock:DataRetentionMode"] == "none"
