### Hypothesis 1: Dynamic Schema Pruning via Reinforcement Learning
**Statement:** An LLM agent using Reinforcement Learning from Tool Feedback (RLTF) to dynamically prune its available tool schemas based on the user query will significantly reduce token errors and hallucinations compared to agents that pass all available schemas in every prompt.
**Why it is new:** While tool-augmented agents typically inject all tool definitions into the system prompt to ensure capability, this approach treats schema selection as a sequential decision-making problem rather than a static context injection, directly addressing context bloat.
**Cheapest verification:** CPU-only simulation using a small base model (e.g., Llama-3 1B) and a synthetic dataset of user queries mapped to tool subsets; success measured by task completion rate and token count per turn.

### Hypothesis 2: Synthetic Persona Data Outperforms General Instruction Data for Small Agents
**Statement:** Fine-tuning a small model on a self-generated dataset of agentic "traces" (thought-action-observation loops) specific to laptop tasks will yield higher accuracy in local task execution than fine-tuning on general instruction-following datasets of equivalent size.
**Why it is new:** General instruction tuning optimizes for conversational helpfulness, whereas this hypothesis focuses specifically on the structured reasoning loop required for autonomous agency in constrained environments.
**Cheapest verification:** Generate 1,000 synthetic agent traces using a frontier model (API) or a larger local model, fine-tune a 1B parameter model on CPU, and evaluate against a baseline fine-tuned on general instructions using a fixed set of local shell commands.

### Hypothesis 3: Semantic Compression Outperforms Sliding Window Attention for Long Context
**Statement:** Replacing sliding window attention with a semantic compression layer (summarizing older turns into key entities) will maintain higher reasoning accuracy on long-context tasks while reducing CPU inference latency for small models.
**Why it is new:** Sliding window attention is a architectural constraint that drops information permanently; semantic compression is a data management strategy that preserves high-level intent while reducing sequence length, offering a different trade-off for CPU-bound deployment.
**Cheapest verification:** Implement a simple summarization script using a small embedding model to compress conversation history into bullet points, then compare task success rates on a long-context benchmark against a sliding window baseline on CPU.

### Hypothesis 4: Quantization Error Propagation Dominates Parameter Count for Small Agents
**Statement:** For models under 3B parameters, aggressive 4-bit quantization introduces reasoning errors that outweigh the benefits of increasing parameter count to 7B at 8-bit precision on CPU hardware.
**Why it is new:** Most literature compares quantization within the same model size; this hypothesis compares the trade-off between model capacity and numerical precision specifically for error-sensitive agentic workflows.
**Cheapest verification:** Run the same agentic benchmark on a 1B model at 8-bit and a 3B model at 4-bit on CPU, measuring task success rate and inference speed to identify the efficiency frontier.