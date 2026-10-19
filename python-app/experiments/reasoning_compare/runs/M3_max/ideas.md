## Research directions

A laptop-sized model is unlikely to beat Claude or GPT on open-ended language tasks. The more promising hypothesis is that a **small model plus a carefully engineered harness** can beat much larger models on a user’s repeated, well-defined tasks while using less memory, energy, and latency. The following hypotheses are testable on CPU-only hardware.

### Hypothesis 1: Context sufficiency gating will reduce small-model errors more than larger context windows

**Statement.** A small model equipped with a lightweight “context sufficiency” classifier can improve task accuracy and calibrated abstention by detecting missing, ambiguous, or contradictory information and asking a clarifying question instead of generating an unsupported answer.

**Why it is new.** Retrieval-augmented generation and larger context windows primarily increase the information available to the model. This hypothesis instead treats *whether the available context is sufficient* as an explicit decision problem. It differs from generic confidence estimation because sufficiency is evaluated over the user question, retrieved context, and required task constraints—not merely the model’s token probabilities. It also extends tool-attention ideas by making retrieval conditional on unresolved information needs.

**Cheapest verification.**
1. Select 150–300 tasks from local applications, such as file organization, scheduling, coding assistance, document processing, or data analysis.
2. Generate both complete and deliberately incomplete variants of each task.
3. Compare:
   - direct small-model prompting,
   - retrieval without a sufficiency gate,
   - retrieval plus a context-sufficiency gate and one clarifying question.
4. Measure exact task success, unsupported-answer rate, number of unnecessary clarifications, latency, and peak RAM.

A compact embedding model or TF-IDF classifier can implement the gate. A template-based baseline is also sufficient initially: compare the requested fields with fields present in the context and flag contradictions.

### Hypothesis 2: Constrained tool schemas will narrow the small–large model gap

**Statement.** For operational tasks involving calculators, file systems, databases, calendars, or code execution, a small model using narrow JSON schemas and deterministic validation tools will outperform a larger general-purpose model without tools, and may approach a larger tool-using model.

**Why it is new.** Tool-augmented language models are common, but the central claim here is that *constraint design can compensate for reduced model scale*. Rather than exposing many broad tool descriptions, each tool would have a small number of typed parameters, explicit preconditions, error messages that identify the violated constraint, and a deterministic executor. This is narrower and more testable than the general claim that “agents need tools.” It also complements lazy tool loading by reducing the reasoning burden imposed by each visible schema.

**Cheapest verification.**
1. Implement 5–10 CPU-only tools, such as a calculator, CSV filter, text counter, file search, calendar availability checker, and JSON validator.
2. Construct 200–500 tasks with unambiguous ground truth, including invalid dates, empty search results, conflicting file names, and malformed inputs.
3. Compare a 1B–3B model with:
   - free-form prompting,
   - broad multi-tool prompting,
   - narrow typed schemas and deterministic execution.
4. Score final task success, invalid tool-call rate, recovery rate after tool errors, execution time, and RAM use.

The initial test can use a local instruction model through Ollama, llama.cpp, or another available CPU runtime. A rule-based planner can also serve as a strong control to determine whether gains come from the model or from the tool constraints themselves.

### Hypothesis 3: Executable verification and bounded plan repair will improve reliability more than self-reflection

**Statement.** A small agent that generates a short typed plan, executes each step, verifies the result with deterministic checks, and permits only one or two bounded repair attempts will make fewer uncorrected errors than a small agent using unrestricted chain-of-thought or unconstrained self-critique.

**Why it is new.** Self-reflection, verifier models, and ReAct-style agents already exist. The distinguishing hypothesis is that reliability comes from **externally executable checks and bounded modification of an existing plan**, not from generating longer reasoning traces. This targets a likely failure mode of small models: plausible but internally inconsistent procedures. The approach also provides a clear stopping rule, preventing repeated reflection from consuming context without measurable improvement.

**Cheapest verification.**
1. Create 100–300 tasks in simulated file, database, spreadsheet, and code environments.
2. For each task, define a typed plan and one or more executable success checks.
3. Compare:
   - direct answer,
   - free-form reasoning,
   - unconstrained self-critique,
   - typed plan plus verifier plus at most two repairs.
4. Measure:
   - final success,
   - unrecoverable-error rate,
   - number of execution steps,
   - context tokens consumed,
   - CPU latency.

Verification should initially use exact checks—expected file exists, numeric result matches, required fields are present, tests pass, or no forbidden operation occurred. A second phase can test whether a local NLI model adds value over these deterministic checks.

### Hypothesis 4: Structured, selectively updated memory will beat larger context and flat vector retrieval

**Statement.** For multi-session desktop tasks, a small model with structured user facts, task state, and explicit conflict handling will outperform both a longer-context small model and a conventional vector-memory system.

**Why it is new.** Much of the existing retrieval literature focuses on retrieving relevant passages. This hypothesis treats memory as **typed operational state** with different update rules for stable preferences, temporary task state, and retrieved evidence. It also introduces explicit contradiction handling rather than allowing recent and old statements to compete implicitly. The expected benefit is reduced instruction interference: the model sees only the facts needed for the current task and is warned when memories conflict.

**Cheapest verification.**
1. Generate 50–100 synthetic multi-session scenarios, such as project renaming, preferred output format, recurring reminders, or changing device settings.
2. Populate each scenario with stable facts, temporary facts, outdated facts, and contradictions.
3. Compare:
   - full transcript truncation,
   - embedding retrieval,
   - recency-based summarization,
   - typed memory with conflict flags.
4. Measure action correctness, violation of stable preferences, use of stale facts, contradiction detection, prompt length, and latency.

A flat JSON or SQLite representation is sufficient for the first experiment. The memory selector can initially be lexical, avoiding the need for a separate neural model.

### Hypothesis 5: Harness improvements show diminishing returns as model size increases

**Statement.** The benefit of structured tools, sufficiency gating, executable verification, and typed memory will be largest for models in the 0.5B–3B range and will decrease for stronger models, suggesting that capability is allocated between model scale and system design.

**Why it is new.** The literature often evaluates either small efficient models or heavily scaffolded agents. This hypothesis jointly measures *model scale and harness complexity*, producing a Pareto frontier for local agents. It offers a more precise answer to whether small models can “beat” modern LLMs: they may not dominate on general reasoning, but the experiment can identify where they dominate on reliability, cost, privacy, and repeated task performance.

**Cheapest verification.**
1. Run the same task suite with at least three locally available model sizes, such as approximately 0.5B, 1B–3B, and a larger quantizable model if memory permits.
2. Apply the same four harness components incrementally rather than changing the task set.
3. Plot or tabulate task success, calibrated abstention, latency, RAM, and energy proxy against model size.
4. Include a simple baseline that always abstains on high-risk tasks to ensure improvements are not merely caused by refusing more work.

The key test is the **interaction between model size and harness contribution**. If every model gains equally from scaffolding, the result supports general tooling benefits. If small models gain disproportionately, it supports compensation-for-scale. If larger models dominate even after equal scaffolding, the result sets a realistic boundary for laptop agents.

## Recommended first experiment

The cheapest informative study would combine Hypotheses 1 and 2:

- use one CPU-runnable 1B–3B instruction model;
- construct 200 tasks with complete, incomplete, ambiguous, and tool-error cases;
- compare direct answering, retrieval, and retrieval with sufficiency gating;
- use narrow typed tools with deterministic validation;
- measure accuracy, unsupported responses, tool errors, latency, and peak RAM.

This experiment directly tests the most important claim behind a “strong small agent”: **most of the achievable reliability gain may come from controlling when and how the model acts, rather than merely increasing parameter count**.