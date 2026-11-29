"""Read-only privacy/connectivity probe; never sends prompts or invokes a model."""

import json
from app.config import settings
from app.bedrock_provider import ModelPolicy, BedrockResearchProvider, _federation


def main():
    try:
        p = ModelPolicy.read(settings)
        clients = _federation(
            settings.bedrock_role_arn,
            settings.bedrock_account_id,
            settings.bedrock_entra_tenant_id,
            settings.bedrock_entra_subject,
            settings.bedrock_entra_audience,
            settings.bedrock_managed_identity_client_id,
            p.region,
        )
        provider = BedrockResearchProvider(p, clients=clients, ledger=None)
        provider.verify_privacy()
        print(
            json.dumps(
                {
                    "status": "privacy_metadata_verified",
                    "inference_calls": 0,
                    "credential_values_logged": False,
                }
            )
        )
    except Exception as error:
        print(
            json.dumps(
                {
                    "status": "blocked",
                    "error_category": type(error).__name__,
                    "inference_calls": 0,
                }
            )
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
