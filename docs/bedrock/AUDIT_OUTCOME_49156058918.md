# Citizen Centric Bedrock — post-amendment protected audit

13 December 2026, 21:54 Cyprus time (19:54 UTC). The single authorised protected audit was dispatched and approved once. Metadata collection completed; the workflow failed closed on unresolved readiness gates. No retry or subsequent cloud configuration was performed. PR #189 remains draft and PR #182 remains unmerged.

## Execution and preserved evidence

| Item | Result |
| --- | --- |
| Run | [49156058918, attempt 1](https://github.com/PolitisUK/pcip/actions/runs/49156058918) |
| Executed main commit | `ae6095660fe5180eaf32d903884b6db2e275b7b1` |
| Job | `151213759407`; authentication succeeded, metadata step exit 1, artifact upload succeeded |
| Metadata timestamp | `2026-12-13T19:54:11.926363+00:00` |
| Artifact | [16693503531](https://github.com/PolitisUK/pcip/actions/runs/49156058918/artifacts/16693503531), `bedrock-aws-audit`, 1,735 bytes; expires 20 December 2026 |
| Downloaded ZIP SHA-256 | `6335414f290e500a35e506cb204798b2028b538042f9fda936e94f27a9d4c062`, matched GitHub's artifact digest |
| Evidence JSON SHA-256 | `cb310cc471e3f46c852d62d8b6f314ba17e5c303f0cf0a076807e09843881240` |
| Evidence | [Preserved metadata](staging-proposals/audit-49156058918.evidence.json) and [policy comparison](staging-proposals/audit-49156058918.policy-comparison.json) |
| Collector | 30 checks: 22 read, 8 unverified; 5 explicit-retention failures and 5 unavailable-agreement results among the readable checks |
| Operations | Zero inference calls; zero configuration changes |

The environment was inspected before dispatch: reviewer PolitisUK required, main only, zero tags, administrator bypass disabled, self-review allowed as previously authorised, and no environment secrets or variables. The required approval was completed normally. The workflow retains its exact audit ARN, 900-second temporary session, metadata-only session allowlist and disabled authentication retries. SDK attempts are limited to one. The audit workflow does not deploy an application.

## Authentication and permissions

AWS account **989524731482** was verified through STS. The exact role is `arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly`. Its saved trust exactly matches the reviewed immutable-subject template. Its inline policy matches the reviewed metadata-only proposal, ignoring statement/list ordering and optional Sid labels. The role reported no permissions boundary. The explicit denial of operations outside the metadata allowlist remains present, including invocation and infrastructure writes. No permission expansion is proposed.

The exact staging role `citizen-centric-bedrock-staging` and Entra provider `sts.windows.net/dcfddcfb-bdb4-473d-b8bc-30527ff788fc/` each returned NoSuchEntity/404. This establishes absence at those identifiers; the audit does not inventory alternative identities or prove actual Azure authentication.

The owner supplied the saved policy text and authorised continuation. Its parsed content exactly matched the tested replacement, canonical hash `cf87c0b7d4ab5ffaffc90d28e29a01d1e13d04fe4e9e53b6ec956719e5501933`; both US statements were unchanged. The limited audit role does not read Organizations SCPs or attachments, so this is owner-provided read-back evidence, not an independent Organizations API attestation.

## Regional findings

The ACTIVE London-source profile remains `arn:aws:bedrock:eu-west-2:989524731482:inference-profile/eu.anthropic.claude-sonnet-4-6`. It returned exactly the seven destinations below, each with foundation model `anthropic.claude-sonnet-4-6`. No model was invoked.

| Destination | Region | Account opt-in | Availability / agreement | Account retention | Invocation logging |
| --- | --- | --- | --- | --- | --- |
| London, UK (source) | eu-west-2 | Not required | AUTHORIZED; entitlement and region AVAILABLE; agreement NOT_AVAILABLE | inherit | Unconfigured |
| Ireland | eu-west-1 | Not required | Same readable results | inherit | Unconfigured |
| Paris, France | eu-west-3 | Not required | Same readable results | inherit | Unconfigured |
| Frankfurt, Germany | eu-central-1 | Not required | Same readable results | inherit | Unconfigured |
| Stockholm, Sweden | eu-north-1 | Not required | Same readable results | inherit | Unconfigured |
| Milan, Italy | eu-south-1 | not-opted-in | UnrecognizedClientException/403 | Same error; unverified | Same error; unverified |
| Spain | eu-south-2 | not-opted-in | UnrecognizedClientException/403 | Same error; unverified | Same error; unverified |

Compared with audit 46415870012, London's DescribeRegions now succeeds and establishes all seven opt-in states. The retention and logging reads that previously returned AccessDenied in London, Ireland, Paris and Frankfurt now succeed. This demonstrates that the amended access path works for these reads; no further audit-role grant is justified.

Milan and Spain remain disabled and their three direct regional reads each fail with a credential-recognition error. The disabled status is consistent with the previously identified regional identity-availability explanation; this audit does not independently establish the full service-side cause. Neither destination disappeared from the inference profile. Direct API failure is not evidence that cross-region inference cannot route there.

`inherit` fails this implementation's explicit-`none` requirement. It does not by itself prove that content is retained or identify the model-specific effective retention policy. Unconfigured invocation logging establishes only the current regional Bedrock invocation-logging configuration, not the absence of historic logs, application telemetry or operational metadata. NOT_AVAILABLE agreements remain a separate model-access blocker despite the successful availability fields.

## Later preparation note

The [13 December next-stage review](NEXT_STAGE_APPROVAL_2026-12-13.md) subsequently identified AWS source-region retention/logging semantics. It proposes a smaller London-only configuration scope and review of PR #182's stricter gate. The execution/results above are unchanged historical evidence; the recommendations below predate that correction and must be read with the later package. No safeguard, setting or audit result was changed.

## Prioritised next actions — approval boundaries retained

1. Reuse this evidence; do not rerun the audit or expand IAM permissions. The authorisation for one execution is consumed.
2. Resolve privacy assurance for Milan and Spain before inference. Use the existing conditional [AWS Support draft](AWS_ACCOUNT_DIAGNOSIS.md#aws-support-conditionally-necessary-draft-only) to request confirmation of the model/profile-specific effective retention and logging controls in disabled destinations and whether regional activation is necessary for inspection/configuration. Sending a case or enabling either region requires separate authority. Do not remove destinations from the manifest while they remain in the returned profile.
3. Inventory other Bedrock consumers before any account/regional retention change. Prepare explicit-none changes for review where supported, keeping the audit role read-only. No logging deletion is indicated in the five readable regions. Any regional privacy write needs separate approval and an appropriate operator.
4. Inspect the exact Anthropic use-case/offer/agreement prerequisites in the Console without accepting terms or making a first model call. Retain the actual offered terms for commercial, model-specific retention, supplier and transfer review. No unconditional zero-retention or geography guarantee is established here.
5. Continue from [Azure federation packages A and B](AZURE_FEDERATION_APPROVAL.md#smallest-approval-packages-and-intervention-ownership): approve the already-prepared dedicated audience/app-role/staging assignment and one supported memory-only claim observation. Recheck prior Azure identity evidence first. Actual audience appId and token subject remain unknown. Do not fabricate subject values or use the GitHub identity for runtime access.
6. Render the exact runtime trust from actual validated claims using the existing offline renderer. Present provider/metadata-role/boundary creation separately for approval, then prove actual Azure-to-AWS temporary authentication and renewal through a separately authorised metadata-only probe. No deployment of PR #182 is needed merely to discover claims.
7. Keep the existing proposed USD 5 / maximum 40-attempt fictional-text evaluation pending. Its pricing, token bounds, ancillary costs, model agreements, privacy, geography, staging release and invocation authority must be approved before spending or model calls. Real research data and production AI remain outside this phase.

No application deployment, infrastructure mutation, region activation, agreement acceptance, model/token-count call, research-data transmission, paid resource creation or legal publication occurred. Production AI was not enabled by this work; production flags/settings were not freshly inspected. Both integration/preparation PRs remain unmerged. The eight unavailable metadata checks and ten failed model/privacy conditions prevent advancing to staging inference.
