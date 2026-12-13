"""Future-approved, one-shot App Service claim observation; no AWS or model calls.

Run only in the approved staging main container with the verified audience URI.
Output is a locally decoded seven-field record, NOT signature verification.
"""

import base64
import json
import logging
import os
import re
import resource
import sys
import time

TENANT = "dcfddcfb-bdb4-473d-b8bc-30527ff788fc"
PRINCIPAL = "fa7964be-3adf-4978-a8cd-af595297baf1"
CLIENT = "b2743846-9cb1-4cca-a775-e29e229be45d"
SITE = "citizencentric-pcip-stg-ceflpyg7"
ISSUER = f"https://sts.windows.net/{TENANT}/"
ROLE = "Bedrock.Staging.Federate"
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
FIELDS = ("iss", "aud", "sub", "tid", "oid", "appid", "ver")


class ObservationBlocked(Exception):
    """Never include provider messages, claims or credential values."""


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ObservationBlocked()
        result[key] = value
    return result


def decode_validated_claims(token, audience, now):
    if not isinstance(token, str) or not 1 <= len(token) <= 65536:
        raise ObservationBlocked()
    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        raise ObservationBlocked()
    encoded = parts[1]
    try:
        claims = json.loads(base64.b64decode(
            encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True
        ), object_pairs_hook=unique_object)
    except Exception:
        raise ObservationBlocked() from None
    if not isinstance(claims, dict):
        raise ObservationBlocked()
    expected = {"iss": ISSUER, "aud": audience, "tid": TENANT,
                "oid": PRINCIPAL, "appid": CLIENT, "ver": "1.0"}
    if (any(claims.get(k) != v for k, v in expected.items())
            or not isinstance(claims.get("sub"), str)
            or not re.fullmatch(UUID, claims["sub"])
            or claims.get("roles") != [ROLE]
            or type(claims.get("nbf")) is not int
            or type(claims.get("exp")) is not int
            or not claims["nbf"] <= now < claims["exp"] - 60):
        raise ObservationBlocked()
    return {key: claims[key] for key in FIELDS}


def make_credential():
    # Deferred import: offline checks need no Azure SDK and never acquire tokens.
    from azure.identity import ManagedIdentityCredential

    # No client-id selector, persistent cache, default credential chain or retries.
    return ManagedIdentityCredential(
        retry_total=0, retry_connect=0, retry_read=0, retry_status=0,
        connection_timeout=5, read_timeout=15, logging_enable=False,
    )


def observe(audience, environ, factory=make_credential, clock=time.time):
    if (not isinstance(audience, str)
            or not re.fullmatch("api://" + UUID, audience)
            or environ.get("WEBSITE_SITE_NAME") != SITE
            or not environ.get("WEBSITE_INSTANCE_ID")
            or not environ.get("IDENTITY_ENDPOINT")
            or not environ.get("IDENTITY_HEADER")
            or environ.get("IDENTITY_SERVER_THUMBPRINT")):
        raise ObservationBlocked()
    credential = factory()
    try:
        token = credential.get_token(audience + "/.default")
        try:
            return decode_validated_claims(token.token, audience, clock())
        finally:
            del token
    finally:
        credential.close()


def main(argv=None, environ=None, factory=make_credential):
    logging.disable(logging.CRITICAL)
    try:
        # Fail before credential creation if dumps cannot be disabled.
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        values = sys.argv[1:] if argv is None else argv
        if len(values) != 1:
            raise ObservationBlocked()
        record = observe(values[0], os.environ if environ is None else environ,
                         factory=factory)
        print(json.dumps(record, sort_keys=True))
        return 0
    except BaseException:
        # Suppress SDK bodies, unexpected claims, raw tokens and tracebacks.
        print(json.dumps({"status": "blocked", "details_suppressed": True}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
