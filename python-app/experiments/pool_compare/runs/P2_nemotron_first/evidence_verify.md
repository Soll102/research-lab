# Citation Verification Report

Total claims checked: 13
Verified (SUPPORTS): 0
Contradicted: 0
Not mentioned: 13
Verification rate: 0.0%

## ⚠️ Unsupported Claims
- Line 7: - **Method description**: Replace or augment the dot-product self-attention with cheaper similarity ... (cites [2, 3])
  - Reason: The snippets from papers 2 and 3 do not contain the specific method description (element-wise squared Euclidean distance, linearised kernels) nor the explicit statement that pure attention beats recurrent/convolutional baselines.
- Line 9: - **Cons**: Linearised variants often lose “spikiness” and long-range compression fidelity ; pure at... (cites [2])
  - Reason: The snippet from paper 2 does not discuss linearised variants, loss of spikiness, long-range compression fidelity, or GPT-4-level reasoning requirements.
- Line 10: - **Papers that follow this approach**: , .... (cites [2, 3])
  - Reason: The provided snippets from papers 2 and 3 do not state that they follow the approach described in claim 0 (replacing dot-product with cheaper metrics).
- Line 13: - **Method description**: Instead of injecting the entire tool schema (the “MCP Tax”) every turn, co... (cites [1])
  - Reason: The snippet from paper 1 describes the problem (Tools Tax) but does not mention the proposed method (ISO score, tool gating, tool attention analogy).
- Line 14: - **Pros**: Cuts context bloat from ~10–60 k tokens down to only the relevant subset; reduces KV-cac... (cites [1])
  - Reason: The snippet from paper 1 only quantifies the context bloat problem; it does not describe the pros of reducing it or KV-cache pressure effects.
- Line 16: - **Papers that follow this approach**: .... (cites [1])
  - Reason: The claim contains no substantive content to verify against the cited paper about MCP tool gating and lazy schema loading.
- Line 19: - **Method description**: Study how human attention mechanisms (saliency, top-down control) can insp... (cites [4])
  - Reason: The cited paper content is empty, so it cannot discuss human attention mechanisms or open-ended agent tasks.
- Line 22: - **Papers that follow this approach**: .... (cites [4])
  - Reason: The claim contains no substantive content, and the cited paper content is also empty.
- Line 27: | Element-wise attention  | Lower than SA, still O(n·d) | Retains long-range info but compressed | I... (cites [2])
  - Reason: The provided introduction discusses self-attention complexity but does not specify element-wise attention complexity, compression properties, similarity metrics, or prototype status.
- Line 28: | Original Transformer  | High for large n; small variants fit | Full bidirectional context | Depth/... (cites [3])
  - Reason: The provided introduction discusses RNN limitations and attention dependencies but does not mention the specific Transformer attributes listed in the claim.
... and 3 more
