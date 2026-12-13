# Next staging approval package

Prepared 13 December 2026 after audit 49156058918. Proposal and offline tests only. No further protected AWS audit, Azure token acquisition, cloud write, agreement acceptance or model call was executed. PR #189 stays draft; PR #182 stays unmerged.

## A correction that reduces unnecessary regional changes

AWS's [cross-region retention explanation](https://aws.amazon.com/blogs/security/enforce-zero-data-retention-on-amazon-bedrock-with-bedrock-projects-and-service-control-policies/#Data_retention_and_cross-Region_inference) says the retention mode is evaluated at the source. It does not require setting that mode in each destination. AWS's [European cross-region guide](https://aws.amazon.com/blogs/machine-learning/unlocking-ai-flexibility-in-europe-a-guide-to-cross-region-inference-for-eu-data-processing-and-model-access/#Transparency_and_auditability) places customer invocation logs in the source region. For this London-source path, propose a London privacy control rather than seven regional privacy writes. The earlier seven-region configuration requirement was too broad.

This changes neither the seven approved processing destinations nor the need for model-specific contractual assurance. Milan and Spain remain destinations while disabled in this account. No region enablement is proposed. The latest audit's exit 1 and unavailable direct reads remain accurate historical evidence, rather than a successful all-region verification.

**Implementation dependency, unchanged:** PR #182 at `6e0a7f2d30b91563a1101b180697ae4b7e897da2`, `BedrockResearchProvider.verify_privacy`, currently requires explicit-none retention and no invocation logging in every destination. No code in that PR was changed here. A later source-scoped correction must be separately reviewed before adopting this proposal. Its tests must still reject non-none/unknown London retention, configured/failed London logging, expired approval, changed destinations, wrong model/profile, unapproved source regions, project overrides and global/fallback routing. Destination read failures may become diagnostic only **after approval of this interpretation**; they must never be silently reported as verified. Keep the current fail-closed behaviour in the meantime.

The [source-only future grant fragment](staging-proposals/privacy-london-only.FUTURE-APPROVAL.json) permits account identification, the two London privacy reads and **one write type**, `bedrock:PutAccountDataRetention` with `mode=none` through `eu-west-2`. It includes no logging deletion, region enablement, invocation, IAM change, subscription or agreement action. It supersedes the older seven-region operator proposal for this route, subject to approval. It is not a role, a permissions boundary or proof of effective permissions; never attach it to the audit or runtime role.

Before a future privacy write, verify other account workloads and the actual authorised operator, preserve the current London setting, and obtain approval for its account/regional effects. The supplied root RegionFloor still denies this write for ordinary covered principals; its metadata exception does not authorise PutAccountDataRetention. Identify the exact operator and applicable controls first. Do not retry a denied write, expand the audit role or generate a wildcard SCP write exemption. Any required exact operator-scoped exception is a separate proposal. Reverting to inherit would require separate operator authority; the proposed none-only grant intentionally cannot perform that rollback.

The [Bedrock API](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_PutAccountDataRetention.html) defines the write as account-wide. The [retention guide](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html) documents project overrides and an at-launch absence of console configuration, whereas the older security blog describes a console and lacks current runtime-project support. Do not guarantee either UI availability or project isolation from that blog. The proposed adapter supplies no project identifier; API read-back and the actual request path remain the approval basis. No project, API key or alternative endpoint is proposed.

## Azure packages A and B — existing design, now with an offline-tested probe

Reuse [the full approved-for-review Graph sequence](staging-proposals/entra-federation-sequence.FUTURE-APPROVAL.json) and [Azure preflight/permission requirements](AZURE_FEDERATION_APPROVAL.md). No dedicated audience or actual token subject has yet been verified. Fixed prior evidence remains:

| Item | Exact value |
| --- | --- |
| Tenant | dcfddcfb-bdb4-473d-b8bc-30527ff788fc |
| Staging app | citizencentric-pcip-stg-ceflpyg7, rg-pcip-prod |
| System identity object ID | fa7964be-3adf-4978-a8cd-af595297baf1 |
| System identity client ID | b2743846-9cb1-4cca-a775-e29e229be45d |
| Resource application | Citizen Centric Bedrock staging federation audience |
| Application role | Bedrock.Staging.Federate, 6dbd08f9-17fd-4f8c-9668-026d8ef312c6; Application only |

**Package A**: after fresh identity/duplicate/administrative-access preflight, create or reconcile exactly the proposed single-tenant resource registration and corresponding resource service principal. Set v1 access-token format, the returned appId's API URI, assignment required, and only the staging system identity's custom-role assignment. Existing administrative access is required; no new directory consent, role grant, secret, credential, subscription RBAC or production identity change is included. Stop if existing authority is insufficient or unexpected assignees exist.

**Package B**: only after successful A read-back and the supported existing main-container execution preflight, run [observe_staging_bedrock_claims.py](../../scripts/observe_staging_bedrock_claims.py) once in that staging main container. Existing `azure-identity` is sufficient; do not install packages or deploy either PR merely to run it. Obtain the reviewed file through an approved existing transfer/input route. The command contains only its local path and the actual non-secret resource audience:

```text
python /approved/local/path/observe_staging_bedrock_claims.py api://<actual-verified-appId>
```

The path and appId above are deliberately unresolved. Do not execute placeholders. Pasting the reviewed file into a one-shot Python stdin session is also possible after approval, without persisting it in the container. Raw JWTs must never appear in commands, shell variables, saved files, transcripts or screenshots.

The probe disables core dumps and logging before credential construction, requires the staging site/instance and App Service identity environment, and uses system-assigned ManagedIdentityCredential without a client-id selector or credential fallback. SDK retry settings are zero. It checks issuer, exact audience, tenant, principal/client IDs, version, time validity and the sole approved role, and releases the credential on success/failure. Success outputs only `iss`, `aud`, `sub`, `tid`, `oid`, `appid`, `ver`; failures output a fixed blocked record with provider details suppressed. Offline tests use invented token-shaped fixtures and mocked credentials only. No actual token was obtained.

Local decoding does not verify a signature and is not Azure-to-AWS authentication. Feed only the seven-field result to the **existing** offline `render_bedrock_staging_trust.py`; it rejects extra/token fields and produces a proposal. Provider/runtime-role creation and actual STS signature verification/renewal require the later separate AWS package. Python cannot guarantee secure memory erasure; the probe intentionally persists and emits no token.

## Approval text for Thomas — preparation does not grant authority

If the intended next step is Azure setup, the bounded approval is:

> I approve Azure packages A and B in NEXT_STAGE_APPROVAL_2026-12-13.md: the dedicated staging-only Entra audience/application role/assignment and one memory-only staging claim observation after read-back and execution preflight. Use existing administrative permissions only. Stop if new directory consent, RBAC, network/SSH enablement, deployment or other access changes would be required. Do not create the AWS runtime provider/role, change retention, accept agreements, invoke models or enable AI under this approval.

This text is a proposed instruction, not approval recorded on Thomas's behalf. Browser permission changes may still require confirmation at the concrete submission step. If sign-in or an existing administrative capability is unavailable, preserve the prepared work and request only that missing step.

## Remaining governance and execution decisions

- Confirm the exact model offer, Anthropic use-case status and agreement terms through an existing authorised administrator; NOT_AVAILABLE remains unresolved. Do not use a model invocation to trigger acceptance.
- Retain the seven-location processing review and AWS/Anthropic DPA, model-specific retention, legal exceptions and onward-access assessment. Source-region configuration does not settle those contractual questions.
- Review the London account/privacy operator and the source-scoped implementation correction separately; neither is authorised by Azure packages A/B.
- Keep the existing USD 5 / maximum 40-attempt fictional-text evaluation pending revalidated pricing, capped token accounting, privacy, contract, runtime proof and explicit spending/invocation approval. No real participant data is included.

No additional AWS audit is proposed simply to rediscover these prerequisites.
