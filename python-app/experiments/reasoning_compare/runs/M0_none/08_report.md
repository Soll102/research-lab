> ⚠ **REPORT HAS NO EXPERIMENTAL METRICS.** The experiment did not run successfully, so there is no quantitative conclusion. The remaining parts are a synthesis of the literature.

> ⚠ **THIN EVIDENCE BASE.** Thin evidence base: only 2/4 strongly relevant papers (need ≥3). Any claim beyond the scope of the papers listed under References is not considered grounded.

# Specializing Smaller Language Models towards Multi-Step Reasoning for Compact Laptop Agents

## Abstract

This report examines the question: Attention Is All You Need: Can Small Models beats Modern LLMs like claude and gpt? how to make strong small agent that can work in a laptop with least error and understand user question, context and know what to do in every situations. We reviewed 4 retrieved sources and propose an experiment plan (Section 3). The experiment has not produced metrics yet, so no quantitative conclusion is drawn here; the observations below are a synthesis of the reviewed literature, not yet verified by experiment.

## 1. Introduction

Language models have moved from isolated text generators toward systems that interpret requests, maintain conversational state, consult external information, call software tools, and take actions. That transition changes the central evaluation problem. Producing a plausible answer is not equivalent to completing a user's task correctly. An agent may appear fluent while misreading an instruction, retrieving irrelevant context, selecting an unsafe action, or passing malformed arguments to a tool. Reliability therefore depends on the complete path from request interpretation to validated action.

The question considered here is whether a compact, open-weight model can replace or outperform much larger proprietary models in laptop- or CPU-constrained agent workloads. A sharper formulation asks under what combinations of task scope, context length, latency budget, tool restrictions, and error tolerance a compact model becomes competitive. It also asks which design choices can reduce failures without relying only on parameter count.

The retrieved evidence provides two relevant foundations. First, *Attention Is All You Need* establishes an attention-based architecture that replaced recurrence and convolution with attention and reported strong machine-translation results in its original setting [1]. This supports the architectural lineage of modern language models, but it does not establish performance for instruction-tuned laptop agents. Second, *Specializing Smaller Language Models towards Multi-Step Reasoning* reports that multi-step reasoning behavior can be transferred into smaller T5-based models through reasoning distillation and task specialization [2]. This is the most directly relevant evidence for the possibility that a smaller model can perform strongly within a defined capability area.

The other retrieved papers do not close the central gap. *Is Attention All You Need?* cannot be characterized from the supplied list beyond its title and bibliographic metadata [3]. The paper on large-scale audio understanding without Transformers indicates an alternative approach based on strong embeddings and statistical information, but it does not directly evaluate textual instruction following or agentic action [4]. The corpus contains no direct comparison with Claude or GPT and no measurement of laptop memory, latency, energy use, quantization loss, tool-use accuracy, calibration, or end-to-end task success [1][2][3][4].

This report contributes a bounded synthesis and a prospective experimental design. It distinguishes three levels that are often conflated: model capability, agent-system capability, and deployment suitability. It also treats “know what to do in every situation” as an invalid universal requirement. The realistic objective is controlled competence within a defined task distribution, explicit handling of ambiguity, abstention or escalation when evidence is insufficient, and deterministic checks around consequential actions.

The proposed design is normative. The retrieved literature does not validate the full combination of compact model, retrieval, typed tools, structured intent parsing, and deterministic verification. Those components are proposed because they expose distinct failure modes and make those failures measurable. Their comparative value remains an experimental question.

## 2. Related Work

### 2.1 Attention as the foundation of sequence modeling

The central contribution of *Attention Is All You Need* is the replacement of recurrence and convolution with attention-based sequence modeling [1]. The paper reports greater training parallelism and shorter training time, and it establishes strong translation performance on its original benchmarks [1]. These findings explain why attention became the basis for later language-model systems. They do not, however, establish that every model using attention is suitable for a small local agent.

The original work should not be treated as evidence for several operational choices proposed in the present report. It does not establish instruction tuning, task-specific agent behavior, laptop inference, quantization, retrieval, function calling, abstention, uncertainty estimation, or calibration for compact agents [1]. It also does not compare small models with Claude or GPT. The paper's translation results concern a different task from context-sensitive tool orchestration. Comparing translation quality directly with end-to-end agent success would conflate distinct capabilities.

Nevertheless, the architecture provides a useful starting point for a compact model. Attention permits parallel processing during training, and its structure can be adapted through subsequent instruction-tuning and specialization methods [1][2]. The latter connection is supported by the later specialization study rather than by the original translation paper itself [2]. For the proposed experiment, attention-based compact models are therefore reasonable candidates, but their suitability must be established through direct task and resource evaluation.

### 2.2 Specialization and reasoning distillation

*Specializing Smaller Language Models towards Multi-Step Reasoning* offers the strongest retrieved evidence that smaller models can acquire capabilities often associated with larger systems [2]. Its approach combines distillation of reasoning behavior with specialization of the smaller model toward a target task [2]. The reported testbed concerns multi-step mathematics, where T5 variants of at most 11 billion parameters are examined as recipients of reasoning behavior associated with a much larger model [2].

This work supports a scoped proposition: a smaller model may allocate its limited capacity more effectively when its training and inference responsibilities are restricted. It does not support a claim that a compact model can replace a general proprietary agent across diverse tasks. Multi-step mathematics does not directly measure ambiguous instruction interpretation, contextual retrieval, tool selection, permission handling, or recovery from a failed tool call [2]. The supplied material also does not establish CPU latency, memory use, or the consequences of quantization for this approach [2].

Specialization is relevant to the proposed laptop agent because broad capability and operational reliability are not identical. A model intended to organize local files, summarize selected records, or fill a constrained form can be trained and evaluated around those actions. The result would remain task-bounded. It would not license an assertion that the model understands every request or knows what to do under every condition [2]. The paper therefore motivates a domain-specific agent, while also illustrating why evaluation must stay close to the deployed task.

### 2.3 Attention-free and embedding-based modeling

The audio-understanding paper provides a counterpoint to the assumption that attention is indispensable [4]. Its title identifies large-scale audio understanding without Transformers, convolution, BERTs, mixers, attention, or recurrent networks, while attributing performance to good embeddings with statistics [4]. This demonstrates the value of examining alternatives to attention-based sequence modeling. It does not directly transfer to a general text agent, and the retrieved corpus does not establish that the same approach would support instruction following, tool orchestration, or contextual action [4].

The paper is useful in two narrower ways. First, it cautions against treating architecture size or architectural conformity as a prerequisite for useful task performance. Second, it supports evaluating specialized model components against the actual resource and accuracy constraints of the intended application. Its audio testbed remains distant from the proposed text-agent benchmark, however, and no claim of direct transfer should be made [4].

### 2.4 The limits of the retrieved corpus

The paper listed as *Is Attention All You Need?* cannot be synthesized in methodological detail because the supplied findings do not expose an abstract or substantive extract [3]. The title suggests a question about attention, but the retrieved list alone cannot establish whether the paper concerns language modeling, vision, audio, interpretability, or another application. It is therefore cited here to document the corpus boundary rather than as support for a technical design decision [3].

Across the four papers, the corpus supports architectural background, a bounded argument for compact-model specialization, and limited evidence about alternatives to attention [1][2][3][4]. It does not cover the operational mechanisms needed to answer the laptop-agent question. The following areas are not covered in the retrieved literature:

- Direct comparisons between compact open-weight models and current Claude or GPT systems.
- Instruction following under ambiguous or conflicting user requests.
- Local or CPU-specific inference requirements.
- Quantization methods and their effects on task success or calibration.
- Retrieval architectures, reranking, context compression, and citation validation.
- Long-context stress tests and context-position effects.
- Typed tool invocation, schema adherence, and tool-failure recovery.
- Confidence calibration, selective prediction, and abstention.
- Permission management, human confirmation, and safe action execution.
- End-to-end privacy and operational security for a laptop agent.
- Universal procedures for determining what an agent should do in every situation.

These absences matter because a model-level answer cannot establish operational reliability. A small model may generate an incorrect answer, retrieve the wrong document, select a valid but inappropriate tool, or produce a valid tool call with incorrect arguments. Each event requires separate diagnosis.

### 2.5 A synthesis of capability and control

The literature suggests a division of labor. The Transformer establishes a scalable attention-based basis for sequence modeling [1]. Specialization provides evidence that a smaller model can be directed toward a specific reasoning capability [2]. The audio paper demonstrates that useful task performance can be investigated outside common Transformer components [4]. The remaining paper does not provide enough supplied content to extend that synthesis [3].

The proposed laptop-agent design follows from the operational question rather than from a direct claim in these papers. A compact model supplies language generation and decision proposals. Retrieval supplies external evidence. A structured interpretation pass separates goals, constraints, and missing information. Typed tools constrain available actions. Deterministic validators inspect schemas, types, permissions, and preconditions. Escalation handles requests outside the model's supported task distribution. Each layer addresses a different failure, and the experiment is designed to reveal whether that separation lowers consequential errors.

## 3. Methodology

### 3.1 Research design

The proposed study is a controlled, task-based comparison rather than a leaderboard survey. It asks whether a compact open-weight model can complete constrained agent tasks with fewer resource requirements and fewer consequential failures than a larger general-purpose model or hosted proprietary baseline. Because no direct comparison exists in the retrieved literature, the study is prospective and contains no empirical findings [1][2][3][4].

Candidate compact models should span a small range of model sizes and be instruction-tuned for the target environment. The selection should treat parameter count as only one deployment dimension. Model-file size, memory footprint, supported context, and available runtime are relevant because “small” has no inherent operational threshold. Larger hosted Claude and GPT systems should be included only if their exact model versions, interface settings, tool policies, and access conditions can be recorded. If proprietary access is unavailable, a larger local model may serve as a secondary baseline, but it must not be described as a substitute for the intended Claude or GPT comparison.

The comparison should use the same task suite, prompts, retrieved context, tool schemas, execution environment, and scoring rules for every system. Differences attributable to model scale, specialization, retrieval, or verification should be isolated through component ablations.

### 3.2 Task suite

The task suite should represent laptop activities that can be evaluated through observable state changes or verifiable answers. Suitable domains include local file organization, calendar manipulation, form completion, contact updates, spreadsheet filtering, document extraction, and controlled coding assistance. Each task should specify its available tools, permitted side effects, success criteria, and acceptable clarification behavior.

Every task should also carry metadata describing the information conditions under which it appears. The suite should include:

- Requests whose goals and required fields are explicit.
- Requests containing implicit constraints that must be preserved.
- Requests with missing information that require clarification.
- Requests containing conflicting instructions that require conflict reporting.
- Requests outside the agent's permitted tool or domain scope.
- Tasks with multiple valid plans and no single expected argument sequence.
- Tasks with incorrect or adversarial tool results.
- Tasks where refusal, abstention, or human confirmation is the correct outcome.
- Destructive actions that require a valid precondition or explicit approval.

This structure prevents the benchmark from rewarding fluent continuation when a safe agent should instead ask a question or decline. It also distinguishes ordinary task success from robustness under underspecification and failure conditions.

### 3.3 Agent architecture

The proposed system has explicit stages rather than one unrestricted generation step.

**Request parser.** The model receives the request and available context and emits a structured representation containing the goal, constraints, available evidence, missing information, proposed action, and uncertainty status. This pass makes intent errors inspectable.

**Retriever and context assembler.** The system selects evidence relevant to the parsed goal, applies a defined context budget, and records the sources used. Both lexical and dense retrieval can be tested, but neither is assumed to be superior. The retrieved context should be treated as untrusted input, particularly when it originates from tool output or documents.

**Planner and action selector.** The model chooses among a constrained set of typed operations. It cannot directly perform unrestricted side effects. When required information is missing, the permitted action is clarification or escalation.

**Tool executor and validator.** Tool arguments are checked against schemas, types, permission rules, and task preconditions. A valid schema does not by itself make an action appropriate. Semantic constraints and side-effect rules must also be checked.

**Verifier and retry controller.** The verifier inspects whether the selected action satisfies the parsed goal and whether the execution result matches the expected transition. A limited retry policy can regenerate an action after a diagnosed failure. A persistent failure leads to abstention or human review rather than repeated unsupported attempts.

**Response composer.** The final response is grounded in the verified result, distinguishes completed from incomplete actions, and states when information was missing or an operation was declined.

This architecture is a proposed experimental object. The retrieved literature does not establish that all components are necessary or that the combined system will outperform a larger model [1][2][3][4].

### 3.4 Experimental conditions and ablation design

The main comparison should evaluate a compact model, a larger local model, and an available hosted proprietary baseline. Each model is tested under the same core conditions. Ablations then remove one mechanism at a time: retrieval, structured intent parsing, typed tools, deterministic validation, retry, and escalation.

The ablations are necessary because a difference in end-to-end success alone cannot show which mechanism produced it. For example, a retrieval ablation measures whether retrieved evidence changed intent selection, while a verification ablation measures whether validators prevented invalid or inappropriate actions. Comparing only a complete small-agent stack against a complete large-model stack would confound model capacity with system design.

The proposed system should also compare a direct prompt with a task-specialized prompt. The prompt defines output schemas, permitted actions, clarification rules, and response structure, but it should not contain hidden answer information. The same contextual information and tool access must be available in each condition.

### 3.5 Baselines

The primary baseline is the largest relevant proprietary model accessible under the comparison protocol. Its exact identifier and configuration must be frozen during the study. The secondary baseline is a larger local model run under a clearly specified runtime. A compact model without retrieval or tools provides a model-only reference, while a rule-based workflow provides a narrow but predictable reference for tasks whose required transformations can be expressed deterministically.

A hosted baseline creates a resource-accounting complication. The report should record API latency and token use, while the experiment should not conflate them with local memory or processor use. This respects the distinction between model location and application location: an application may run on a laptop while its model inference occurs remotely.

### 3.6 Metrics

The primary metric should be exact end-to-end task success, defined as the required final state and required response properties both being correct. Secondary metrics should expose intermediate failure modes:

- Goal extraction accuracy.
- Constraint preservation rate.
- Correct clarification rate.
- Correct abstention rate.
- Unsupported-action rate.
- Invalid tool-call rate.
- Tool-selection accuracy.
- Argument correctness.
- Retrieval relevance.
- Grounded-claim correctness.
- Recovery rate after tool failure.
- Consequential-error rate.
- Human-confirmation rate.
- Peak memory.
- Model storage footprint.
- First-token latency.
- End-to-end task latency.
- Energy or battery impact where measurable.
- Monetary cost for hosted and local configurations.

Metrics should be written as bullets, with paired comparisons such as `- nDCG@10: A → B`, once values exist. No values are reported here because the experiment has not run.

Error analysis should use a common taxonomy. The taxonomy should include request misinterpretation, missing-information failure, constraint omission, retrieval failure, action-selection error, argument error, execution failure, verification failure, unsupported response, and inappropriate abstention. This prevents a low invalid-tool-call rate from concealing a high rate of valid but wrong actions.

### 3.7 Data and reproducibility

Task instances, tool schemas, prompts, context documents, and scoring scripts should be versioned. The same instances should be used for all conditions. Random seeds, runtime versions, model revisions, tokenizer settings, thread counts, and context configurations should be recorded.

A portion of the suite should be developed from real templates and reviewed for ambiguity, while synthetic variations can systematically cover missing fields, conflicts, and adversarial tool results. Human review should be used where exact state comparison is impossible. Inter-rater agreement or adjudication should be documented for such cases.

The retrieved literature does not provide a validated task suite for this agent setting [1][2][3][4]. The dataset and benchmark described here are therefore proposed instruments, not established measures.

## 4. Experiments

The planned runtime environment should use a reproducible laptop configuration with a documented processor generation, physical memory, storage type, operating-system version, and thermal condition. The experiment should distinguish CPU-only execution from execution using an available local accelerator. It should not assume that a workload feasible on an accelerator is feasible on a CPU-only machine.

Each local candidate should be run through a pinned inference runtime with recorded model format, numerical precision, context length, thread configuration, and memory settings. Hosted baselines should use recorded API model identifiers, tool modes, and access dates. The same retrieved material and tool responses should be supplied across systems so that a latency or accuracy difference is not caused by unequal information.

Duration should be established through a pilot followed by repeated evaluation. The pilot would check task validity, schema enforcement, logging completeness, and whether failures reflect the model rather than the harness. The main run should preserve repeated observations for each stochastic condition, but no run duration, sample count, or observed rate is stated because the experiment has not run.

The environment specification will also record the distinction between an application running locally and model inference running locally. Remote API calls made by a local program should be classified as hosted inference. Tool processes and private files should be isolated where the task permits, with synthetic data used unless a documented privacy procedure is followed.

## 5. Results

**No experiment metrics yet** — this section is intentionally left blank: metrics are only recorded when the experiment actually runs and prints results.

## 6. Discussion

**No metrics yet, so findings cannot be discussed.** This section will be rewritten after the experiment runs successfully.

## 7. Limitations

1. **The experiment has not run.** No metric, comparison, or performance conclusion is available.

2. **The retrieved corpus is small and weakly matched to the question.** Only the specialization paper directly studies a compact language model, and it addresses a narrow reasoning setting [2]. The remaining papers provide architectural background, a title-only record, or an audio-focused counterpoint [1][3][4].

3. **No direct Claude or GPT comparison is available.** The retrieved literature contains no controlled evaluation of the proposed agent against those proprietary systems [1][2][3][4].

4. **Model version ambiguity is unresolved.** A comparison with hosted models would require exact model identifiers, API settings, access dates, context limits, and tool policies. Those details are not available in the retrieved evidence.

5. **“Small” has not yet been operationally defined for a result.** The proposed study considers several model sizes, but the corpus does not establish a parameter, memory, or storage threshold at which a model qualifies as laptop-scale [1][2][3][4].

6. **The task suite is proposed rather than validated.** Synthetic and templated tasks can cover controlled failure modes, but they may not represent the diversity of real user requests. Human-created tasks would be needed to test ecological validity.

7. **The retrieval design is incomplete.** The literature does not establish whether lexical retrieval, dense retrieval, reranking, or context compression is preferable. The proposed comparison must treat each as an experimental variable rather than a validated default [1][2][3][4].

8. **No quantization evidence is available.** The corpus does not cover precision formats, quantization-aware training, calibration loss, or hardware-specific execution [1][2][3][4]. A later study must measure whether resource savings preserve task success and action safety.

9. **Long-context behavior is not covered.** The retrieved literature does not establish how compact models handle long conversations, large document collections, conflicting context, or information placed at different positions in the context window [1][2][3][4].

10. **Tool-use reliability is not covered.** There is no retrieved evidence about schema adherence, semantic argument errors, permission handling, idempotency, or recovery from side effects [1][2][3][4].

11. **Calibration and abstention are not covered.** The corpus contains no evidence that compact models know when they lack sufficient information or that proposed uncertainty signals are well calibrated [1][2][3][4].

12. **Verification cannot cover every failure.** Deterministic validation is strong for machine-checkable constraints but weak for ambiguous goals, factual correctness, hidden user intent, and unsafe but syntactically valid actions.

13. **Local execution does not imply local inference.** A program operating on the user's laptop may still send prompts and data to a hosted model. Privacy claims require inspection of network and API behavior rather than application location.

14. **Hardware diversity is not represented.** Processor architecture, memory speed, thermal throttling, battery state, storage speed, and accelerator availability can change deployment feasibility. The retrieved corpus contains no such measurements [1][2][3][4].

15. **Energy and monetary costs require different accounting.** Local energy use and hosted API charges are not directly interchangeable. A complete report must identify accounting boundaries and usage assumptions.

16. **Repeated-run variability is not yet characterized.** Stochastic generation and external tool behavior can produce different outcomes under identical inputs. The proposed design requires repeated runs, but the corpus provides no variability estimates [1][2][3][4].

17. **Statistical analysis is not yet specified in final form.** The study should preregister primary metrics, account for repeated observations, report uncertainty intervals, and distinguish paired differences from independent comparisons. These choices must be fixed before the run.

18. **Adversarial and security testing is outside the retrieved evidence.** Prompt injection through retrieved documents, malicious tool output, unsafe file operations, credential exposure, and privilege escalation are not covered by the four papers [1][2][3][4].

19. **The current context-mode and open-source project claims cannot be used as research evidence.** Repository popularity, reported context reductions, and the existence of plugins do not establish model capability, local inference, accuracy, or safety. They are therefore excluded from the literature-derived claims.

20. **The four-paper list is restrictive.** Recent technical reporting, production laptop-agent frameworks, quantization studies, retrieval evaluations, and calibration research are not covered in the retrieved literature. The proposed design fills a planning gap but cannot substitute for direct evidence in those areas.

21. **A benchmark can be overfitted.** Repeated tuning against a fixed task suite may produce apparent reliability that does not transfer to new users or tools. Held-out tasks and periodic re-evaluation would be needed.

22. **Human escalation has an operational cost.** Escalation can prevent harmful actions but may make the agent less autonomous and less useful for routine work. The acceptable rate depends on the cost of errors and the cost of human review.

23. **Task success and user satisfaction may diverge.** A workflow can meet a formal state check while violating an unstated preference. User studies or preference-sensitive evaluation would be needed for claims about practical usefulness.

24. **Safety is broader than action validity.** A system can generate a technically valid but harmful recommendation, expose sensitive information, or overstate confidence. The proposed metrics do not by themselves cover every safety dimension.

25. **The final system would remain conditional.** Even after a successful comparison, the findings would apply to the evaluated models, prompts, tools, data, runtime, and hardware. They would not justify universal deployment across every situation.

## 8. Conclusion and Future Work

**No metrics yet, so no conclusion can be drawn.**

## References

[1] Attention Is All You Need. Ashish Vaswani, Noam Shazeer, Niki Parmar. OpenAlex, 2025. https://doi.org/10.65215/2q58a426
[2] Specializing Smaller Language Models towards Multi-Step Reasoning. Yao Fu, Hao Peng, Litu Ou. HuggingFace Papers, 2023. https://huggingface.co/papers/2301.12726
[3] Is Attention All You Need?. Patrick Mineault. From Human Attention to Computational Attention, 2025. https://doi.org/10.1007/978-3-031-84300-6_13
[4] Attention is All You Need? Good Embeddings with Statistics are
  enough:Large Scale Audio Understanding without Transformers/ Convolutions/
  BERTs/ Mixers/ Attention/ RNNs or ..... Prateek Verma. HuggingFace Papers, 2021. https://huggingface.co/papers/2110.03183
