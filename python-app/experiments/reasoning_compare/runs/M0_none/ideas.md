## Hypothesis 1: A small model with typed tool interfaces can match a large general-purpose model on constrained agent tasks

**Statement.** A 0.5–3B instruction-tuned model, equipped with a small set of JSON-schema-validated tools, selective context retrieval, and deterministic execution checks, will achieve task-completion accuracy within a few percentage points of a large cloud model on structured laptop tasks such as file organization, calendar manipulation, form filling, and local information extraction.

**Why this is new.** The synthesis identifies specialization, constrained actions, and selective retrieval as promising, but the supplied evidence does not test whether combining them can close the reliability gap with Claude- or GPT-class systems. Most comparisons focus on model size or benchmark knowledge rather than the complete small-agent stack.

**Cheapest verification.** Create 100–300 self-generated tasks from templates over local mock file systems, calendars, contacts, and spreadsheets. Include ambiguous, missing-information, and adversarial cases. Compare:

- a small model without tools;
- the same model with retrieval;
- the same model with retrieval and typed tools;
- a large-model baseline if available, or a larger local model as a secondary baseline.

Measure exact task success, invalid tool calls, correct arguments, and unsupported-action rate. A preliminary CPU-only test can use a small instruction model such as FLAN-T5-base or another locally available 1–3B model, with mocked tool execution.

---

## Hypothesis 2: Separate “understanding” from “action” through a two-pass agent will reduce errors more effectively than increasing model size alone

**Statement.** A two-pass architecture—first producing a structured representation of the user’s goal, context, constraints, and missing information, then selecting or executing an action—will reduce agent errors on ambiguous requests compared with a single-pass prompt, even when the underlying small model is unchanged.

**Why this is new.** The synthesis highlights ambiguity handling and context understanding as untested capabilities. A common assumption is that larger models are preferable because they “understand more.” This hypothesis instead tests whether explicit decomposition and structured intermediate state provide a larger reliability benefit for compact models.

**Cheapest verification.** Generate a dataset of roughly 200 synthetic requests containing:

- explicit goals;
- implicit constraints;
- conflicting context;
- missing required fields;
- requests requiring clarification;
- requests requiring refusal or escalation.

Have each system output a fixed JSON object such as:

```json
{
  "goal": "...",
  "constraints": ["..."],
  "missing_information": ["..."],
  "selected_action": "...",
  "arguments": {}
}
```

Score goal extraction, constraint preservation, correct clarification, valid action selection, and argument correctness separately. A rule-based evaluator can check most outputs without a human annotator. Compare single-pass generation with two-pass generation using the same CPU model and retrieval index.

---

## Hypothesis 3: Verification will be more important than raw model quality for minimizing low-probability failures

**Statement.** For laptop agents, a compact model paired with a deterministic verifier and a limited retry loop will have a lower frequency of consequential errors than a larger model without verification, especially for tool calls, calculations, and multi-step procedures.

**Why this is new.** The synthesis argues that benchmark accuracy does not establish reliability, but it does not quantify the contribution of verification. This hypothesis isolates verification as the primary experimental variable rather than confounding it with model scale.

**Cheapest verification.** Build a synthetic benchmark of 300–500 tasks with programmatically checkable answers:

- arithmetic and unit conversion;
- database filtering;
- JSON transformation;
- file renaming or copying in a sandbox;
- multi-step workflows with exact final states;
- tool calls with intentionally invalid arguments.

Implement a verifier that checks schemas, permissions, arithmetic, preconditions, and final state. Compare:

1. model output without verification;
2. model output with schema validation only;
3. model output with semantic and state-based verification;
4. model output with verification and one retry.

Report overall success, severe-error rate, recovery rate, average number of calls, and latency. All execution can run on CPU using mocked or sandboxed tools.

---

## Hypothesis 4: Compact agents can be made more robust through task-specific retrieval rather than long-context processing

**Statement.** A small model using short, task-relevant retrieval passages and explicit source metadata will outperform the same model given the full context window on long-context agent tasks, while reducing memory use and latency.

**Why this is new.** The synthesis mentions selective context retrieval as a likely advantage of small systems, but does not experimentally separate the effects of context length, relevance, and provenance. The proposed hypothesis tests whether retrieval quality—not merely context capacity—is the critical factor for compact agents.

**Cheapest verification.** Generate a synthetic corpus of documents, notes, records, and policy files. Construct questions whose answers require combining two or three facts, as well as distractors with similar names and dates. Evaluate:

- full-context prompting;
- retrieval without reranking;
- retrieval with lexical or embedding ranking;
- retrieval with source labels and citations;
- retrieval that deliberately returns no answer when evidence is absent.

Use exact-match or rule-checked answers where possible, plus a small manually reviewed subset for open-ended questions. Measure accuracy, unsupported claims, source-attribution accuracy, context tokens, and CPU latency. A CPU-friendly setup can use BM25, a small local embedding model, and a FLAN-T5-small/base generator.

---

## Hypothesis 5: Escalation policies based on uncertainty and task risk will improve overall system reliability

**Statement.** A small local agent that escalates only when a calibrated uncertainty estimate, missing evidence, failed verification, or high-risk action is detected will achieve a better safety–capability tradeoff than an agent that always uses the small model or always delegates to a larger model.

**Why this is new.** The synthesis recommends escalation for open-ended or high-stakes requests but provides no operational policy or evidence about which signals predict failure. This hypothesis turns escalation into a measurable routing problem rather than an informal recommendation.

**Cheapest verification.** Use the same synthetic task suite to simulate:

- a small local model;
- a larger model or oracle-style policy;
- escalation rules based on retrieval absence, low confidence, schema failure, verification failure, and task category.

Because a real cloud model is not required for the core experiment, use an intentionally imperfect local model and a rule-based “specialist” controller as the escalation target. Later, if API access is available, compare against a large model on a held-out subset.

Measure:

- success without escalation;
- correct escalation rate;
- unnecessary escalations;
- successful recovery after escalation;
- severe-error rate;
- average inference cost.

The hypothesis is supported if a simple calibrated threshold improves expected success or reduces severe errors at a modest escalation rate.

---

## Recommended minimum experiment

The strongest initial study would combine Hypotheses 1–3 in one CPU-only pipeline:

1. a small local model;
2. structured goal extraction;
3. short retrieval;
4. typed tool calls;
5. deterministic validation;
6. one repair attempt;
7. escalation for missing information or failed validation.

The key evaluation should not be general benchmark accuracy. It should report **end-to-end task success, severe-error rate, clarification accuracy, invalid tool-call rate, recovery rate, latency, and memory use**. This directly addresses whether a small laptop agent can be reliable enough in practice, while avoiding the unsupported claim that a small model generally surpasses Claude or GPT.