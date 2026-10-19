## Hypothesis 1: Grounding and validation will produce the largest error reduction

**Statement.** For domain-specific, fact-intensive tasks, a 3B–8B local model augmented with local retrieval, citation checking, and a deterministic answer validator will have lower end-to-end error than the same model answering directly from its parameters. It may match or exceed a frontier model on narrow tasks, but only when the frontier model does not receive equivalent retrieval and validation tools.

**Why it is new.** This does not claim that scaling is unnecessary. It separates two questions often conflated in “small versus large” comparisons: whether the language model contains more general knowledge, and whether the complete local system can reliably use task-specific evidence. Unlike generic RAG studies, the proposed test holds the base model constant and measures the incremental value of retrieval, validation, and abstention under a fixed laptop CPU budget.

**Cheapest verification.** Use a CPU-runnable 3B–8B instruction model through `llama.cpp` or Ollama. Evaluate it on a public QA dataset whose answers can be checked automatically, such as Natural Questions, HotpotQA, or SQuAD. Create four conditions: model only, model plus retrieval, retrieval plus validation, and retrieval plus validation plus abstention. Measure exact match, unsupported-claim rate, latency, peak RAM, and abstention quality.

## Hypothesis 2: Explicit uncertainty routing will reduce catastrophic agent errors

**Statement.** A compact agent that estimates uncertainty before acting, asks one targeted clarification when confidence is low, and abstains when ambiguity remains will reduce incorrect tool calls and unsafe side effects compared with an agent using the same model and tools but always generating an action.

**Why it is new.** Much agent research focuses on maximizing task success, while this hypothesis treats selective non-action as an outcome. The novelty is a matched comparison in which model, tools, context, and prompts are held fixed, varying only the uncertainty-routing policy. It also distinguishes recoverable errors—such as a missing date—from unobservable errors that should trigger clarification or abstention.

**Cheapest verification.** Construct ambiguous instructions from public task templates by varying one missing slot, such as filename, account, target format, date range, or environment. Run a local model with deterministic simulated tools. Compare four policies: always act, retrieve then act, confidence-gated action, and confidence-gated clarification or abstention. Score wrong-action rate, unnecessary clarification rate, completion rate, and total cost. Randomly split task templates to prevent memorization.

## Hypothesis 3: Selective tool-schema loading will improve both efficiency and tool-selection accuracy

**Statement.** A small agent that retrieves only the schemas relevant to the current step will use fewer tokens and make fewer invalid tool calls than an agent given all tool definitions simultaneously, especially as the number of tools grows.

**Why it is new.** Tool-use studies often compare different model sizes or agent frameworks, making it difficult to isolate the value of schema selection. This hypothesis holds the compact model fixed and tests a controlled variable: the set and order of tool descriptions in the prompt. It also predicts that the benefit will be superlinear in tool count because irrelevant schemas create both context interference and selection ambiguity.

**Cheapest verification.** Use public or self-generated JSON schemas for 20–100 simple tools, each with strict parameter types and deterministic mock implementations. Create natural-language tasks requiring one to three tools. Compare full-schema prompting, keyword retrieval, embedding retrieval, and hierarchical routing. Measure valid-call rate, selected-tool accuracy, invalid arguments, prompt length, and CPU latency. Use a small local embedding model or BM25 to avoid requiring a GPU.

## Hypothesis 4: Typed intermediate representations will improve multi-step reliability more than longer free-form reasoning prompts

**Statement.** For multi-step tasks, forcing a small model to emit a typed plan and typed tool arguments, followed by deterministic state checks, will produce higher exact task success than allowing the same model to reason and act in a single free-form transcript.

**Why it is new.** The hypothesis is not simply “chain-of-thought helps” or “tool use helps.” It proposes that the principal benefit for small models is structural: replacing implicit state tracking in free text with externally validated fields. The distinctive prediction is that gains should be largest in long, stateful tasks and should persist when chain-of-thought token budgets are matched across conditions.

**Cheapest verification.** Generate multi-step tasks from simple deterministic environments, such as file organization, spreadsheet transformations, API workflows, and configuration tasks. Supply each task with a JSON schema for plans, arguments, and completion. Compare direct generation, unconstrained chain-of-thought, typed planning, and typed planning with rollback. Evaluate exact final-state success, invalid intermediate actions, recovery rate, token count, and runtime on CPU.

## Hypothesis 5: A local small-model agent can beat a frontier model on narrow auditable tasks, but not on open-ended general tasks

**Statement.** Under matched tool access and answer validators, a CPU-runnable 3B–8B model with retrieval and validation will match or exceed frontier-model performance on tasks with finite, local evidence and deterministic success criteria, while falling behind on open-ended tasks requiring broad knowledge or ambiguous judgment.

**Why it is new.** Rather than asking whether “small models beat modern LLMs” in the abstract, this hypothesis defines the boundary of the claim. The proposed contribution is a crossover prediction: local models become competitive when the task is sufficiently constrained, verifiable, and supplied with external evidence, even if their raw general capability is lower. It explicitly avoids the unsupported claim that parameter count alone determines end-to-end agent quality.

**Cheapest verification.** Select one public benchmark with deterministic answers and a second open-ended benchmark scored by human or learned judges. Run the local model with the same retrieval corpus, tools, prompts, and answer validators as the frontier-model condition. If frontier-model outputs cannot be obtained within the CPU-only constraint, use previously published results only as exploratory evidence and treat the matched comparison as a required follow-up rather than a confirmed result. Report success rate per watt or CPU-second, peak memory, unsupported claims, and calibration.

The strongest immediate research direction is therefore not a broad attempt to reproduce Claude- or GPT-level generality on a laptop. It is to determine the conditions under which a small model, when paired with retrieval, typed actions, validation, and uncertainty routing, becomes more reliable per unit of local compute than a much larger model.