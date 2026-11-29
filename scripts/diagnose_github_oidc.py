"""One-request GitHub-only OIDC claim diagnostic; never stores or emits a token."""
import base64
import json
import os
from pathlib import Path
import re
import resource
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPOSITORY = "PolitisUK/pcip"
ENVIRONMENT = "bedrock-audit"
AUDIENCE = "sts.amazonaws.com"
TRUST_PATH = Path("docs/bedrock/github-audit-trust.proposed.json")
CLAIMS = ("iss", "aud", "sub", "repository", "repository_id", "repository_owner",
          "repository_owner_id", "environment", "ref", "event_name", "workflow_ref",
          "job_workflow_ref", "run_id", "run_attempt")


class DiagnosticFailure(Exception):
    """Only a fixed category may be exposed to logs."""


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise DiagnosticFailure("redirect_refused")


def request_url(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (parsed.scheme != "https" or parsed.username or parsed.password
            or parsed.port not in (None, 443) or parsed.fragment
            or not host.endswith(".actions.githubusercontent.com")):
        raise DiagnosticFailure("unapproved_token_endpoint")
    query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k != "audience"]
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                       urlencode(query + [("audience", AUDIENCE)]), ""))


def obtain_claims(environ, opener=None):
    # Fail before the sole network request if called outside the approved context.
    if (environ.get("GITHUB_REPOSITORY") != REPOSITORY
            or environ.get("GITHUB_REF") != "refs/heads/main"
            or environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or environ.get("GITHUB_RUN_ATTEMPT") != "1"):
        raise DiagnosticFailure("unapproved_workflow_context")
    url = request_url(environ["ACTIONS_ID_TOKEN_REQUEST_URL"])
    opener = opener or build_opener(NoRedirects())
    request = Request(url, headers={"Authorization": "bearer " + environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
    # No retries, redirects, request/body logging, SDK or cloud authentication.
    with opener.open(request, timeout=20) as response:
        envelope = json.loads(response.read(131073))
    token = envelope.pop("value")
    envelope.clear()
    try:
        parts = token.split(".")
        if len(parts) != 3 or not all(parts) or len(token) > 131072:
            raise DiagnosticFailure("invalid_token_shape")
        payload = parts[1]
        claims = json.loads(base64.b64decode(payload + "=" * (-len(payload) % 4),
                                           altchars=b"-_", validate=True))
        if not isinstance(claims, dict):
            raise DiagnosticFailure("invalid_claims")
        return claims
    finally:
        # Python cannot guarantee secure memory erasure; nothing is persisted.
        del token
        del parts


def safe_claim(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 32 for c in value):
        raise DiagnosticFailure("unsafe_claim_value")
    if re.search(r"[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}", value):
        raise DiagnosticFailure("token_like_claim_value")
    return value


def compare_claims(claims, trust):
    statement, = trust["Statement"]
    provider = statement["Principal"]["Federated"].split(":oidc-provider/", 1)[1]
    conditions = statement["Condition"]["StringEquals"]
    expected = {"iss": "https://" + provider, "aud": conditions[provider + ":aud"],
                "sub": conditions[provider + ":sub"], "repository": REPOSITORY,
                "environment": ENVIRONMENT, "ref": "refs/heads/main",
                "event_name": "workflow_dispatch", "run_attempt": "1"}
    observed = {key: safe_claim(claims.get(key)) for key in CLAIMS}
    comparisons = {key: {"expected": value, "actual": observed[key],
                         "exact_match": observed[key] == value,
                         "case_only_difference": isinstance(observed[key], str)
                         and observed[key] != value and observed[key].casefold() == value.casefold()}
                   for key, value in expected.items()}
    owner, repo = REPOSITORY.split("/")
    immutable = (f"repo:{owner}@{observed['repository_owner_id']}/"
                 f"{repo}@{observed['repository_id']}:environment:{ENVIRONMENT}")
    subject = observed["sub"]
    subject_format = ("matches_recorded_trust" if subject == expected["sub"] else
                      "immutable_repository_ids" if subject == immutable
                      and observed["repository_owner_id"] and observed["repository_id"] else
                      "capitalisation_difference" if comparisons["sub"]["case_only_difference"] else
                      "custom_or_other_format")
    return {"status": "claims_match" if all(c["exact_match"] for c in comparisons.values()) else "claims_mismatch",
            "observed_claims": observed, "comparisons": comparisons,
            "subject_format": subject_format,
            "trust_source": str(TRUST_PATH), "live_aws_trust_read": False,
            "aws_requests": 0, "token_requests": 1, "raw_token_retained": False,
            "limitations": ["Locally decoded claims; no JWT signature verification or AWS authentication attempted.",
                            "Compared with the checked-in trust policy manually confirmed by the owner, not a fresh AWS read.",
                            "Custom subjects containing workflow references may differ for the separate audit workflow."]}


def main(environ=None, opener=None):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        claims = obtain_claims(os.environ if environ is None else environ, opener)
        report = compare_claims(claims, json.loads(TRUST_PATH.read_text()))
        claims.clear()
        # Only this explicitly allowlisted report reaches stdout, never the JWT,
        # response envelope, bearer token, exception text or complete payload.
        print(json.dumps(report, sort_keys=True))
        return 0
    except Exception:
        print(json.dumps({"status": "diagnostic_failed", "details_suppressed": True}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
