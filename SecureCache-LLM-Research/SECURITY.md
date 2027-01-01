# Security policy

SecureCache-LLM is an academic research prototype for a trusted local environment, not a production-ready LLM service or a guarantee of complete tenant privacy.

## Safe operation

- Use only synthetic workloads or data you are authorized to process.
- Keep the gateway bound to loopback and the inference backend on its private Unix domain socket. Do not expose either service publicly.
- Generate fresh operator and tenant credentials locally using `python -m scripts.create_m3_env`; never commit, share or log the generated environment.
- Policy B deliberately permits global prefix-cache reuse for controlled experiments. Do not use it with sensitive or unrelated tenants.
- Policy C is logical prefix-cache isolation, not physical GPU memory partitioning or protection against every side channel.
- Retain raw logs, request data, credentials and local configuration privately. Review any summaries before sharing.

## Reporting a concern

If private vulnerability reporting is enabled for this repository, use it. Otherwise, open a minimal issue requesting a private contact channel without disclosing exploit details, credentials, personal data or sensitive logs. For a dependency vulnerability, also follow the upstream project's security policy.

Include affected versions, observed behaviour and a reproducible test using synthetic data where safe. This research repository is maintained on a best-effort basis and does not provide a production support or security-response guarantee.
