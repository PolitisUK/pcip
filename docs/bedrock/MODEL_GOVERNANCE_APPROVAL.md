# Sonnet 4.6 access, privacy and fictional-text evaluation proposal

Prepared 30 November 2026; updated 13 December after [audit 49156058918](AUDIT_OUTCOME_49156058918.md). This remains a review package, not contractual, cloud-change or spending authority. The [next-stage package](NEXT_STAGE_APPROVAL_2026-12-13.md) corrects the former seven-region privacy-write requirement using source-region cross-region controls. No integration safeguard was relaxed or cloud setting changed. Earlier commercial/legal sources below retain their original review dates and require confirmation against the actual offer before acceptance.

## What is established and what remains open

| Item | Evidence / remaining decision |
| --- | --- |
| Model and route | Exact model `anthropic.claude-sonnet-4-6`, London-source profile `eu.anthropic.claude-sonnet-4-6`, AWS account `989524731482`; all seven destinations remain in the audit evidence |
| Agreement state | Five readable regions report `agreementAvailability=NOT_AVAILABLE`; Milan and Spain were unreadable. This does not identify the missing prerequisite |
| Privacy evidence | All five enabled regions report `inherit` and invocation logging unconfigured; Milan/Spain direct reads remain unverified and both regions are not opted in |
| Price evidence | Public London catalogue captured today, publication 23 November 2026: USD 3.30/M input and USD 16.50/M output, standard Regional CRIS; [retained exact SKUs and digest](staging-proposals/london-pricing.evidence.json). Not an account-specific quote |
| Current authority | Preparation only. No agreement submission, subscription, cloud privacy write, chargeable evaluation or new audit is authorised |

## Model prerequisites and a single manual review

AWS's [model-access procedure](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html) still requires Anthropic FTU for Sonnet 4.6 on `bedrock-runtime`; the newer-model exemption does not cover it. The normal account/organisation form has an opt-in-region exception. Valid Marketplace payment/eligibility and the applicable agreement are separate checks. A first invocation can initiate subscription and constitute EULA acceptance: do not use a playground prompt as a diagnostic. Neither the audit nor runtime role should receive Marketplace subscription or agreement-write permissions.

The [model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-sonnet-4-6.html) identifies Marketplace product `prod-ffvjxvh4ltq64`, runtime Converse/Invoke support, CountTokens support, and no Mantle support. Standard tier and reasoning-off are the proposed baseline. Do not switch endpoints, use a global profile or enable caching/priority/reserved capacity to bypass a prerequisite.

Use an existing billing/model administrator for one read-only review:

1. Set the console region to **Europe (London)**. Open **Amazon Bedrock → Model catalog → Claude Sonnet 4.6**; inspect the product identity, details, terms and access/use-case status. Do not invoke or send a playground prompt.
2. Open the **Anthropic provider page** (`https://console.aws.amazon.com/bedrock/home#/providers/anthropic`) to inspect FTU status/form. Do not submit. If the organisation claims inherited FTU, record the responsible management-account confirmation; verify the opt-in-region exception for Milan/Spain with AWS before assuming inheritance there.
3. Open **AWS Marketplace → Manage subscriptions** and inspect whether this exact product has an active agreement; retain the offer/version, seller, contracting entity and pricing evidence. **Billing and Cost Management → Payment preferences** can confirm a valid method without copying card details. Do not subscribe, accept or change payment details. See [Marketplace subscription/agreement inspection](https://docs.aws.amazon.com/marketplace/latest/buyerguide/buyer-managing-subscriptions.html).
4. If later approved, an authorised administrator completes the explicit [FTU](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_PutUseCaseForModelAccess.html)/agreement procedure; the read-only offer-discovery API is [ListFoundationModelAgreementOffers](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_ListFoundationModelAgreementOffers.html), but it is deliberately absent from the audit role. Do not enlarge that role merely to save a console inspection. A subsequent verification requires separately approved read-only execution.

Proposed FTU description, subject to Thomas's review: “Politis Ltd proposes a bounded staging evaluation of qualitative-text assistance for Citizen Centric, https://citizencentric.co.uk. The first evaluation uses wholly invented, non-identifiable text only, with human assessment of source-grounded summaries and longitudinal interpretation. It will not process participant research data, make automated decisions about individuals or provide medical/legal decisions. Initial scope: 20 fictional cases, no more than 40 inference attempts including retries.” This is proposed wording, not a submitted assertion about production use. Complete any other commercial questions from verified business information rather than guesses.

## Retention and invocation logging: exact controls and shared-account impact

The current retention guide notes no console UI at launch, while an older AWS security blog describes one. UI availability is unverified; use the supported Bedrock control-plane API/SDK rather than promise a particular screen. `none` is explicit zero retention; `inherit` delegates to a wider scope/default and does not satisfy this implementation's explicit-none gate. Settings are per-region; project overrides can take precedence. The current integration does not send a project identifier. See [retention controls](https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html).

For this fixed London-source cross-region route, propose [PutAccountDataRetention](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_PutAccountDataRetention.html) with `{"mode":"none"}` in London and read-back there. The [revised source-only grant](staging-proposals/privacy-london-only.FUTURE-APPROVAL.json) supersedes the older [seven-region proposal](staging-proposals/privacy-operator.FUTURE-APPROVAL.json), which is retained for history only. No logging deletion is justified by the current source-region evidence. Actual operator identity, shared-workload impact and any applicable SCP write restriction need review before a write; the audit/runtime roles remain read-only. See the next-stage package for sources and the unchanged PR #182 gate dependency.

Invocation logging is separately account/regional and can deliver request/response content to CloudWatch/S3. Inspect **Amazon Bedrock → Settings → Model invocation logging** in each region. The proposed target is disabled/no configuration, verified through `GetModelInvocationLoggingConfiguration`; the future approved operator can remove a configuration through `DeleteModelInvocationLoggingConfiguration`. Do not delete historical log objects automatically. See [logging scope and console instructions](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html).

| Proposed change | Account-wide implication and approval condition |
| --- | --- |
| Set regional account retention to `none` | Affects other Bedrock requests using that regional account default, including unrelated/production workloads if any. Models requiring retention could stop working. Project overrides must be separately inventoried; the account default is not a universal guarantee |
| Remove regional invocation logging | Stops that shared logging path for other supported Bedrock invocations in the account/region. Could remove another workload's expected content audit trail; does not erase previously stored logs |
| Retain metadata security audit | Do not disable CloudTrail or other metadata security auditing to achieve content privacy. Review Azure traces, application exceptions, HTTP-body instrumentation and stored results separately |

**Do not describe these as staging-only settings.** Before approval, inventory other Bedrock users/projects and logging owners in the account; record an explicit “none found” only if verified. Capture existing configurations and account owners' approval. If shared workloads conflict, bring an isolation design back for review; a new project alone would not isolate account invocation logging, and changing the adapter to use projects is not approved here. No account-wide privacy write is authorised by the staging-only preparation request.

The seven-location processing review remains `eu-west-2`, `eu-west-1`, `eu-west-3`, `eu-central-1`, `eu-north-1`, `eu-south-1`, `eu-south-2`. London controls the proposed cross-region retention/logging scope; direct destination read failures remain explicitly unverified diagnostic findings. Do not enable Milan/Spain or change their regional settings just to satisfy the old gate. The source-scoped integration interpretation needs separate review, and all seven processing locations still need governance approval.

## Proposed capped first evaluation — not spend approval

Recommend **USD 5.00 maximum application-authorised inference spend**, before tax/FX, with a much lower planned worst-case model usage of **USD 2.376**. The scope below must be frozen in a dated, expiring manifest after separate approval. It is an inference cap for this isolated evaluation, not an AWS account billing hard limit or a promise about unrelated account charges.

| Control | Proposed value |
| --- | --- |
| Fixtures | 20 wholly invented, non-identifiable text cases, prepared locally without paid generation or real research extracts |
| Per-call input | At most 12,000 total model input tokens, including system/prompt framing and all history |
| Per-call generation | `maxTokens=1200`; reasoning remains off; no images, files, audio, tools, agents or external retrieval |
| Call count | One initial inference per case; at most one failure retry per case; **40 total chargeable attempts maximum**; SDK/application retries counted together, no hidden retry layer |
| Concurrency | One in-flight inference; reserve a whole attempt's worst-case cost before dispatch |
| Route/tier | Exact London-source EU profile, standard on-demand tier; no global/fallback model, caching, streaming, batch job or provisioned throughput |
| Per-attempt reservation | `12,000 × 3.30/1,000,000 + 1,200 × 16.50/1,000,000 = USD 0.0594` |
| Full planned envelope | `40 × USD 0.0594 = USD 2.376`; no increase to 40 attempts or those bounds without renewed approval |
| Manifest expiry | One approved evaluation window, at most 24 hours; stop at expiry, 40 attempts, the USD 5 ledger cap or any security/privacy uncertainty |

Before spending, use a reviewed local bound or, if separately authorised, a source-model CountTokens request to enforce the **total** 12,000-token limit; token counting sends the fixture to AWS and is outside the present approval. If the bound cannot be proved, reject the case rather than rely on a character/token guess. An ambiguous timeout consumes its full reservation until accounted for; do not blindly retry. Only a defined transient error can receive the one retry, never an authentication, privacy, agreement or policy failure. Revalidate the exact public/account offer rates before freezing the manifest; fail closed if rates/tier/model differ.

The USD 5 proposal leaves headroom above the mathematical model envelope, but tax, FX and any incremental Azure/network charges need explicit treatment in the later spending decision. No AWS Budgets alert is a hard spend stop; no paid monitoring, resource or subscription should be created for this small evaluation. Existing services only, subject to confirmation of ancillary costs.

Proposed test coverage: four cases each for source-grounded summaries, participant/time separation, contradictory or negative evidence, uncertainty/insufficient information, and malicious instructions embedded in fictional source text. Record an expected answer/rubric before invocation. Human review checks fabricated quotations, cross-participant attribution, temporal conflation and instruction-following vulnerabilities. Any critical failure blocks activation; no quality result is claimed yet.

## Contractual and GDPR decision record

This is **Amazon Bedrock**, not direct Anthropic API or “Claude Platform on AWS”. AWS's [data-protection documentation](https://docs.aws.amazon.com/bedrock/latest/userguide/data-protection.html) describes AWS-operated deployment accounts without provider access to ordinary prompts/logs. [AWS Service Terms §50.12](https://aws.amazon.com/service-terms/) nonetheless cover third-party licensing, model-specific abuse handling and non-content provider usage metadata. Geographic inference is not a promise that every identity, billing, support or legal-processing operation occurs in the seven destinations.

The [AWS-published Anthropic-on-Bedrock terms](https://aws.amazon.com/legal/bedrock/third-party-models/#Anthropic), version 18 August 2025 when checked, incorporate the Anthropic DPA, usage and service-specific terms; they include no-training language and require output evaluation. For a UK Politis customer their stated Anthropic entity is Anthropic Ireland, Limited, subject to verification against the actual offer/account arrangement. Before acceptance, retain the exact offered terms, seller, AWS invoicing/contracting party, price conditions and approval authority. Public text does not prove that the account already accepted it.

Anthropic's [service-specific terms](https://www.anthropic.com/legal/service-specific-terms), effective 31 August 2026, contain Covered Model retention exceptions and optional development/trusted-access programmes. The public terms do not establish that Sonnet 4.6 is designated a Covered Model for this account. Do not assume an unconditional provider ZDR promise or enrol in data-sharing/development programmes. AWS's [abuse page](https://docs.aws.amazon.com/bedrock/latest/userguide/abuse-detection.html) currently identifies newer Fable models rather than Sonnet 4.6 for all-traffic retention, with separate image-CSAM and legal qualifications. The proposed test is text only. Ask AWS to confirm this exact Sonnet/runtime/profile/account retention path where the published documents leave ambiguity.

The [AWS DPA](https://d1.awsstatic.com/legal/aws-gdpr/AWS_GDPR_DPA.pdf) accommodates Politis as controller or processor, with AWS as processor; the [UK Addendum](https://d1.awsstatic.com/legal/aws-gdpr/UK_GDPR_Addendum_to_AWS_data_processing_addendum.pdf) addresses UK transfer clauses. The incorporated [Anthropic DPA](https://www.anthropic.com/legal/data-processing-addendum) also requires scope/party review. Record which entity processes which data category, the controller→Politis→AWS chain, relevant subprocessors and any Anthropic-specific processing; do not treat “AWS hosts the model” as removing contractual review.

For the first evaluation, independently invented text that cannot relate to an identifiable living person avoids participant-data processing; text derived from real participant accounts is not automatically anonymous merely because it is called synthetic. Keep administrative account/usage metadata in the supplier review. See [ICO AI security/data minimisation](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/artificial-intelligence/guidance-on-ai-and-data-protection/how-should-we-assess-security-and-data-minimisation-in-ai/).

Before real research, the controller must separately approve purpose/lawful basis, any special-category condition, supplier instructions, access boundaries, retention/deletion, transparency/consent consequences and proportionate DPIA. [ICO adequacy guidance](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/international-transfers/adequacy-regulations/is-the-restricted-transfer-covered-by-adequacy-regulations/) recognises the EEA route, but onward access outside adequate locations still needs mapping and any applicable safeguards. Seven approved inference locations alone do not settle those transfers. No published policy or consent wording is amended by this review.

## Minimal next approval package

1. Resolve the AWS regional denials and inspect the exact offer/FTU state in one administrative session; preserve sanitised findings, no repeated audit loops.
2. Obtain owner confirmation of other Bedrock workloads/projects/logging consumers before proposing any shared-account privacy writes.
3. Present the concrete privacy/account impact, exact model agreement and FTU wording, Azure federation configuration and USD 5/40-attempt evaluation manifest for separate approval. Keep runtime/audit grants separated.
4. Only after those prerequisites and a separately approved staging release/execution route exist, perform an approved metadata-only runtime proof, then the explicitly authorised fictional-text evaluation. This document authorises neither.

PR #189 stays draft and PR #182 stays unmerged. Remaining unresolved commercial, retention and transfer points must be answered before live research or production AI activation.
