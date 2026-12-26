# Development distributions

- `openrouter-free`: experimental Labs development. OpenRouter only, validated free models, existing daily/rate quotas and role pools. Primary checkout is the local project workspace; no machine-specific path is part of the project contract.
- `custom-api-provider`: public distribution with user-configured OpenAI-compatible providers and models, automatic/manual role scheduling, and measured usage. No application daily quota or bundled OpenRouter role models.

The two distributions use separate local settings stores. Credentials and generated research runs are not part of the source snapshot. Branch creation does not publish anything to a remote.
