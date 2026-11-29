# Proposed Bedrock legal/governance changes — DRAFT, NOT PUBLISHED

29 November 2026. For Politis Ltd/controller review. These are conditional proposed clauses and an amendment register, not a compliance certification, approval record, active supplier notice or amendment to a signed agreement. No canonical policy, generated mobile policy or public legal route is changed by this file.

## Supplier and contractual review

Read the actual AWS Customer Agreement, Service Terms, AWS DPA/UK GDPR addendum and applicable model EULA accepted by the intended account. AWS's GDPR centre describes its contractual addenda; that does not establish the Politis account's acceptance, customer authorisation or a particular healthcare data suitability. Record exact supplier entity, roles, model/service, source/destination regions, retention/no-review configuration, incident terms, support access, deletion and any transfer mechanism/assessment. Determine EU GDPR applicability to the particular controller/processing; do not assume UK incorporation settles it.

The controller remains responsible for the purpose, Article 6 basis and any Article 9 condition, participant information, ethics/safeguarding, DPIA and decisions about material changes/re-consent. Participation consent and a data-protection lawful basis remain separate. No solely automated clinical, eligibility, enforcement or other significant decision is authorised by this integration. A future such use requires a separate legal/technical assessment; an AI research assistant is not approval for it.

## Amendment register

| Existing source | Proposed change / approval needed |
| --- | --- |
| `subprocessor_schedule_v1.md` | Add AWS only after controller authorisation under the actual DPA. Record Bedrock inference as additional processing, exact locations and controls. Reconcile old planned Azure services described as active; do not claim AWS active while staged/disabled. |
| `ai_services_schedule_v1.md` | Add approved Bedrock service/model scope, no autonomous decisions, data/minimisation, strict region/retention/logging/no-training/no-routine-review terms, researcher oversight, source/quotation limitations, usage limits and incident/change procedure. |
| `platform_privacy_notice_v1_1.md` and customer-facing `privacy_notice_v1_1.md` | Describe authorised server-side external inference, purposes/categories, recipient, locations and safeguards truthfully; distinguish external processing from external storage and pseudonymisation from anonymisation. |
| `dpa_article_28_v1_1.md` / SaaS agreement | Verify supplier authorisation/objection mechanism, purpose limitation, confidentiality, security, incident cooperation, subprocessors, international transfers, rights/deletion/return and AWS contractual flow-down. Follow the signed variation process. |
| `participant_information_template_v1.md` / actual study documents | Name AI purpose, permitted data, oversight, recipients/geography, withdrawal consequences and limitations. Record controller's lawful bases and consent/re-consent decision; do not silently assign new wording to old consent. |
| `consent_notice_v1_1.md` | Retain the platform/study distinction; add only approved explanatory cross-reference if needed. Enabling a supplier is not blanket consent to all uses. |
| `data_retention_deletion_policy_v1.md` / `data_rights_policy_v1_1.md` | Clarify transient provider processing, in-flight limitation, no persistent AI conversation/index and metadata-only cost/audit record retention. Approve metadata retention period separately; it is not yet an automated usage-ledger purge policy. Preserve rights/restriction/withdrawal, exceptions and backup handling. |
| Cookie/technology register | No new browser cookie/advertising tracker added. Review backend SDK/tracing metadata and any evaluation exports; do not invent a necessary-cookie choice for Bedrock inference. |
| Onboarding questionnaire / DPIA / security docs | Add exact supplier/model/routing, data minimisation residual risks, ZDR/no-review evidence, OIDC trust, cost/kill-switch controls, processing chain and manual oversight/incident contacts. |

## Proposed AI Services Schedule addition

Where the Customer has authorised the feature and the relevant study’s information-governance arrangements have been approved, Politis Ltd may use Amazon Bedrock to process a limited, study-scoped selection of research material for researcher-supervised evidence retrieval and consideration of contrasting accounts. The service does not receive direct access to the participant database or permission to alter research records.

The approved service specification must identify the exact model or inference profile, every permitted processing location, data categories, purpose, applicable supplier/model terms and verification reference. No unrestricted global routing or unapproved provider/model fallback is permitted. An unavailable or unverified configuration must refuse the AI request while ordinary research functions remain available.

Before authorised research material is transmitted, the service must be configured and verified for the agreed zero-retention processing mode and disabled full invocation-content logging. Participant material must not be used to train shared foundation models, and routine human review of research content by the supplier/model developer is not authorised. Any model, programme or account condition that cannot meet those requirements must not be enabled. These obligations require supplier/account evidence; an application feature flag alone is not evidence of compliance.

Material processed through the approved service leaves Azure for the specified AWS processing locations. Zero retention describes the agreed handling after processing; it does not mean that research information remains exclusively within Azure, or that pseudonymised narrative is anonymous.

AI output is provisional research assistance. The researcher must inspect supporting and contradictory source material, verify quotations and evidence links, consider alternative interpretations and limitations, and decide whether to use or independently amend an interpretation. It must not be presented as an automatically established finding or used to make a solely automated significant decision about a participant.

## Proposed study information paragraph

If this study uses the approved AI support, the research team may send a limited selection of relevant written entries to the specified external AI service to help locate evidence and contrasting accounts. The team will reduce identifying information where appropriate, but the account you provide may still contain personal or sensitive information. A researcher remains responsible for the interpretation and checks the original material; the AI does not make decisions about you. The study information must name the supplier, processing locations, purpose, safeguards and lawful arrangements before this feature is used.

This is a template paragraph; the controller must complete the actual supplier/model/location/rights information in its approved study material. It is not suitable for publication on its own.

## Proposed retention and withdrawal explanation

The research assistant does not retain an external conversation, separate embedding index or provider answer in the platform. Its operational record contains limited organisation/study usage and accountability metadata, not the participant's entry or the generated answer. The controller-approved metadata retention policy must specify its period and access restrictions.

Withdrawal/restriction prevents further eligible collection or processing through the applicable platform controls. A request already transmitted cannot be recalled; the approved supplier's processing and retention safeguards apply to that in-flight request. Information independently copied by a researcher into a finding, memo, report or export follows the controller’s retention, rights and deletion process. Do not promise that absence of an AI chat log erases all researcher-created derivatives.

## Required human evidence before adoption

Customer subprocessor authorisation/notice and any objection period; signed contract variation where needed; verified account/model terms; applicable transfer assessment; DPIA and ethics/safeguarding decisions; study-specific disclosure and material-change/re-consent determination; incident and rights-response owner; approved usage/audit metadata retention schedule. Do not publish these drafts or claim that all UK/EU GDPR, NHS, university or healthcare requirements are satisfied before that evidence exists.

Official review sources: AWS GDPR centre and Service Terms; ICO AI accountability/governance and international-transfer guidance linked in `IMPLEMENTATION.md`. No secondary-source legal conclusion is relied upon.
