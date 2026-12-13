"""Offline proposal renderer. No token acquisition, AWS calls or cloud writes."""

import argparse
import json
import re
from pathlib import Path

TENANT = "dcfddcfb-bdb4-473d-b8bc-30527ff788fc"
ACCOUNT = "989524731482"
PRINCIPAL = "fa7964be-3adf-4978-a8cd-af595297baf1"
CLIENT = "b2743846-9cb1-4cca-a775-e29e229be45d"
ISSUER = f"https://sts.windows.net/{TENANT}/"
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def render(claims):
    """Input is an allowlisted, sanitised claim record, never a bearer JWT.

    This checks compatibility with PR #182's v1 contract. It cannot verify a
    signature or prove the evidence came from staging; STS must do that later.
    """
    if not isinstance(claims, dict) or set(claims) != {
        "iss", "aud", "sub", "tid", "oid", "appid", "ver"
    }:
        raise ValueError("Expected only the seven approved v1 claim fields")
    if (claims["iss"] != ISSUER or claims["tid"] != TENANT
            or claims["oid"] != PRINCIPAL or claims["appid"] != CLIENT
            or claims["ver"] != "1.0"
            or not isinstance(claims["aud"], str)
            or not re.fullmatch("api://" + UUID, claims["aud"])
            or not isinstance(claims["sub"], str)
            or not re.fullmatch(UUID, claims["sub"])):
        raise ValueError("Claim evidence does not match the reviewed v1 staging contract")
    prefix = ISSUER.removeprefix("https://")
    return {
        "provider": {"Url": ISSUER, "ClientIDList": [claims["aud"]]},
        "trust": {"Version": "2012-10-17", "Statement": [{
            "Effect": "Allow",
            "Principal": {"Federated": f"arn:aws:iam::{ACCOUNT}:oidc-provider/{prefix}"},
            "Action": "sts:AssumeRoleWithWebIdentity",
            "Condition": {"StringEquals": {
                prefix + ":aud": claims["aud"],
                prefix + ":sub": claims["sub"],
            }},
        }]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("claim_evidence", type=Path)
    args = parser.parse_args()
    # No cloud write capability; output remains a proposal for human review.
    result = render(json.loads(args.claim_evidence.read_text()))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
