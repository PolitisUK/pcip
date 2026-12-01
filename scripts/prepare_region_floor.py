"""Offline SCP proposal generator. No cloud clients, credentials or apply command."""

import argparse
import copy
import difflib
import fnmatch
import hashlib
import json
from pathlib import Path

AUDIT_ARN = "arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly"
PRIVACY = ["bedrock:GetAccountDataRetention", "bedrock:GetModelInvocationLoggingConfiguration"]
EC2 = ["ec2:DescribeRegions"]
REGIONS = ["eu-central-1", "eu-north-1", "eu-south-1", "eu-south-2",
           "eu-west-1", "eu-west-2", "eu-west-3"]
NEW_SIDS = ["RegionFloorAuditOtherActions", "RegionFloorAuditPrivacyRegions", "RegionFloorAuditEc2Regions"]
SCP_LIMIT = 10240


class ProposalBlocked(ValueError):
    """Fixed local validation messages; never a provider response."""


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True)


def baseline_hash(policy):
    canonical = json.dumps(policy, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProposalBlocked("Duplicate JSON key")
        result[key] = value
    return result


def load_policy(path):
    return json.loads(path.read_text(), object_pairs_hook=unique_object)


def prepare(policy, expected_hash):
    """Change only the supported RegionFloor shape; preserve other statements.

    A removed SCP deny is not an IAM grant. All other applicable policy layers
    still apply. Unexpected shapes require human review instead of guesswork.
    """
    if baseline_hash(policy) != expected_hash:
        raise ProposalBlocked("Baseline hash mismatch")
    if (not isinstance(policy, dict) or set(policy) - {"Version", "Statement", "Id"}
            or policy.get("Version") != "2012-10-17"
            or not isinstance(policy.get("Statement"), list)
            or not all(isinstance(s, dict) for s in policy["Statement"])):
        raise ProposalBlocked("Unsupported policy document")
    statements = policy["Statement"]
    if any(s.get("Sid") in NEW_SIDS for s in statements):
        raise ProposalBlocked("Amendment already present or statement ID collision")
    floors = [s for s in statements if s.get("Sid") == "RegionFloor"]
    if len(floors) != 1:
        raise ProposalBlocked("Expected exactly one RegionFloor")
    old = floors[0]
    if (set(old) != {"Sid", "Effect", "NotAction", "Resource", "Condition"}
            or old["Effect"] != "Deny" or old["Resource"] != "*"
            or not isinstance(old["NotAction"], list) or not old["NotAction"]
            or not all(isinstance(a, str) and a for a in old["NotAction"])
            or not isinstance(old["Condition"], dict)
            or set(old["Condition"]) != {"StringNotEquals"}
            or not isinstance(old["Condition"]["StringNotEquals"], dict)
            or set(old["Condition"]["StringNotEquals"]) != {"aws:RequestedRegion"}):
        raise ProposalBlocked("Unexpected RegionFloor shape or conditions; review manually")
    original_regions = old["Condition"]["StringNotEquals"]["aws:RequestedRegion"]
    original_regions = [original_regions] if isinstance(original_regions, str) else original_regions
    if (not isinstance(original_regions, list) or not original_regions
            or not all(isinstance(r, str) and r and "*" not in r and "?" not in r
                       for r in original_regions)):
        raise ProposalBlocked("Unexpected original region values")
    for action in PRIVACY + EC2:
        if any(fnmatch.fnmatchcase(action.lower(), a.lower()) for a in old["NotAction"]):
            raise ProposalBlocked("Required read already exempt; baseline needs review")

    # Other principals retain the complete original deny, including missing ARN.
    other = copy.deepcopy(old)
    other["Condition"]["ArnNotEquals"] = {"aws:PrincipalArn": AUDIT_ARN}

    # Exact audit role retains the deny for every original non-exempt action
    # other than the three proposed reads. No role-name/account wildcard.
    audit = copy.deepcopy(old)
    audit["Sid"] = NEW_SIDS[0]
    audit["NotAction"] += PRIVACY + EC2
    audit["Condition"]["ArnEquals"] = {"aws:PrincipalArn": AUDIT_ARN}

    guards = []
    for sid, actions, extra_regions in [(NEW_SIDS[1], PRIVACY, REGIONS),
                                         (NEW_SIDS[2], EC2, ["eu-west-2"])]:
        guard = copy.deepcopy(old)
        guard["Sid"] = sid
        del guard["NotAction"]
        guard["Action"] = actions.copy()
        guard["Condition"]["ArnEquals"] = {"aws:PrincipalArn": AUDIT_ARN}
        # Preserve reads previously outside this deny; relax only required new
        # regions. Do not impose new denies in the original allowed regions.
        guard["Condition"]["StringNotEquals"]["aws:RequestedRegion"] = list(
            dict.fromkeys(original_regions + extra_regions))
        guards.append(guard)

    result = copy.deepcopy(policy)
    index = statements.index(old)
    result["Statement"][index:index + 1] = [other, audit, *guards]
    if len(compact(result)) > SCP_LIMIT:
        raise ProposalBlocked("Candidate exceeds 10240-character SCP limit; do not apply")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="Complete saved policy Content JSON, not an AWS example")
    parser.add_argument("--expected-sha256", help="Canonical baseline hash approved for this preparation")
    parser.add_argument("--output", type=Path, help="New directory for review-only files")
    args = parser.parse_args()
    try:
        policy = load_policy(args.baseline)
        if args.expected_sha256 is None and args.output is None:
            print(baseline_hash(policy))
            return
        if not args.expected_sha256 or args.output is None:
            raise ProposalBlocked("Both expected hash and a new output directory are required")
        candidate = prepare(policy, args.expected_sha256)
        before = json.dumps(policy, indent=2) + "\n"
        after = json.dumps(candidate, indent=2) + "\n"
        diff = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                           fromfile="original.json", tofile="candidate.json"))
        args.output.mkdir(exist_ok=False)
        files = {"original.json": before, "candidate.json": after,
                 "candidate.compact.json": compact(candidate), "review.diff": diff,
                 "review.json": json.dumps({"status": "PROPOSAL_ONLY_NOT_APPLIED",
                    "policy_id": "p-232d8zg2", "organization_id": "o-ug9js5h5yt", "root_id": "r-ao9z",
                    "baseline_canonical_sha256": baseline_hash(policy),
                    "candidate_canonical_sha256": baseline_hash(candidate),
                    "compact_characters": len(compact(candidate)), "audit_principal": AUDIT_ARN}, indent=2)}
        for name, content in files.items():
            with (args.output / name).open("x") as output:
                output.write(content)
        print("Offline proposal prepared; no cloud operation performed")
    except (ValueError, OSError, TypeError, KeyError) as error:
        reason = str(error) if isinstance(error, ProposalBlocked) else type(error).__name__
        parser.exit(1, f"Proposal blocked: {reason}; no cloud operation performed\n")


if __name__ == "__main__":
    main()
