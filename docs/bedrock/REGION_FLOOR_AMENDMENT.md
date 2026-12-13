# RegionFloor amendment — exact scope for approval

**13 December update: the full user-supplied Content is now preserved, transformed and tested; [the complete replacement, comparison and rollback instructions](REGION_FLOOR_RELEASE_2026-12-13.md) supersede the former missing-baseline status below. No AWS change or audit has been performed.**

1 December 2026. **Prepared, not applied.** Target policy `p-232d8zg2`, AdvancedModeRegionRestrictionSecurityControlPolicy, organization `o-ug9js5h5yt`, root `r-ao9z`. The attachment and missing exemptions were confirmed by Thomas's manual inspection. This proposal changes no IAM policy, trust, attachment, region opt-in, model agreement or AI setting.

## Proposed exception

Only requests whose `aws:PrincipalArn` is exactly:

`arn:aws:iam::989524731482:role/CitizenCentricGitHubBedrockAuditReadOnly`

| Operations | Only newly exempted requested regions |
| --- | --- |
| `bedrock:GetAccountDataRetention`, `bedrock:GetModelInvocationLoggingConfiguration` | `eu-west-2`, `eu-west-1`, `eu-west-3`, `eu-central-1`, `eu-north-1`, `eu-south-1`, `eu-south-2` |
| `ec2:DescribeRegions` | `eu-west-2` only |

The exact role ARN also pins account 989524731482. It is not a role-name, account, path or session wildcard. For an assumed-role request, AWS's PrincipalArn condition contains the IAM role ARN, not the `arn:aws:sts::...:assumed-role/...` session ARN. Existing IAM/session permissions must still allow the read: removing this SCP deny is not an Allow or a bypass of another policy.

The generated replacement factors one RegionFloor statement into four Deny statements:

| Statement | Exact intended behaviour |
| --- | --- |
| `RegionFloor` | Original NotAction, Resource and region condition, plus ArnNotEquals for the exact audit role. Every other principal keeps the original deny, including other accounts, case/path/name variations and requests lacking PrincipalArn |
| `RegionFloorAuditOtherActions` | Original statement for the exact audit role, except the three named reads are added to NotAction. Every other previously denied operation stays denied |
| `RegionFloorAuditPrivacyRegions` | Exact audit role, Action limited to the two privacy reads; deny outside the original allowed region set **union** the seven reviewed regions |
| `RegionFloorAuditEc2Regions` | Exact audit role, Action limited to DescribeRegions; deny outside the original allowed region set **union** London |

The union preserves reads that were already outside the original RegionFloor deny, rather than introducing new denials in the original allowed regions. There is no general seven-region expansion for other operations. Other statements, including UsEast1Partitional and UsWest2Partitional, remain structurally identical and in order. Other attached SCPs remain effective. ManagedAccountSecurityControlPolicy and the unattached budget policy are untouched.

### Required baseline: complete current Content

**A paste-ready full replacement is not certified yet.** The current task supplies the attachment, policy ID and missing exemptions, but not the complete saved Content JSON. Context retrieval confirmed a previous paste existed but did not expose its full action lists. The direct saved-policy Console page still returned Site Unavailable (HTTP 403). We will not substitute AWS's public example, invent the omitted lists or overwrite unrelated statements.

The remaining input is the complete current **Content** of policy p-232d8zg2, including every statement. This is organizational policy metadata, not a token or credential. A description, screenshot of Targets, IAM role policy or an abbreviated RegionFloor alone is insufficient. Supply that Content once; the assistant can then generate and present the complete candidate JSON and exact diff offline, without any further AWS call or permission expansion.

## Offline generation already prepared

[scripts/prepare_region_floor.py](../../scripts/prepare_region_floor.py) has no cloud SDK, credential access, network request or apply command. Its inputs are a saved Content JSON and its canonical expected SHA-256. It preserves all non-RegionFloor statements. Unsupported/extra RegionFloor conditions fail closed for manual review instead of being silently dropped; duplicate JSON keys, an already amended policy, hash mismatch and an over-quota candidate are rejected.

Optional commands for an existing local Python environment, from the repository root; the assistant can do this after receiving the baseline instead of asking Thomas to run them:

```bash
python -m scripts.prepare_region_floor saved-policy-content.json
```

This prints only the canonical baseline hash. After reviewing that exact baseline, use its actual hash:

```bash
python -m scripts.prepare_region_floor saved-policy-content.json \
  --expected-sha256 <actual-canonical-baseline-hash> \
  --output region-floor-review
```

The new output directory contains:

- `original.json`: complete original Content, for preservation/review.
- `candidate.json`: complete readable replacement Content.
- `candidate.compact.json`: the same complete replacement without optional whitespace, for the later approved console save.
- `review.diff`: exact original/candidate diff.
- `review.json`: policy/root/organization IDs, baseline/candidate canonical hashes, compact size and proposal-only status.

No output is a cloud command. The directory must not already exist. The script does not read policy identity or attachment from AWS, so the operator must verify those separately. Its expected hash is a local preparation guard; AWS UpdatePolicy has no atomic expected-hash precondition.

The current documented **SCP** maximum is **10,240 characters**; 5,120 is the RCP limit. The generator checks compact ASCII serialization against the SCP limit. CLI/API callers must send the compact file, since they do not automatically remove whitespace. If the quota check fails, stop for a separate design review; do not broaden action wildcards or split/detach/attach policies automatically.

## Security verification and limitations

The focused tests evaluate the original and candidate deny decisions across exact/wrong/missing principals, other accounts, role paths/case, EU/US/other/missing regions, the three reads, invocation/counting, privacy writes, IAM writes, region enablement and unrelated S3 actions. The only removed denials are the named reads for the exact role in their required regions. Other statements and the caller's original input remain unchanged. Tests also cover changed baseline, unexpected conditions, duplicate keys, repeat amendment, quota refusal and output overwrite protection.

These are offline tests of the supported policy subset, not AWS Access Analyzer or a live IAM authorization result. The current RegionFloor shape must match the reviewed generator contract: Deny, Resource `*`, NotAction list and only a StringNotEquals RequestedRegion condition. An actual policy with more conditions requires an exact revised design and additional review. A passing test is not permission to change a root policy or run another audit.

## Manual console steps — only after complete candidate approval

1. Existing management-account session → AWS Organizations → Policies → Service control policies → **p-232d8zg2**. Verify organization/name/type/editability and root target **r-ao9z**. See [policy lifecycle and region-enablement review](REGION_POLICY_OPERATIONS_REVIEW.md) for the documented AWS Settings route.
2. View Content. Compare the entire current parsed document to the approved `original.json` and canonical hash immediately before editing. If it differs, stop and regenerate/review; do not paste a stale candidate. Keep the original Content, attachment record and rollback authority with the approval.
3. **After approval of that exact candidate:** Edit policy → replace Content using `candidate.compact.json` → validate/review → Save changes. Do not change name/description or attachments, select a different policy, add an IAM grant, or enable any region.
4. Read the saved full Content and compare it to the approved candidate; verify target/root and unrelated statements unchanged. Keep existing UpdatePolicy event metadata. Stop on mismatch or denial; do not issue another audit automatically.
5. Any later rollback is a separate authorized write and must not overwrite an intervening legitimate edit. Do not detach the root policy as a rollback.

**Separate decision:** enabling only Milan and Spain in account 989524731482 can permit direct regional identity/metadata use after propagation. It is not part of this SCP amendment and does not approve privacy writes, terms, model invocation or charges. The account-wide security/cost assessment and future console clicks are in [REGION_POLICY_OPERATIONS_REVIEW.md](REGION_POLICY_OPERATIONS_REVIEW.md).

## Approval and support status

The role/action/region exception is ready for scope review. Exact full-content approval and implementation remain blocked on the baseline and generated candidate. No cloud change is being requested on an invented replacement. AWS documents this post-activation regional policy as editable; Support is not required merely because AWS created it. Seek account-specific clarification if the exact policy is protected, if lifecycle overwrite assurances are essential, or if approved corrections and completed propagation do not resolve reads. No Support request was sent.

Sources: [PrincipalArn role context](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_condition-keys.html#condition-keys-principalarn), [SCP quotas](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_reference_limits.html), [UpdatePolicy full-content contract](https://docs.aws.amazon.com/organizations/latest/APIReference/API_UpdatePolicy.html), [documented post-activation editability](https://docs.aws.amazon.com/controltower/latest/userguide/troubleshooting.html).
