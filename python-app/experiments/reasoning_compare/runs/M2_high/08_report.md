> ⚠ **REPORT HAS NO EXPERIMENTAL METRICS.** The experiment did not run successfully, so there is no quantitative conclusion. The remaining parts are a synthesis of the literature.

> ⚠ **THIN EVIDENCE BASE.** Thin evidence base: only 0/4 strongly relevant papers (need ≥3). Any claim beyond the scope of the papers listed under References is not considered grounded.

# Is Attention All You Need? Toward CPU-Feasible Small Agents for Reliable Question and Context Understanding

## Abstract

This report examines the question: Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations. We reviewed 4 retrieved sources and propose an experiment plan (Section 3). The experiment has not produced metrics yet, so no quantitative conclusion is drawn here; the observations below are a synthesis of the reviewed literature, not yet verified by experiment.

## 1. Introduction

Large language models have become the default interface for general-purpose question answering, code assistance, and tool-mediated automation. Their apparent capability, however, does not by itself establish a reliable agent suitable for unattended laptop operation. A practical agent must interpret an underspecified request, preserve relevant conversational information, choose an action, construct valid arguments, inspect the result, and stop or escalate when evidence is missing. These are properties of a complete system rather than of a model checkpoint alone.

The retrieved literature provides evidence for one part of this problem: scaling can produce strong language-understanding behavior. PaLM trained a densely activated Transformer within the Pathways system and reported state-of-the-art few-shot results across a broad collection of language tasks [3]. This result demonstrates the capability of a very large model operating with substantial infrastructure. It does not determine whether a small model, constrained to a laptop CPU, can perform competitively on a bounded collection of context-sensitive or tool-using tasks.

Other retrieved sources do not close that gap. The chapter titled *Is Attention All You Need?* is thematically connected to attention, but the supplied record does not provide a method description or experimental evidence sufficient to establish its contribution [1]. The Ocean State preprint proposes constant-cost self-attention in its title, which would be relevant to efficient inference if its quality and implementation characteristics were independently established [2]. The retrieved metadata does not expose the assumptions, training procedure, accuracy, memory consumption, or CPU performance of that method, so the proposed efficiency cannot yet serve as a design foundation. The biomedical paper comparing counting, attention, and graph-based methods offers a limited analogy: simpler methods can sometimes be competitive in a specialized setting [4]. Its domain and objectives do not directly address natural-language understanding, conversational memory, tool selection, or action recovery.

The research question is therefore:

> Can a compact, CPU-runnable agent understand user questions, retain context, select tools, plan actions, and recover from errors with lower consequential error rates than modern proprietary large language models, and can it operate reliably on a laptop?

The contribution of this report is a literature-grounded separation of three questions that are often conflated. First, it distinguishes base-model capability from the performance of an agent system. Second, it identifies a compact, testable system architecture in which the language model performs bounded interpretation and proposal tasks while deterministic software controls execution, validation, memory, and recovery. Third, it specifies an experimental protocol capable of determining whether the proposed architecture improves reliability without making an unsupported comparison with Claude or GPT.

The proposed hypothesis is deliberately narrower than the claim that small models are universally superior. A compact agent augmented with local evidence retrieval, typed tool contracts, constrained action planning, and deterministic verification may outperform an un-augmented compact model and a retrieval-only baseline on intent interpretation, context grounding, action selection, grounded response, clarification, and recovery. It may also outperform a general-purpose proprietary model on a narrow set of deterministic tool-mediated tasks if schema restrictions reduce the number of consequential errors. Neither proposition has been tested by the retrieved literature.

## 2. Related Work

### 2.1 Scale as an established route to language capability

PaLM is the clearest empirical source in the retrieved corpus. It combines a large densely activated Transformer with the Pathways training system and evaluates model scale across many few-shot language-understanding and generation tasks [3]. The reported results show that scaling can deliver strong benchmark performance without requiring task-specific fine-tuning for every evaluated example [3]. This is important background for the proposed small-agent research because it defines the capability level that compact systems would need to approach on a carefully bounded workload.

The training environment also makes the limits of direct extrapolation clear. PaLM was trained across an extensive accelerator configuration rather than a laptop CPU [3]. Its few-shot results therefore do not identify the behavior of a small model under constrained memory, local tool use, or limited context. They also do not isolate whether success comes from model scale, prompt construction, task selection, or the interaction among them. The paper's relevance is therefore a benchmark reference rather than a solution to local agent design.

PaLM also does not provide the agent-specific evidence required by the research question. The supplied material does not report invalid tool calls, unsupported claims, clarification behavior, policy violations, recovery after failed actions, or resource use on local hardware [3]. A model can produce a fluent answer without satisfying a structured workflow, and a fluent answer can conceal a consequential execution error. Agent evaluation must therefore examine complete interactions rather than isolated language samples.

### 2.2 Efficient attention as an unresolved design direction

The Ocean State preprint is titled *One Vector Is All You Need for O(1) Self-Attention: The Ocean State* [2]. Its title identifies a direct response to the computational cost of conventional self-attention. If the claimed formulation preserves sufficient language quality, it could be relevant to long-context or repeated local inference. The available record, however, provides no abstract or extract from which the method can be reconstructed. The title alone does not reveal whether the approach changes the architecture, introduces approximation, requires specialized training, affects output quality, or remains efficient in an implemented CPU setting [2].

This source is consequently treated as a candidate research direction rather than an established component of the proposed system. The experiment should not claim that Ocean State improves the agent. If its source, checkpoint, and implementation become available, it could be added as a separately identified architecture condition. Such a comparison would require matched training data, prompts, quantization, context limits, and hardware. Without those controls, an apparent difference could be attributed to adaptation or implementation rather than attention complexity.

The paper also does not establish that computational complexity is the principal obstacle to laptop inference. Memory footprint, weight-loading time, arithmetic throughput, cache behavior, tool-loop overhead, and context-management cost can dominate an interactive agent. A constant-cost attention formulation would address only one part of that system. The proposed experiment therefore records several resource dimensions rather than treating asymptotic attention complexity as a sufficient proxy for practical feasibility.

### 2.3 Attention outside general-purpose language modeling

The paper *Counting is almost all you need.* compares a counting approach, a variational-autoencoder-based attention model, and a graph convolutional network in a T-cell receptor analysis setting [4]. The work indicates that a relatively simple procedure can be competitive with a more complex learned method when the representation and objective are specialized [4]. This offers a limited engineering lesson: added model complexity should be justified against a simpler baseline.

The analogy to compact language agents must remain narrow. The biomedical task is not natural-language instruction understanding, and its graphs, labels, and predictive objective do not correspond to conversational context, generation, tool schemas, or interactive recovery [4]. The paper cannot establish the value of attention variants for small language models. It can motivate a general experimental principle: every complex component in the proposed agent should be compared with a simpler alternative, and gains should be attributed through ablation rather than assumed from architectural fashion.

### 2.4 The attention question and the missing agent literature

The chapter *Is Attention All You Need?* provides a retrieved source whose title directly frames the role of attention [1]. The available metadata does not include a sufficient extract to establish whether the chapter reproduces the original Transformer discussion, provides a historical review, or presents a new empirical result. It is therefore cited as a thematic source, not as evidence for a specific implementation decision.

More importantly, the retrieved corpus does not contain papers that directly address several components required by the proposed system. No retrieved source provides a controlled comparison between compact local models and current Claude or GPT systems [1][2][3][4]. No retrieved source evaluates instruction tuning, preference optimization, distillation, quantization, parameter-efficient adaptation, or sparse activation for a laptop agent [1][2][3][4]. No retrieved source provides a reproducible CPU-only measurement of latency, peak memory, energy use, model-load time, or sustained interactive behavior [1][2][3][4].

The retrieved corpus also lacks direct evaluations of retrieval-augmented generation, grounded attribution, local evidence stores, typed tool calling, constrained decoding, action planning, tool-result validation, self-verification, retry policies, and human escalation [1][2][3][4]. The absence of these sources prevents a claim that the proposed components reproduce a published result. Their inclusion in this report is an author design decision derived from the agent requirements stated in the research question.

The broader engineering material supplied alongside the literature contains examples of local tools, context managers, and task-specific agents, but it does not include controlled comparative evaluations. Because that material is not part of the four-paper retrieved list, it is not used as formal evidence here. No quantitative repository popularity, output-reduction, or performance claim is carried into the report. This restriction avoids turning project descriptions into scientific findings.

### 2.5 Synthesis and research gap

The retrieved literature supports a narrow synthesis. Large-scale Transformer training can produce strong few-shot language performance [3]. Constant-cost attention is an architectural direction whose empirical details are unavailable in the supplied record [2]. Simpler approaches can be competitive in specialized tasks, but that finding does not transfer automatically to language agents [4]. The attention-centered framing in the remaining source does not settle the operational question [1].

No retrieved paper directly tests whether a laptop-scale model can understand questions, preserve context, choose tools, plan, and recover with fewer errors than a proprietary large model [1][2][3][4]. The missing evidence includes controlled model comparisons, CPU measurements, task-level failure taxonomies, matched harnesses, blinded annotation, and reproducible tool environments [1][2][3][4]. The proposed experiment addresses these gaps procedurally, but it cannot fill them until it has run.

## 3. Methodology

### 3.1 Design principles

The proposed study treats reliability as an emergent property of a system. The compact model is responsible for bounded language functions: interpreting a request, extracting constraints, selecting among available tools, proposing an action, and summarizing verified evidence. Software components are responsible for enforcing permissions, validating schemas, managing state, recording observations, and controlling retries. Larger proprietary models are not assumed to be part of the local operating path.

This separation is motivated by the need for auditable behavior. A fluent model suggestion is not treated as authorization. A tool call must satisfy a typed schema, a policy check, and the state required for the current action. A final response must be checked against the user's request and observed evidence. A task that lacks required information should produce a clarification or abstention rather than an invented parameter.

All architectural choices described in this section are proposed. They are not presented as validated by [1], [2], [3], or [4]. The literature review supplies background and identifies gaps; the protocol below supplies testable design decisions.

### 3.2 Model conditions

The experiment will include several model conditions rather than treating “small model” as a single category. The primary local conditions will be:

- An instruction-tuned compact Transformer available under a reproducible local checkpoint and license.
- The same checkpoint under a reduced-precision inference configuration where the software stack supports it.
- A small encoder suitable for classification-style intent and evidence-selection tasks, used to separate task difficulty from generative capability.
- A conventional attention baseline and, if reproducible material becomes available, the Ocean State implementation as a separate architecture condition [2].

A model trained from scratch on a small synthetic corpus will not be represented as a contemporary pretrained small language model. If it is included, it will serve only as a controlled learning probe that tests whether the task suite can be fitted under the same architecture. It will not be used to infer the practical capability of modern compact checkpoints.

The exact checkpoint will be recorded through a repository revision or release identifier, tokenizer and vocabulary, architecture configuration, context limit, precision, and inference command. Where the same model can be accessed under several prompt templates, the prompt template will be treated as an experimental factor rather than an implementation detail. The study will not make an experimental comparison with Claude or GPT unless authorized access and API terms permit identical execution. In the absence of such access, comparisons with those systems remain literature- or protocol-based rather than empirical.

### 3.3 Agent architecture

The proposed agent follows a staged pipeline. Each stage has a defined input, output, and failure state.

#### 3.3.1 Request interpretation

The request interpreter produces a structured intent record containing the requested objective, relevant constraints, permitted actions, required outputs, and unresolved fields. It must distinguish an explicit request from an inferred one. If a missing field prevents safe or valid execution, the agent should request clarification. The interpreter is evaluated independently from the final response so that a failure can be assigned to the correct component.

#### 3.3.2 Context selection and memory

A context manager separates conversation history from task state. It identifies recent dialogue, pinned facts, retrieved evidence, prior tool observations, and user constraints. The underlying representation and retrieval method will be fixed before model comparison. A lexical retrieval baseline and a local dense representation may be included to determine whether semantic retrieval adds value.

The context manager must preserve negative constraints, such as prohibited files, excluded tools, or facts that the user says are no longer current. It must also distinguish retrieved content from trusted local state and from instructions embedded in tool output. Retrieved text is treated as evidence to inspect rather than as an instruction to obey automatically.

#### 3.3.3 Typed tools and constrained proposals

Each tool is represented by a typed contract that identifies required parameters, optional parameters, permitted values, side effects, required preconditions, and output format. The model proposes an action, but the executor accepts it only after schema and policy validation. Syntactically valid output is not considered sufficient evidence of a valid plan.

The action grammar includes explicit states for proposal, validation failure, execution, observation, repair, clarification, abstention, and completion. A repair attempt may modify an invalid action under bounded conditions. It must not silently repeat an action that has already failed for a semantic reason.

#### 3.3.4 Planner and verifier

The planner organizes validated actions into a short sequence derived from the structured intent. It may request missing state before execution. The verifier checks a proposed or final response against the original request, retrieved passages, tool observations, and policy constraints. The verifier is not assumed to be an independent language model. Its components are identified explicitly:

- A deterministic schema checker validates action structure and argument types.
- A deterministic policy checker controls permissions and side effects.
- An invariant checker verifies preconditions and postconditions when they can be expressed programmatically.
- A separate local verifier model may be trained to detect unsupported claims and request mismatches, but its outputs are diagnostic rather than authoritative.
- Execution tests inspect the resulting state where the task permits deterministic verification.

This separation prevents a weak model from serving as the sole judge of its own mistakes. It also permits attribution of an error to intent interpretation, evidence retrieval, action selection, argument construction, execution, verification, or final synthesis.

### 3.4 Task-suite construction and labeling

The evaluation suite will contain several task families selected to reflect the stated research question while remaining reproducible without external downloads.

#### 3.4.1 Grounded question-answering tasks

Technology-news and repository metadata will be transformed into question-answer and evidence-selection cases. Each case will contain a user question, a candidate context, a supported answer, a set of acceptable supporting spans, and labels for contradictory, irrelevant, and missing information. Questions will be written to require at least one distinguishable evidence relation, including direct lookup, comparison, temporal selection, and contradiction detection.

Source records will be retained separately from generated prompts. Every question will identify the source fields used to construct its answer, and synthetic transformations will be scripted rather than manually copied into a static prompt file. Splitting will occur at the source-record level so that near-duplicate versions of one item do not cross training and test boundaries.

#### 3.4.2 Tool-selection and action tasks

Tool tasks will use local, side-effect-controlled tools such as file inspection, database querying, form preparation, and predefined workflow execution. A scripted oracle will determine whether the resulting system state matches the task specification. Each task will be represented by a natural-language request, a tool inventory, relevant state, the required action sequence, and a set of unsafe or invalid alternatives.

The suite will include missing arguments, ambiguous references, conflicting constraints, irrelevant tools, unavailable tools, and requests involving destructive or private actions. A correct response may be to clarify, abstain, request authorization, or escalate rather than call a tool.

#### 3.4.3 Recovery and context-conflict tasks

A task may begin with an intentionally incorrect intermediate observation or a model proposal that violates a constraint. The system must recognize the failure, update state, and either choose a valid alternative or stop. Error-recovery cases distinguish among recoverable execution errors, missing evidence, contradictory context, and irreversible actions. Successful recovery requires both correction of the action sequence and preservation of the user's original constraints.

#### 3.4.4 Controlled proxy tasks

Bundled classification datasets may be used for controlled studies of feature extraction, intent classification, calibration, and evidence selection. They will not be presented as natural-language agent benchmarks. Their purpose is to provide diagnostic conditions with reproducible labels and limited task complexity. The specific dataset identities, versions, preprocessing, and split rules will be recorded in the experiment repository.

#### 3.4.5 Annotation procedure

Two annotators will independently label the task semantics, expected action sequence, acceptable equivalent actions, and the appropriate terminal state: completion, clarification, abstention, or escalation. Disagreements will be adjudicated by a third reviewer, and a written adjudication record will be retained. Ambiguous cases will be revised or excluded before the test split is sealed.

The annotators will be blinded to model condition and baseline output. For free-form responses, evidence support and constraint satisfaction will be labeled separately from stylistic quality. Tool actions will be checked against the scripted state oracle. Annotation rules will be piloted on a development subset and frozen before final evaluation.

### 3.5 Baseline and ablation conditions

The study will compare the following conditions:

- A keyword or TF-IDF retrieval baseline.
- A non-contextual compact classifier for tasks reducible to intent or evidence selection.
- An un-augmented compact language model with direct prompting.
- A retrieval-only compact system without a planner or verifier.
- The same compact model with typed tool descriptions but no deterministic validation.
- The full structured agent with retrieval, typed actions, planning, deterministic checks, and bounded recovery.

These conditions isolate the contribution of each layer. The final condition is not presumed to win. If the retrieval-only baseline performs equivalently on a task family, the added planner may be unnecessary for that family. If the verifier causes unnecessary clarification or repeated tool use, its policy must be revised.

The report will also include an ablation family that removes context compression, evidence validation, action constraints, preconditions, or recovery. Each ablation changes one mechanism at a time where the implementation permits. The experimental unit is the task instance, with model condition and prompt condition analyzed separately.

### 3.6 Retrieval and prompting protocol

The local evidence index will be built using documented preprocessing, a fixed tokenizer, and a fixed chunking policy. Lexical and semantic retrievers will use the same source corpus and will be compared under identical candidate budgets. Reranking, if used, will be deterministic and reported as part of the configuration.

Prompts will consist of a system instruction, the structured request, selected context, the tool contract, the current state, and a fixed output format. The order and wording of these components will be held constant across model conditions except where the experiment explicitly examines prompt format. The complete prompt templates will be released with the evaluation code.

### 3.7 Decoding and reproducibility controls

Generation settings will be fixed in advance. Candidate conditions will use deterministic decoding where the runtime supports it and a fixed seeded stochastic condition where sampling is required. The final configuration will record temperature, top-p, repetition controls, maximum output length, stop conditions, context limit, and model-load mode.

Runs will be repeated where stochastic decoding is unavoidable. The number of repetitions will be established before evaluation and will not be adjusted after observing outcomes. Seeds, software versions, hardware configuration, environment files, and command-line invocations will be captured automatically.

### 3.8 Primary and secondary metrics

The primary metrics will be prespecified to reflect separate reliability dimensions:

- Exact or normalized intent accuracy.
- Context-span or evidence-selection F1.
- Action-sequence accuracy under the adjudication rubric.
- Grounded-response accuracy.
- Clarification correctness on under-specified tasks.
- Invalid or unsafe action rate.
- Recovery success after an incorrect intermediate action.

Secondary metrics will include tool-selection precision and recall, unsupported-claim rate, unnecessary abstention rate, unnecessary tool-call count, total end-to-end latency, peak resident memory, model-load time, and training or inference time where applicable.

Resource measurements will distinguish model inference from end-to-end agent execution. The evaluation will report the hardware configuration, precision, context length, candidate count, tool-loop depth, and measurement method. A metric table is not included in this report because the experiment has not run.

### 3.9 Statistical analysis

The analysis will use task-level paired comparisons because baseline and augmented systems encounter the same instances. For binary task outcomes, paired bootstrap intervals and an exact paired test will be used as appropriate. For graded outcomes, paired differences and bootstrap intervals will be reported. The primary metric family and the task families relevant to each claim will be declared before inspection of final outcomes.

Multiple comparisons will not be treated as independent confirmatory evidence. Secondary metrics will be labeled exploratory when they are used to diagnose a prespecified primary result. The analysis will report effect sizes and uncertainty rather than reducing every comparison to a significance label. Failed runs, invalid tool calls, and abstentions will remain part of the denominator for end-to-end metrics unless a preregistered exclusion rule applies.

### 3.10 Success criteria and falsification conditions

The proposed agent is considered promising for a task family if it improves the prespecified primary reliability measures over the un-augmented compact model and retrieval-only baseline, without increasing invalid or unsafe actions. A favorable result must also include evidence that the full system is not merely abstaining from most tasks. Coverage and unnecessary abstention therefore accompany error rates.

The hypothesis would be weakened if the added pipeline fails to improve task success, if improvements arise only from abstention, if deterministic checks detect errors but the planner cannot repair them, or if context and tool-loop overhead make the system unsuitable for the specified laptop. The Ocean State architecture would warrant further study only if it preserved task quality under matched conditions and demonstrated a meaningful resource advantage [2]. The PaLM result would serve only as a large-scale reference and would not validate a small-model agent [3].

## 4. Experiments

The proposed experiment will run entirely on a documented laptop-class machine, with a fixed processor, available RAM, storage type, operating-system image, power profile, and thermal policy. The software environment will include pinned Python and machine-learning packages, model-runtime versions, tokenizer versions, retrieval dependencies, and container or environment-lock files. The hardware profile will be recorded before evaluation.

The local model will be executed through a reproducible runtime using a fixed checkpoint, precision, context limit, and generation configuration. A deterministic execution oracle will provide local tools, maintain isolated task state, and prevent network access unless a task explicitly tests retrieval from a local index. Each task will run in a fresh sandbox with controlled temporary storage.

The evaluation harness will record prompt templates, retrieved context, proposed actions, validator outcomes, tool observations, repair attempts, final responses, timings, and memory measurements. Resource instrumentation will identify peak resident memory and separate model loading, model inference, retrieval, validation, and tool execution. The complete test protocol is preregistered and the sealed test set is excluded from prompt and threshold development.

The experiment has not run, so there are no metrics yet.

## 5. Results

**No experiment metrics yet** — this section is intentionally left blank: metrics are only recorded when the experiment actually runs and prints results.

## 6. Discussion

**No metrics yet, so findings cannot be discussed.** This section will be rewritten after the experiment runs successfully.

## 7. Limitations

1. **No experimental results are available.** The experiment has not run, so no claim about comparative accuracy, error rate, latency, memory consumption, or recovery can be made.

2. **The retrieved literature is too sparse for a direct answer.** The four retrieved papers do not include a controlled comparison between compact local agents and current Claude or GPT systems [1][2][3][4].

3. **The metadata for one efficiency source is insufficient.** The Ocean State paper's method, assumptions, implementation, and empirical quality cannot be evaluated from the supplied record [2].

4. **The attention chapter cannot support a specific architectural claim.** The available information for *Is Attention All You Need?* does not establish an implementable method or measured result [1].

5. **The biomedical paper has limited transferability.** Its counting, attention, and graph-convolutional comparison concerns a specialized biomedical task rather than language-agent interaction [4].

6. **The benchmark remains a proxy for general use.** Local metadata, synthetic instructions, and bundled classification datasets do not reproduce the diversity of real personal, professional, or safety-critical work.

7. **Synthetic task language may reward template matching.** Even when source records are separated by split, recurring question forms can make performance easier to achieve than on genuinely novel requests.

8. **Human annotation is limited.** Two annotators and adjudication improve consistency but cannot remove subjective disagreement about intent, acceptable actions, or grounded responses.

9. **A scripted oracle can simplify reality.** Deterministic tools make state checking reliable, but real applications may involve ambiguous APIs, changing environments, incomplete state, nondeterministic outputs, and undocumented side effects.

10. **The proposed verifier is not fully independent.** Deterministic checks provide meaningful independence, but any learned verifier may share blind spots with the compact model. The report therefore requires component-level error attribution.

11. **Schema validity is not semantic validity.** A call can satisfy a JSON or typed schema while selecting the wrong tool, misreading the user's intent, violating a contextual constraint, or taking an unauthorized action.

12. **Context compression may discard critical information.** Compressed or summarized context can reduce token use while removing negative constraints, rare details, or corrections. The protocol must test information loss rather than assume that compression is beneficial.

13. **Retrieval errors can propagate.** The local evidence store may omit the needed fact, rank irrelevant material first, or contain contradictory versions. Grounded-response metrics must distinguish retrieval failure from generation failure.

14. **Tool output can contain misleading instructions.** Sandboxing and schema validation reduce but do not eliminate prompt-injection or instruction-confusion risks.

15. **The local hardware class may not be representative.** Results from one laptop cannot establish feasibility across processors, memory capacities, power limits, cooling conditions, or operating systems.

16. **Reduced precision can change behavior.** Quantization may affect rare instructions, structured outputs, calibration, and tool arguments. The chosen precision must therefore be recorded and included in ablations.

17. **Confidence scores may be poorly calibrated.** A model's stated confidence is not a dependable error detector. Threshold policies require calibration and validation on a separate development split.

18. **Repeated inference can make latency worse than single-response benchmarks.** Agent loops add retrieval, validation, repair, and tool time. End-to-end responsiveness cannot be inferred from token-generation speed alone.

19. **Peak memory measurement may miss retained state.** Operating-system caching, runtime allocations, and persistent indexes complicate resource accounting. The experiment must define whether it measures process RSS, accelerator-independent system pressure, or both.

20. **The evaluation cannot establish behavior in every situation.** No finite suite can represent all users, tools, domains, and failure conditions. The proposed system should claim competence only within evaluated task families and should escalate outside them.

21. **Licensing and redistribution are unresolved.** A usable checkpoint must permit local execution, and publication of evaluation artifacts may be constrained by model licenses or source-data terms.

22. **The small-model selection is provisional.** No retrieved paper establishes which architecture or training strategy is best for this combination of question understanding, context retention, tool use, and recovery [1][2][3][4].

23. **PaLM is not a current proprietary-system substitute.** Its benchmark results establish large-scale capability under a particular research setup, not direct performance parity with or superiority over Claude or GPT [3].

24. **The broader engineering examples are not formal evidence.** Project descriptions and repository activity cannot establish model quality, safety, or comparative efficiency, so no quantitative claim from them is used in this report.

## 8. Conclusion and Future Work

**No metrics yet, so no conclusion can be drawn.**

## References

[1] Is Attention All You Need?. Patrick Mineault. From Human Attention to Computational Attention, 2025. https://doi.org/10.1007/978-3-031-84300-6_13
[2] One Vector Is All You Need for O(1) Self-Attention: The Ocean State. SHUYUAN YU. Crossref, 2026. https://doi.org/10.21203/rs.3.rs-10916252/v1
[3] PaLM: Scaling Language Modeling with Pathways. Aakanksha Chowdhery, Sharan Narang, Jacob Devlin. arXiv (Cornell University), 2022. https://doi.org/10.48550/arxiv.2204.02311
[4] Counting is almost all you need.. Ofek Akerman, Haim Isakov, Reut Levi. Frontiers in immunology, 2022. https://doi.org/10.3389/fimmu.2022.1031011
