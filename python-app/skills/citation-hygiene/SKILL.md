---
name: citation-hygiene
description: Check that every [n] exists, points at the right paper, and that no claim borrows a paper it does not have
source: https://github.com/Boom5426/Nature-Paper-Skills (MIT, 595 stars, skills/core/citation-verifier)
---

Adapted from Boom5426/Nature-Paper-Skills `citation-verifier` (MIT). Use when
reviewing a draft's citations.

## Existence
Every `[n]` in the text must be in the retrieved paper list, and every listed
paper must be cited at least once. A citation to a famous paper that is not in
the list is fabrication, even when the paper obviously exists — the reader
cannot check what was never retrieved.

## Support
For each claim, ask which listed paper actually says it. A number may only be
attributed to the paper whose text contains that number; "widely reported" is
not a source. If two papers disagree, the sentence must say so rather than
citing the more convenient one.

## Reference entries
Titles, authors, years and URLs come from the retrieved list verbatim. Never
complete a missing DOI, venue or page range from memory. Placeholder entries
("Author et al., 2024", "arXiv:XXXX.XXXXX") are defects, not placeholders.

## Silence is an answer
When the retrieved literature does not cover a point, write "the retrieved
literature does not address this" and stop. Do not cite an adjacent paper to
make the paragraph look sourced.

## Report, don't fix silently
In a review, list each defect with its location: out-of-range `[n]`, uncited
paper, claim whose cited paper does not contain it, placeholder reference. The
author decides the fix; a reviewer that quietly rewrites citations hides the
problem.
