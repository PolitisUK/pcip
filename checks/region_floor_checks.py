"""Synthetic decision-matrix tests; never calls AWS or assumes live policy content."""

import copy
import fnmatch
import itertools
import json
import subprocess
import sys

import pytest

from scripts.prepare_region_floor import (AUDIT_ARN, EC2, PRIVACY, REGIONS, SCP_LIMIT,
                                          baseline_hash, load_policy, prepare)


def baseline():
    # Deliberately abbreviated synthetic policy, NOT the saved AWS policy.
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "OtherDeny", "Effect": "Deny", "Action": ["s3:DeleteBucket"], "Resource": "*"},
        {"Sid": "RegionFloor", "Effect": "Deny", "NotAction": ["bedrock:InvokeModel",
         "bedrock:GetFoundationModelAvailability", "bedrock:GetInferenceProfile"], "Resource": "*",
         "Condition": {"StringNotEquals": {"aws:RequestedRegion": [
             "eu-north-1", "unspecified", "us-east-1", "us-west-2"]}}},
        {"Sid": "OtherUnchangedAllow", "Effect": "Allow", "Action": "*", "Resource": "*"}]}


def denied(policy, action, principal, region):
    # Small evaluator only for this fixture/generated subset, not an IAM simulator.
    for statement in policy["Statement"]:
        if statement["Effect"] != "Deny":
            continue
        matches = lambda patterns: any(fnmatch.fnmatchcase(action.lower(), p.lower()) for p in
                                       ([patterns] if isinstance(patterns, str) else patterns))
        if "Action" in statement and not matches(statement["Action"]):
            continue
        if "NotAction" in statement and matches(statement["NotAction"]):
            continue
        applies = True
        for operator, entries in statement.get("Condition", {}).items():
            for key, values in entries.items():
                values = [values] if isinstance(values, str) else values
                actual = principal if key == "aws:PrincipalArn" else region
                member = actual in values
                if operator in {"StringNotEquals", "ArnNotEquals"}:
                    member = not member
                elif operator != "ArnEquals":
                    raise AssertionError("Unexpected test-evaluator operator")
                applies = applies and member
        if applies:
            return True
    return False


def test_only_intended_principal_action_region_denials_are_removed():
    original = baseline()
    snapshot = copy.deepcopy(original)
    candidate = prepare(original, baseline_hash(original))
    principals = [AUDIT_ARN, AUDIT_ARN.replace("989524731482", "111111111111"),
                  AUDIT_ARN + "Other", AUDIT_ARN.replace(":role/", ":role/path/"),
                  AUDIT_ARN.replace("CitizenCentric", "citizencentric"),
                  "arn:aws:iam::989524731482:role/citizen-centric-bedrock-staging", None]
    regions = REGIONS + ["us-east-1", "us-west-2", "ap-south-1", "unspecified", None]
    actions = PRIVACY + EC2 + ["bedrock:InvokeModel", "bedrock:CountTokens", "bedrock:PutAccountDataRetention",
        "bedrock:DeleteModelInvocationLoggingConfiguration", "bedrock:GetFoundationModelAvailability",
        "bedrock:GetInferenceProfile", "iam:PutRolePolicy", "ec2:DescribeInstances", "account:EnableRegion",
        "s3:DeleteBucket", "s3:PutObject"]
    for principal, region, action in itertools.product(principals, regions, actions):
        before = denied(original, action, principal, region)
        intended = principal == AUDIT_ARN and ((action in PRIVACY and region in REGIONS)
                                             or (action in EC2 and region == "eu-west-2"))
        assert denied(candidate, action, principal, region) == (before and not intended), (
            principal, region, action)
    assert original == snapshot
    assert candidate["Statement"][0] == original["Statement"][0]
    assert candidate["Statement"][-1] == original["Statement"][-1]


@pytest.mark.parametrize("mutation", [
    lambda p: p["Statement"][1]["Condition"].update({"Bool": {"aws:SecureTransport": "true"}}),
    lambda p: p["Statement"][1].update({"NotAction": ["bedrock:*"]}),
    lambda p: p["Statement"].append(copy.deepcopy(p["Statement"][1])),
    lambda p: p["Statement"][1].update({"Resource": ["*"]}),
    lambda p: p["Statement"][1]["Condition"]["StringNotEquals"].update({"aws:RequestedRegion": ["*"]}),
])
def test_unreviewed_shape_or_already_exempt_metadata_fails_closed(mutation):
    policy = baseline()
    mutation(policy)
    with pytest.raises(ValueError):
        prepare(policy, baseline_hash(policy))


def test_wrong_hash_duplicate_json_repeat_amendment_and_size_fail_closed(tmp_path):
    policy = baseline()
    with pytest.raises(ValueError, match="hash"):
        prepare(policy, "0" * 64)
    candidate = prepare(policy, baseline_hash(policy))
    with pytest.raises(ValueError, match="already present"):
        prepare(candidate, baseline_hash(candidate))
    path = tmp_path / "duplicate.json"
    path.write_text('{"Version":"2012-10-17","Version":"2012-10-17"}')
    with pytest.raises(ValueError, match="Duplicate"):
        load_policy(path)
    policy["Id"] = "x" * SCP_LIMIT
    with pytest.raises(ValueError, match="limit"):
        prepare(policy, baseline_hash(policy))


def test_cli_creates_complete_review_files_and_never_overwrites(tmp_path):
    policy = baseline()
    source = tmp_path / "source.json"
    source.write_text(json.dumps(policy))
    output = tmp_path / "proposal"
    cmd = [sys.executable, "-m", "scripts.prepare_region_floor", str(source),
           "--expected-sha256", baseline_hash(policy), "--output", str(output)]
    success = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert success.returncode == 0
    assert json.loads((output / "original.json").read_text()) == policy
    assert json.loads((output / "candidate.compact.json").read_text()) == prepare(policy, baseline_hash(policy))
    assert len((output / "candidate.compact.json").read_text()) <= SCP_LIMIT
    assert json.loads((output / "review.json").read_text())["status"] == "PROPOSAL_ONLY_NOT_APPLIED"
    assert (output / "review.diff").read_text()
    repeat = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert repeat.returncode != 0
