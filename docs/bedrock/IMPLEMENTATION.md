# Citizen Centric: governed Amazon Bedrock integration

Prepared 29 November 2026. **Implementation branch; not approved or active in production.**
Base: `4bb27cf0cbec8c56264b21c3ceb080d652e840ae`. Main and PR #181 were refreshed before implementation; #181 remained open. Its two commits' three-file safeguards were incorporated into this branch, without merging that PR or main.

## Deliverables and current boundary

| Requested output | Location / actual state |
| --- | --- |
| A AWS configuration guide | Steps below, including exact console/API routes. No account configured from this environment. |
| B Architecture/information flow | Architecture section below and source boundary tests. |
| C Working provider | `app/bedrock_provider.py`, factory integration, governance/source gates, budget services/UI, migration 0038. Tested with AWS SDK stubs; live credentials and inference unverified. |
| D Model evaluation | `MODEL_EVALUATION.md`, fixed fictional dataset and bounded runner. Offline plan executed; no paid model comparison performed. |
| E Evidence register | `EVIDENCE_REGISTER.json`; supplier documentation distinguished from account controls and unit-test evidence. |
| F Costs | `COST_MODEL.md`, exact public regional SKU/rate snapshots in `pricing_evidence.json`. |
| G Proposed legal changes | `LEGAL_AMENDMENTS_DRAFT.md`; no published policy changed. |
| H Tests/acceptance | `TEST_REPORT.md`; actual test counts and remaining live gates. |
| I Deployment/operations | Operating and release sections below. No release or activation performed. |
| J Further Codex instructions | `NEXT_SESSION_PROMPTS.txt`. |
| K Personal actions | Final checklist below. |

No AWS CLI/profile/credentials, Azure CLI or App Service managed-identity endpoint existed here. GitHub read/write connector access is separate from AWS/Azure access. Local `gh` was not authenticated. No attempt was made to obtain permanent keys. No model invocation, cloud configuration, paid resource, production participant modification, invitation or real research-data transfer occurred.

## 1. Architecture and information flow

Azure remains the sole application/database/evidence host. AWS performs inference only; no S3 research archive, Bedrock project, agent, Knowledge Base, vector index or conversation store is created.

```mermaid
flowchart TD
  R["Authorised researcher"] --> A["Azure FastAPI: study and method gates"]
  A --> D["Azure PostgreSQL: eligible source entries"]
  A --> B["Atomic organisation and study budgets"]
  A --> M["Azure managed identity / Entra token"]
  M --> S["AWS STS: restricted workload role"]
  S --> P["Bedrock: privacy metadata checks"]
  P --> I["CountTokens then Converse"]
  I --> V["Per-claim citation and quotation checks"]
  V --> R
```

Only submitted textual participant entries from the selected authorised study are eligible. The Bedrock path additionally requires completed launch governance, explicit `ai_research_support` disclosure/approval, confirmed methodology/allowed task, an enrolled non-withdrawn participant with granted participation consent and an accepted, non-revoked invitation bound to the current consent bundle. This is deliberately conservative: the controller must determine whether a material change requires fresh information/consent; the implementation never invents historical consent or silently re-binds an accepted record.

The user’s participation consent is not represented as the universal UK/EU GDPR lawful basis. Governance must separately record Article 6 and any Article 9 position. Controller-approved exceptions/retention do not automatically authorise external AI processing.

The request is minimised using PR #181's controls: request-local case aliases; known participant/contact/login identifier redaction; secrets, token-bearing URLs and telephone/email patterns removed; one shared 500-candidate budget, at most 20 sources, 5,000 characters per excerpt and 20,000 characters for serialised sources. The question is minimised too. This is pseudonymisation/minimisation, **not guaranteed anonymisation**. Confidential/special-category narrative can still be transmitted under the authorised study arrangements.

The application rechecks source eligibility and study governance immediately before token counting and each inference attempt. Withdrawal after data has already left cannot recall that in-flight request; accepted processing/retention terms remain relevant. Researcher-authored memos/themes/findings are initially excluded from Bedrock because free text can contain restricted participant material beyond reliable source pointers. The existing Azure provider keeps its original capabilities and exact Azure endpoint validation.

AWS receives the fixed system instructions, permitted task/methodology rules, minimised question, dates, opaque source IDs, case aliases and bounded excerpts. It receives no database connection, participant API credentials, evidence binaries, tools, browser access or autonomous write access. CountTokens is also an external processing step, so privacy controls run before it. A single Converse user turn is sent; no cache checkpoints, tools, project ID or stored conversation are used.

Provider responses must be complete JSON claims with individually allowlisted source IDs and controlled limitation strings. Bedrock claims must distinguish `Description:`, `Inference:` and `Interpretation:`. Double-quoted quotations must occur verbatim in the cited excerpt; invalid citations/quotes fail closed. These checks do not prove that an interpretation is supported or detect every possible fabricated paraphrase. Researchers must inspect the cited evidence. No result automatically becomes a code, theme or finding. Existing researcher-authored workflows permit independent amendment/use, rejection or disregard; a persisted AI coding-producer workflow is outside this integration.

Operational usage retains organisation/study/month, selected model/region, token counts, attempts, estimated charge/reservation, timestamps and invocation status. It stores no prompt, answer, participant identifier or evidence text. Existing audit events remain metadata-only. Invocation success is separate from output acceptance and researcher approval.

**Zero retention does not mean no external processing.** Source text leaves Azure for the approved AWS source/destination regions. Public documentation is not evidence that the actual account is configured correctly.

## 2. Account security and access: personal actions

1. Open `https://console.aws.amazon.com/` and sign in to the intended Politis-owned account. If no account exists, creation requires the owner’s contact/payment details; those must be entered by Thomas, never put in a chat or repository. Record account ownership and billing contact privately.
2. For root protection: account menu → **Security credentials** → **Multi-factor authentication (MFA)** → **Assign MFA device**. Prefer a passkey/security key; name it `Politis root primary`, follow the device ceremony, and verify it appears as assigned. Register a recovery device where appropriate. Check the root access-key section and avoid creating root API keys. Do not delete existing keys without inventory and explicit authorisation.
3. For daily administration, use **IAM Identity Center** → existing directory/users/groups → assign the named operator an appropriate permission set to the intended account. Reuse existing federation where present. In a simple standalone account, choose the supported named administrative access arrangement rather than using root routinely. Verify a fresh session can open IAM and Bedrock. Runtime inference must use the separate restricted role below, never an administrator permission set.
4. In the AWS region selector choose **Europe (London), eu-west-2** initially. Open **Amazon Bedrock → Model catalog**, select the exact candidate and read its model card, inference routing, lifecycle, terms and availability. Selecting London is not a UK-only guarantee for an EU inference profile.
5. For Sonnet 4.6, submit **Use case details / Submit use case details** from the selected Anthropic model if the account has not already done so. Use the truthful purpose: “Researcher-supervised longitudinal qualitative research for local/public-sector organisations; fictional-data staging evaluation first; no autonomous decisions.” Use `https://citizencentric.co.uk` as the product URL. Review the current model agreement/subscription before accepting. Do not run a playground prompt as an access test before spend approval. Earlier Anthropic models can require first-time use-case details and Marketplace entitlements; status must be available, not pending.
6. Record named operators and MFA/recovery evidence. Identity and billing evidence should be kept privately; the repository only needs non-secret approval references/statuses.

Root MFA console instructions and model access were checked against current official AWS guidance. UI labels can change; if a page differs, use its advertised IAM/Bedrock operation rather than guessing a nonexistent retention toggle.

## 3. Model/region/privacy selection

Provisional evaluation candidate: **Claude Sonnet 4.6**, exact model `anthropic.claude-sonnet-4-6`, via system EU geographic profile `eu.anthropic.claude-sonnet-4-6`. It supports Converse and runtime CountTokens, which this first adapter requires to enforce a pre-inference input-token limit. Its suitability and ranking are not established until the fictional comparison and account checks pass.

UK-only inference is not listed for this Sonnet model. From London, the documented EU profile can route to London, Frankfurt, Stockholm, Milan, Spain, Ireland and Paris. **Those European destinations have not been approved by Thomas.** Before activation, use `GetInferenceProfile` from the actual source region and approve the exact returned model ARNs. The adapter compares the entire returned destination set against the expiring manifest on every request; any drift blocks processing. Global/US/APAC profiles and arbitrary/application-profile ARNs are not supported.

Sonnet 5.5 is an advanced candidate with attractive public rates but the current model card does not support CountTokens on `bedrock-runtime`. Nova Pro and Nova 2 Lite also lack that capability. The present adapter safely rejects models that cannot establish the input count rather than guessing tokens from characters or silently changing models/endpoints. A separately reviewed exact-tokenisation path could extend compatibility; this is a specific remaining technical limitation, not an assertion that these models are generally unsuitable. Do not choose legacy Sonnet 4.5 for a fresh long-lived release merely because it has CountTokens; its published EOL is April 2027.

### Zero retention — API configuration, not an invented console field

AWS’s current retention guide states that there is no console UI for configuring this policy. Use a current AWS CLI/SDK with the authorised **operator** identity. This changes a regional account setting and must be deliberately applied, not assumed from defaults:

```sh
aws bedrock get-account-data-retention --region eu-west-2
# Only after owner review, set the required policy:
aws bedrock put-account-data-retention --region eu-west-2 --mode none
aws bedrock get-account-data-retention --region eu-west-2
```

Required output field: `mode` is exactly `none`, not `default`, `inherit`, `aws_review` or `provider_data_share`. Repeat for every actual inference destination. Do not loosen the policy if a model becomes unavailable. The implementation reads this metadata before every request and refuses unsupported/unknown responses. It never changes AWS retention.

No Bedrock project is passed; project overrides are deliberately unsupported. The runtime role must not create/update projects or modify retention/logging. Use reviewed IAM/SCP controls on operator configuration to prevent setting retention above `none` or adding permissive project overrides. AWS documents the `bedrock:DataRetentionMode` / `bedrock-mantle:DataRetentionMode` conditions; a condition controls the allowed setting, not geography. Organisation SCPs affect member accounts, not necessarily a management account. If no organisation enforcement exists, document the named administrator restriction/change-control residual risk; do not claim tamper-proof zero retention.

Open **Bedrock → Settings / Model invocation logging** and leave full invocation logging disabled. Verify with:

```sh
aws bedrock get-model-invocation-logging-configuration --region eu-west-2
```

The adapter requires an absent/empty `loggingConfig` in the source and every destination. A logging config with any content delivery settings causes refusal, even if someone believes a particular request would not be logged. Do not activate prompt caching, EFS/EDC or another programme with separate retention/review arrangements without a new assessment. A model incompatible with `none` is unavailable for this integration. Obtain account-specific retention/no-training/no-routine-human-review confirmation and accepted AWS/model terms before real data. Public documentation alone is not the contractual record.

## 4. Azure managed identity → Entra → STS

AWS publishes an Entra-to-STS workload federation pattern. This implementation uses Azure `ManagedIdentityCredential`, **not** `DefaultAzureCredential`, so an engineer’s personal Azure login cannot silently become production identity. Non-production validation in the actual App Service is still required.

1. In **Azure portal → App Services → the inventory-confirmed staging application → Identity**, read the intended system/user-assigned identity’s object/principal ID and client ID. Enable/change identity only through a reviewed infrastructure change. A user-assigned identity requires `BEDROCK_MANAGED_IDENTITY_CLIENT_ID`; a system identity leaves that setting absent.
2. In **Microsoft Entra admin centre → App registrations → New registration**, create or reuse a single-tenant API audience such as `Citizen Centric AWS workload federation`. Under **Expose an API**, set its Application ID URI to `api://<application-client-id>`. Use the supported v1 token issuer for this implementation: `https://sts.windows.net/<tenant-id>/`. This implementation intentionally refuses unexpected v2 issuers rather than weakening validation. Review token-version settings and any assignment/role needed for the intended managed identity with the Entra administrator.
3. Verify audience, issuer, tenant and actual workload subject using a protected staging diagnostic without exposing the bearer JWT. The source checks exact claims before sending to STS; AWS must verify its signature and trust. The subject value must be the actual managed-identity token subject, not a guessed email or researcher ID.
4. In **AWS IAM → Identity providers → Add provider**, choose **OpenID Connect**. Provider URL: the exact `https://sts.windows.net/<tenant-id>/`; Audience: exact `api://<application-client-id>`. Save and inspect the provider. Do not use a wildcard issuer or audience.
5. In **IAM → Roles → Create role → Web identity**, select that provider and audience. Name the staging role `citizen-centric-bedrock-staging`. In **Trust relationships → Edit trust policy**, restrict `Principal.Federated` to the exact provider ARN, action to `sts:AssumeRoleWithWebIdentity`, and `StringEquals` conditions to both `<issuer-without-https>:aud` and `:sub` for the exact audience and workload subject. An OIDC provider with no subject restriction is not sufficient.
6. Add a custom least-privilege runtime policy. Permit `bedrock:InvokeModel` only on the exact approved inference-profile ARN and destination foundation-model ARNs. Permit `bedrock:CountTokens` on the reviewed foundation model; stream invocation is not used or permitted. Permit `bedrock:GetInferenceProfile` / `bedrock:GetFoundationModel` only where needed and regional read-only `bedrock:GetAccountDataRetention` and `bedrock:GetModelInvocationLoggingConfiguration` (these account-level reads can require `Resource: "*"`). Use `aws:RequestedRegion` to restrict these actions to approved source/destination regions. Do not attach `AmazonBedrockFullAccess` to the workload.
7. Deny unrelated models/regions through least privilege/permissions boundary; deny mutation of retention, invocation logs, projects, model access or IAM by this role. Inspect exact action/resource support in current AWS service-authorisation guidance and use IAM Access Analyzer/policy simulation. Model availability alone does not prove IAM sufficiency. No S3, database, Marketplace-subscription, broad administrator or persistent-agent access is required at runtime.
8. The adapter requests a 900-second STS session, caches it in process memory and refreshes under a lock when five minutes remain. It supplies temporary key/secret/session-token values explicitly to each SDK session; no default AWS credential chain or permanent key is used. An AWS Bedrock bearer-token environment override is rejected. SDK endpoint environment overrides are ignored; TLS/certificate validation remains on.
9. Before any prompt, run the read-only probe in the staging application identity environment: `python -m scripts.verify_bedrock`. It performs privacy/model metadata checks, reports only status/category and never calls inference. Test wrong audience/subject/tenant and expired credentials in a disposable fixture; none may assume the role. Then test refresh in staging.

Identity tokens/temporary credentials must never be pasted into chat, command-line flags, source, GitHub settings, screenshots or logs. No permanent-key alternative is implemented. A fallback through Key Vault would require a distinct security design and explicit Thomas approval.

## 5. Configuration: defaults remain off

| Setting | Required reviewed value / default |
| --- | --- |
| `RESEARCH_AI_PROVIDER` | `bedrock` only for the reviewed integration; default `azure_openai` preserves existing provider |
| `RESEARCH_INTELLIGENCE_ENABLED` | Existing master gate; do not change live values in this implementation |
| `RESEARCH_INTELLIGENCE_AI_CODING_ENABLED` | Existing outbound-provider gate; remain false in production until separate activation approval |
| `BEDROCK_ENABLED` | New additional kill switch; default false |
| `BEDROCK_ACCOUNT_ID` / `BEDROCK_ROLE_ARN` | Exact verified account and dedicated workload role |
| `BEDROCK_ENTRA_TENANT_ID` / `BEDROCK_ENTRA_AUDIENCE` / `BEDROCK_ENTRA_SUBJECT` | Exact reviewed issuer tenant, API URI and workload subject |
| `BEDROCK_MANAGED_IDENTITY_CLIENT_ID` | Only for the intended user-assigned identity; absent for system identity |
| `BEDROCK_REGION` | Source region, default `eu-west-2`; explicitly reviewed with routing |
| `BEDROCK_MODEL_ID` | Exact approved model/system EU profile; no default model |
| `BEDROCK_POLICY_JSON` | Reviewed manifest described below; default empty, therefore denies |
| `BEDROCK_MAX_INPUT_TOKENS` | Default 12,000; supported 100–32,000 |
| `BEDROCK_MAX_OUTPUT_TOKENS` | Default 1,200; supported 100–4,096 |
| `BEDROCK_MAX_ATTEMPTS` | Default two; bounded one or two; no unapproved fallback |

`policy.example.json` is deliberately expired and unapproved. It is not a production configuration. Replace it only after owner/supplier/region/rate review. The manifest freezes model/profile, source region, every destination model ARN, input/output rates in **micro-USD per token**, pricing verification timestamp, approval reference and approval expiry. $3.30 per million input tokens equals 3.3 micro-USD per token. Pricing evidence must be within 30 days and approval no more than 31 days ahead; expiry disables new requests. Renewal is a deliberate operational review, not automatic model/rate selection.

Apply settings only through a separately reviewed Azure configuration change. Existing `scripts/configure_research_ai_provider.py` and the protected production operation are intentionally still Azure-only: **do not run that operation to configure Bedrock**. This branch does not extend its privileges or add a generic configuration/command facility. A Bedrock-specific protected production configurator requires a focused reviewed follow-up after the account/identity/policy choices are known; see the next-session prompt. This is an explicit production blocker, not an invitation to manually bypass protected release controls.

Non-secret configuration such as role ARN/audience/model is not a credential. Existing Key Vault remains the secret boundary for unrelated application secrets. The Bedrock path needs no static secret there.

## 6. Expenditure, concurrency and kill switches

New migration `0038` adds `research_ai_budgets` and metadata-only `research_ai_usage`, no participant-data copies and no implicit opt-in. An owner/admin can open **Ask AI → AI usage and monthly limits**, or `/research-ai-usage`, for the active organisation. Create an organisation allowance and a separate study allowance, each explicitly enabled. The checkbox is unchecked by default. Both are needed. Current-month policies do not silently renew next month.

Amounts are USD with at most two decimal places, up to $1,000 per allowance in this initial UI; concurrency is 1–10. Both constraints are applied atomically before content is sent, across processes through PostgreSQL updates. A request reserves the configured worst-case input/output charge for all allowed attempts against both budgets. A second-scope failure rolls back the first-scope reservation. Missing budget, disabled budget, depleted cap or concurrency exhaustion blocks the request. The UI flags 80% use/reservation; no email alert is sent.

After a known successful invocation, token usage is charged at the approved rates. Prior ambiguous attempts are charged conservatively at their full reservation. Validation/auth failures before inference release the unused reservation. Read timeouts are not retried; only throttling/unavailable/internal-service responses have bounded jittered retries. SDK automatic retries are disabled to prevent hidden amplification. Returned incomplete/oversized/malformed output is rejected and may retain a conservative charge. No unapproved provider/model/region fallback occurs.

A process crash leaves its full reservation and in-flight slot in place, rather than expiring it and risking overspending. No automatic recovery clears it. A named operator must reconcile the invocation with actual provider billing/in-flight status through a separately approved procedure; never edit balances to make an unexplained discrepancy disappear. PostgreSQL and SQLite concurrency/idempotent settlement tests cover the atomic path; production concurrency requires actual PostgreSQL CI and staging evidence.

Disable an organisation or study allowance to stop new requests; `BEDROCK_ENABLED=false` and the existing master gates are additional administrative kill switches. In-flight requests already sent cannot be recalled. These are application **estimated inference** caps using reviewed rates; they are not a promise to cap tax, egress, monitoring charges, out-of-band AWS use or an unexpected supplier price change. There is no new account-wide billing enforcement service; the approved aggregate of organisation allowances and AWS billing oversight must be reviewed.

In **AWS Billing and Cost Management → Budgets → Create budget**, choose a monthly cost budget (not a prepaid/provisioned service), use an owner-approved amount, and add actual-spend alerts at 50%, 80% and 100% plus a forecast alert. Review the recipient address privately; do not send a test email without authorisation. In **Service Quotas → Amazon Bedrock**, inspect the exact model requests/tokens-per-minute quota before requesting increases. AWS Budgets alerts are delayed notifications and do not enforce a hard spend cap. Budget creation/subscription options can themselves have cost implications; review before saving. No such resources were created here.

## 7. Audit, logging and resilience

- Keep Bedrock invocation content logging off in every relevant region. The runtime checks this before sending content. CloudTrail configuration/API activity and CloudWatch usage metrics should be metadata-only; inspect the actual event schemas and destinations before enabling any extra data-event/capture feature. Creating a trail/log destination can cost money and needs approval.
- SDK debug body logging is suppressed by this adapter; exceptions are translated to fixed messages without supplier bodies, credentials or source text. Application Insights request/response body capture and third-party tracing must still be verified in deployed configuration. Unit tests are not that live proof.
- Client connect/read timeouts are 3/15 seconds per AWS operation, SDK retry count one; at most two explicit inference attempts. A European profile requires metadata calls in multiple regions, so end-to-end latency must be measured. No request polls indefinitely.
- An unavailable provider refuses AI with a bounded message. Collection, messaging, manual coding/memos/findings, exports and mobile APIs continue to use Azure without AI. Bedrock settings are validated at feature access, so absence/misconfiguration does not prevent ordinary web startup.
- No private inter-cloud circuit is created. Regional certificate-validated HTTPS is the initial transport. An AWS VPC endpoint does not connect Azure privately on its own; a private link/VPN design is separate work if required by the customer. Never open PostgreSQL networking for inference.

## 8. Methodological scope and human review

This release connects the existing bounded evidence/negative-case assistant. It does not implement a generic whole-dataset summariser, automatic coding producer, transcription/OCR, embeddings, autonomous final report or cohort-wide assistant. Existing codebook, memo, theme, relation, trajectory and finding workflows remain available.

The confirmed methodology library supplies permitted/prohibited tasks. Reflexive thematic analysis cannot be reduced to frequency or coder-agreement scoring; grounded theory cannot outsource theoretical sampling/saturation; narrative/discourse work cannot be represented as generic theme generation. A cross-time claim must be checked against the same case’s dated entries, and between-case contrasts must not become population prevalence. Description/inference/interpretation labels are visible textual distinctions, not quality guarantees. Counts are not a confidence score. Researchers retain responsibility for accepting, independently amending or rejecting provisional interpretations, alternative explanations and reflexive decisions.

Further candidate coding/theme production must use existing `ResearchAnalysisSuggestion` review/provenance rather than bypass it. That feature needs a separate commissioned producer workflow; it is not silently activated by connecting Bedrock. Unlinked researcher-analysis inclusion requires a separate restricted-data assessment. See `MODEL_EVALUATION.md`.

## 9. Staging, release and rollback

1. Review this branch/PR and current CI. It is not approved to merge/deploy. Confirm current production image/digest/source, flags, migration revision and backup independently; the November audit did not establish those.
2. Authorise a non-production staging release and AWS identity/configuration work. Migrate a disposable PostgreSQL database through 0038 and validate schema drift, historical upgrades and downgrade/re-upgrade. Do not apply a new revision directly to production from this workspace.
3. Establish source/destination retention, disabled logs, workload trust/IAM and account-specific supplier acceptance. Run the metadata-only probe. Keep production gates off.
4. Complete the explicit-spend-approved fictional comparison, token refresh, denied identities/models/regions, disabled studies/budgets, withdrawal/source recheck, prompt injection/quotation/citation, quota/concurrency/failure/kill-switch and non-AI regression scenarios.
5. Approve legal/customer/subprocessor and study information changes. Drafts below are not published. Confirm backup/rights/deletion and metadata retention, incident responsibilities and healthcare/university safeguards where relevant.
6. Prepare a fixed protected Bedrock-specific production configurator, accurate model/rate manifest, approved release window, backup/recovery point and immutable rollback digest. Do not extend the old Azure operation into arbitrary settings execution.
7. Present the complete actual evidence and request Thomas’s explicit merge/deployment and real-data activation approval. There is no such approval in this implementation request.
8. After approval, use the existing staging-first protected digest release, migration discipline, cleanup and three final readiness checks. Start with a fictional production workspace; real research follows only after its separate study approvals. Do not change mobile signing, DNS, TestFlight or cloud topology.

For an incident, first disable Bedrock/the applicable budget, retain metadata and investigate. Roll back only to an independently verified compatible application digest under the release runbook. Keep additive schema 0038 for application rollback; do not automatically downgrade/drop usage/budget tables or erase financial evidence. Never compensate for a provider error by enabling another model or geography.

## 10. Personal action checklist

- [ ] Confirm ownership/access to the intended AWS account and secure root/daily operator access. This environment cannot determine whether that account exists elsewhere.
- [ ] Decide whether the exact EU destination list is acceptable; UK-only Sonnet is not available in the documented candidate path.
- [ ] Confirm AWS/model agreements, no training, `none` retention and no routine content review in the actual account/regions. Complete controller/subprocessor and transfer/DPIA decisions.
- [ ] Authorise/complete the narrow Entra audience, OIDC trust and staging managed-identity role; no credentials pasted into chat.
- [ ] Approve a small explicit fictional-evaluation spend ceiling, proposed **up to $2**, before any calls. This is a proposal, not spend authorisation or a resource created.
- [ ] Review actual model comparison and all live acceptance evidence before selecting a production model.
- [ ] Approve the focused protected Bedrock production configuration implementation once exact non-secret identifiers are known.
- [ ] Review legal drafts and customer/study amendments before publishing.
- [ ] Approve merge/deployment/production activation only after all gates pass; currently **not ready for that approval**.

Smallest next external step: sign into the intended AWS console with the named operator and confirm account/region access. No application, database or infrastructure migration to AWS is needed.

## Official reference register (checked 29 November 2026)

- AWS retention and exact modes: https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html
- API get/put retention: https://docs.aws.amazon.com/bedrock/latest/APIReference/API_GetAccountDataRetention.html and https://docs.aws.amazon.com/bedrock/latest/APIReference/API_PutAccountDataRetention.html
- AWS model cards: https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-sonnet-4-6.html ; model-card-anthropic-claude-sonnet-5-5.html ; model-card-amazon-nova-pro.html ; model-card-amazon-nova-2-lite.html under the same guide.
- Regional availability: https://docs.aws.amazon.com/bedrock/latest/userguide/models-region-compatibility.html
- CountTokens: https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_CountTokens.html
- Converse: https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html
- Model access: https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html
- Invocation logging: https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html
- Entra/STS federation: https://aws.amazon.com/blogs/security/how-to-access-aws-resources-from-microsoft-entra-id-tenants-using-aws-security-token-service/
- App Service identity: https://learn.microsoft.com/en-us/azure/app-service/overview-managed-identity
- IAM: https://docs.aws.amazon.com/bedrock/latest/userguide/security-iam.html
- Root MFA: https://docs.aws.amazon.com/IAM/latest/UserGuide/enable-virt-mfa-for-root.html
- AWS DPA/UK terms: https://aws.amazon.com/compliance/gdpr-center/ ; https://aws.amazon.com/service-terms/
- ICO AI governance: https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/artificial-intelligence/guidance-on-ai-and-data-protection/what-are-the-accountability-and-governance-implications-of-ai/
- ICO transfers: https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/international-transfers/a-guide-to-international-transfers/
- Pricing: exact regional public API URLs, SKU/rate/publication date and response SHA-256 are retained in `pricing_evidence.json`. Price is not account entitlement or invoice evidence.
