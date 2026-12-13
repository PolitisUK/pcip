"""Offline decision matrices for synthetic and user-supplied policy; no AWS calls."""

import copy
import fnmatch
import itertools
import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.prepare_region_floor import (AUDIT_ARN, EC2, NEW_SIDS, PRIVACY, REGIONS, SCP_LIMIT,
                                          baseline_hash, load_policy, prepare)

SUPPLIED = Path("docs/bedrock/staging-proposals/region-floor-original-2026-12-13.json")
REVIEW = SUPPLIED.parent / "region-floor-review-2026-12-13"
SUPPLIED_HASH = "da02992ddb64d632abce5de16d48c43e12e00b1e65dad0063fb1a9bf2603a8ad"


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
                elif operator not in {"ArnEquals", "StringEquals"}:
                    raise AssertionError("Unexpected test-evaluator operator")
                applies = applies and member
        if applies:
            return True
    return False


@pytest.mark.parametrize("source", ["synthetic", "supplied"])
def test_only_intended_principal_action_region_denials_are_removed(source):
    original = baseline() if source == "synthetic" else load_policy(SUPPLIED)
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
        "s3:DeleteBucket", "s3:PutObject", "bedrock:InvokeModelWithResponseStream",
        "bedrock-mantle:CreateInference", "aws-marketplace:Subscribe", "ec2:RunInstances",
        "bedrock:GetAccountDataRetentionOther", "ec2:DescribeRegionsOther"]
    for principal, region, action in itertools.product(principals, regions, actions):
        before = denied(original, action, principal, region)
        intended = principal == AUDIT_ARN and ((action in PRIVACY and region in REGIONS)
                                             or (action in EC2 and region == "eu-west-2"))
        assert denied(candidate, action, principal, region) == (before and not intended), (
            principal, region, action)
    assert original == snapshot
    unrelated = [s for s in original["Statement"] if s.get("Sid") != "RegionFloor"]
    assert [s for s in candidate["Statement"]
            if s.get("Sid") not in {"RegionFloor", *NEW_SIDS}] == unrelated


def test_complete_saved_candidate_reproduces_supplied_baseline_and_preserves_us_statements():
    original = load_policy(SUPPLIED)
    assert baseline_hash(original) == SUPPLIED_HASH
    assert [s["Sid"] for s in original["Statement"]] == [
        "UsEast1Partitional", "UsWest2Partitional", "RegionFloor"]
    assert [len(s["NotAction"]) for s in original["Statement"]] == [161, 35, 14]
    candidate = prepare(original, SUPPLIED_HASH)
    assert load_policy(REVIEW / "candidate.json") == candidate
    assert load_policy(REVIEW / "candidate.compact.json") == candidate
    assert load_policy(REVIEW / "original.json") == original
    assert candidate["Statement"][:2] == original["Statement"][:2]
    assert len((REVIEW / "candidate.compact.json").read_text()) <= SCP_LIMIT
    assert all(s["Effect"] == "Deny" for s in candidate["Statement"])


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
