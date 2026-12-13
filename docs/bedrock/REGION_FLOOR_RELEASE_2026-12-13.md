# RegionFloor replacement — ready for owner review and manual application

13 December 2026. **Prepared offline from the complete policy supplied by Thomas; not applied to AWS.** Policy `p-232d8zg2`, AdvancedModeRegionRestrictionSecurityControlPolicy, organization `o-ug9js5h5yt`, root `r-ao9z`. PR #189 remains draft and PR #182 remains unmerged. The former missing-Content blocker is resolved.

## Files to use

- **[Complete replacement JSON — copy this entire file](staging-proposals/region-floor-review-2026-12-13/candidate.compact.json)**. This is the full six-statement policy, not a JSON patch or an abbreviated example.
- **[Original policy — rollback copy](staging-proposals/region-floor-review-2026-12-13/original.json)**. This is the complete three-statement policy supplied by Thomas.
- [Readable replacement](staging-proposals/region-floor-review-2026-12-13/candidate.json), for review rather than direct CLI/API submission.
- [Exact diff](staging-proposals/region-floor-review-2026-12-13/review.diff), [generator manifest](staging-proposals/region-floor-review-2026-12-13/review.json) and [actual-policy verification](staging-proposals/region-floor-review-2026-12-13/verification.json).

The compact replacement is **7,315 ASCII characters**, under the current **10,240-character SCP limit**, leaving 2,925 characters. The readable version contains 10,435 characters including whitespace, so use the compact file for application. AWS documents that the console removes optional whitespace; CLI/API submission does not automatically do so. No quota increase is required.

## Baseline and comparison

The existing `scripts/prepare_region_floor.py` was used **unchanged**. The input passes its expected RegionFloor shape: Deny, Resource `*`, fourteen original NotAction entries, and only the four-value StringNotEquals RequestedRegion condition. No guessed AWS template, invented action or omitted statement was substituted.

| Item | Original supplied policy | Proposed replacement |
| --- | --- | --- |
| Statements | 3 | 6 |
| `UsEast1Partitional` | 161 NotAction entries; US East condition | **Unchanged**, including every action, order and condition |
| `UsWest2Partitional` | 35 NotAction entries; US West condition | **Unchanged**, including every action, order and condition |
| RegionFloor restrictions for other principals/accounts | Existing fourteen exceptions and original region condition | Same deny decisions; the exact audit role is factored into separate guarded statements |
| New audit-role privacy exception | Blocked outside original exempt regions | Only `bedrock:GetAccountDataRetention` and `bedrock:GetModelInvocationLoggingConfiguration` in the seven reviewed European regions |
| New audit-role EC2 exception | London blocked | Only `ec2:DescribeRegions` through `eu-west-2` |
| Other operations | Original SCP behaviour | Unchanged; no new model, token-count, Marketplace, privacy-write, IAM-write or resource-creation exception |
| IAM/trust, attachments, region activation | No change | No change |
| Compact length | 5,586 characters | 7,315 characters |

Only this exact principal receives new exceptions:

```text
arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly
```

The seven privacy-read regions are `eu-west-2`, `eu-west-1`, `eu-west-3`, `eu-central-1`, `eu-north-1`, `eu-south-1`, `eu-south-2`. EC2's additional exception is London only. Neither another account's same-named role, the Azure runtime role, a role path/case variation nor a missing principal ARN receives the exception.

The region guards retain the original selected/US/`unspecified` values through a union with the required regions. Those original values are **not new permissions**: preserving them avoids changing prior behaviour, and both US partition denies remain effective. The actual-policy decision comparison verifies that only the intended European/London reads change. The original model invocation and CountTokens exemptions are also preserved, not newly granted. The audit role's separate IAM nonmetadata deny is untouched. An SCP exception is not an IAM Allow and does not override other applicable controls.

Canonical JSON hashes (keys sorted, compact separators; independent of display formatting):

```text
Original:  da02992ddb64d632abce5de16d48c43e12e00b1e65dad0063fb1a9bf2603a8ad
Candidate: cf87c0b7d4ab5ffaffc90d28e29a01d1e13d04fe4e9e53b6ec956719e5501933
```

The **raw compact replacement file** SHA-256, which differs from the canonical sorted-key hash above, is:

```text
423c70a82fa95a3dfc8f3ae40b98fcc17fe62fb9c928e399388bf24a00cf90c2
```

These are hashes of the user-supplied baseline and locally generated candidate, not a fresh read of AWS. Compare the live Content to the original immediately before saving; do not overwrite intervening changes.

## Verification completed offline

The existing decision matrix now runs against both its synthetic baseline and this exact supplied policy. Its small local evaluator was extended to understand the supplied US statements' StringEquals condition; the generator itself was not changed.

Each matrix covers **1,680 combinations**: seven principal contexts, twelve region contexts and twenty operations. The supplied-policy matrix records **13 removed denials**: two privacy reads in six additional European regions plus London DescribeRegions. Stockholm privacy reads were already outside the original RegionFloor deny. There are **zero nonmetadata decision changes**, and every unrelated original statement is structurally identical.

The selected operations include ordinary/streaming model invocation, Mantle inference, CountTokens, Marketplace subscription, IAM/privacy writes, EC2 creation, region activation and unrelated S3 requests. Wrong accounts/names/paths/case, missing principal/region and similarly named operations remain constrained as before. Additional tests pin the exact baseline hash and 161/35/14 action counts, reproduce both saved candidate formats, preserve the original, enforce quota and reject unsafe shapes/repeated amendment/output overwrite.

This verifies the supported offline policy semantics and exact preserved data. It is not a live AWS policy simulation, fresh effective-permission attestation, model-access verification or proof of service propagation. No protected audit or model call was made. Current GitHub CI results are recorded in the PR description.

## AWS Console: apply only after reviewing the exact candidate

1. Download/open the **compact replacement** and **original rollback copy** above. Use an existing authorised **organization management-account** session. Open AWS Organizations; verify organization **o-ug9js5h5yt**. The existing AWS Settings route is Projects → Manage this organization → Manage policies if needed.
2. Select **Policies → Service control policies → AdvancedModeRegionRestrictionSecurityControlPolicy**. Verify policy ID **p-232d8zg2**. In **Targets**, verify the existing attachment includes root **r-ao9z**. Do not attach/detach anything or select another policy.
3. Open **Content**. Confirm that the complete live JSON equals the supplied original, including the two US statements and RegionFloor. Preserve this live pre-change copy and the target record. If content/attachments differ, **stop and reconcile the difference before saving**. Do not use the older baseline to overwrite another change.
4. Choose **Edit policy**. Replace the entire JSON Content with **all of `candidate.compact.json`**. Keep the name, description, type and attachments unchanged. Review validation feedback and confirm the six statement IDs listed below. If editability is unexpectedly denied, stop; do not detach the policy or add IAM permissions.
5. Once you approve the reviewed edit in the console, choose **Save changes**. This changes a root-attached policy, so retain the exact approved content and change time. No other setting is part of this action.
6. Reopen **Content** after the save. Confirm it equals the full candidate, allowing formatting/key-order differences only. Verify the statement IDs, the unchanged US statement contents, the exact audit ARN, privacy action names and region values, and the London-only EC2 addition. Recheck **Targets** still includes the same root. Preserve the existing CloudTrail UpdatePolicy event metadata if available; do not create new logging resources.
7. Report that this exact policy was saved successfully. **Do not enable Milan/Spain, accept model terms, modify privacy settings or run a playground prompt to test it.** I will then check the existing protected audit prerequisites and required environment approval before the authorised metadata-only continuation.

Expected statement IDs after save:

```text
UsEast1Partitional
UsWest2Partitional
RegionFloor
RegionFloorAuditOtherActions
RegionFloorAuditPrivacyRegions
RegionFloorAuditEc2Regions
```

For optional offline comparison of a downloaded live Content, the unchanged generator can print its canonical hash without making an AWS call:

```bash
python -m scripts.prepare_region_floor saved-current-content.json
```

The expected post-save value is the candidate canonical hash above. A hash comparison does not make the console save atomic; coordinate against concurrent policy edits.

## Rollback procedure

1. Do not launch the protected audit if the save/read-back is wrong or an unexpected issue appears. Preserve the observed Content and change time.
2. Reopen the **same policy p-232d8zg2**. Confirm the current Content is the candidate you just applied. If someone changed it afterward, stop and reconcile before overwriting their work.
3. If rollback is needed and you authorise it, choose **Edit policy** and replace the entire Content with the complete preserved **original.json**. Restore no other settings; leave name/description/attachments unchanged. Choose **Save changes**.
4. Re-read Content. Verify only the original three statement IDs remain, both US statements match exactly, and the canonical hash equals **da02992ddb64d632abce5de16d48c43e12e00b1e65dad0063fb1a9bf2603a8ad**. Recheck root **r-ao9z** remains attached and record existing event metadata.
5. Report the rollback and stop. Do not detach the policy, broaden IAM, enable regions or automatically rerun the audit. Restoring this original policy restores its prior metadata denials as well.

## What this does not resolve

Milan and Spain remain disabled under the last owner-confirmed findings. This amendment removes the specified SCP obstacle but does not propagate IAM into those regions. A subsequent audit can therefore still report their direct regional metadata as unavailable. Their enablement requires your separate approval; they remain actual inference destinations and cannot be dropped from the privacy review.

After your successful application confirmation, the next protected read-only audit remains subject to its existing main-only/manual-review controls and a current prerequisite check. No automatic retry is authorised. Following satisfactory verification, continue the existing Azure audience/assignment → actual staging claims → exact metadata-only runtime trust/proof roadmap. Neither this package nor an audit success authorises merging PR #182/#189, cloud region enablement, privacy writes, agreement acceptance, deployment, expenditure, research transmission or AI activation.

Official sources checked 13 December 2026: [SCP size and whitespace handling](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_reference_limits.html), [Console editing and root-policy effects](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_policies_update.html), [full-content UpdatePolicy contract](https://docs.aws.amazon.com/organizations/latest/APIReference/API_UpdatePolicy.html).
