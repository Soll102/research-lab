# Release 3: evidence-bound conference authoring

Status: approved; OpenRouter free models only. Parent:
[Labs expansion](2026-11-19-labs-expansion-design.md).
Inputs: Release 2 project/material/result contracts and existing citation maps.

## Venue and contribution planning

Extend existing manuscript planning and conference export; do not replace the
native DAG. Add `cvpr-2027-review` and `iclr-2026-review` profiles using the already
bundled pinned styles. Profile content records source/hash, review/anonymity
settings, applicable rules and verification status. Do not infer a current
submission page limit from the style name: unresolved venue policy remains
`rules_unverified`. A generic profile has no certified conference compliance.

Resolve the profile before planning. Persist its identity in the plan/checkpoint.
Venue changes invalidate the plan/export/venue review, not raw measurement facts.
Unknown/missing profiles create a clear setup error before writing begins.

Contribution entries have stable IDs, type (`published_synthesis | empirical |
hypothesis`), statement, supporting source/observation IDs and limitations.
Unbound proposed contributions are not promoted to established novelty.
Section contracts bind contribution, source, measurement, table and figure IDs,
scope and target space. The abstract remains written after the body.

## Tables and figures

Render observation tables deterministically from approved registry entries,
preserving units, conditions, excluded trials and precision. Display rounding
policy is recorded; comparisons use full precision rather than rounded cells.
No model-generated replacement table can override the bound results table.
This is the compliant-project publication rule: Labs and adapted PaperOrchestra
preserve/reinsert canonical tables at writing and refinement boundaries. Direct
upstream provider/reference mode is excluded by the user's free-only constraint.
External compilation still cannot grant a reviewed-draft status on its own.

Add fixed built-in line/bar plot recipes, not arbitrary model-supplied plotting
Python, as the initial plotting capability. Each plot binds selected observations,
axis units, transformation/filter policy, raw data, recipe/version and output
hashes. Incompatible units or conditions block rankings/aggregations that depend
on compatibility. Error bars require actual justified uncertainty data.

Built-in rendering is an explicit user action; it does not enable the
new-experiment sandbox branch. Arbitrary user/generated code remains subject to
existing execution permissions and is outside this plotting MVP. Importing an
unbound existing figure is allowed only as a labeled supplied illustration;
its data-lineage status cannot become verified.

Validate manuscript numeric/caption references against the approved registry.
Unsupported derivations and missed/ambiguous claims remain issues rather than
being treated as complete semantic audit coverage.

## Compile, review and export

Reuse `crew_latex.py` for native Markdown exports. Validate generated assets and
bibliography before packaging. Explicit compilation records fresh PDF hash,
compiler/version, return code, citations/assets, layout issues and page count.
TeX execution cannot read unrelated workspace files or execute shell commands;
compile untrusted document/figure inputs in prepared isolation with no shell
escape and pinned local styles. If safe compilation is unavailable, retain the
source project and report `not_requested`/`failed`, not a successful venue check.

Where a verified venue profile supplies a page rule, enforce the rule's defined
body/reference accounting rather than assuming all PDF pages count equally.
Where rules are unresolved, show the count and `rules_unverified` without guessing.

Bounded targeted revisions retain the best prior draft/review and recheck
modified claims/tables/figures. Export separate manuscript and private provenance/
review packages. The public manuscript package excludes runtime prompts, raw
private materials, evaluator gold and review identity mappings.

Human submission approval binds the final package hash and cannot be restored
after document/asset/venue changes. The app does not submit the paper.

## Acceptance

Tests cover missing profile, profile/hash drift, abstract ordering, unbound
contributions, exact tables and rounding, mixed units/conditions, fabricated error
bars, stale/unsafe figure paths, caption-data mismatch, unsafe TeX, failed or
timed-out compilation, stale PDFs, unresolved citations, unknown page policy,
anonymous export, package allowlists and approval invalidation.

Use fake compiler/renderer adapters in CI. Real local conference compilation is
an explicit integration check, independent of scientific-quality evaluation.
