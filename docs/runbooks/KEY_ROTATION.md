# Runbook: credential and key rotation

| Secret | Where | Rotate how | Effect |
|---|---|---|---|
| Agent client secret | Agents → agent → Credentials | **Rotate** issues a new one and revokes the old | Old tokens fail at the next consequential call (DB check) and expire within 15 minutes |
| Integration key | Settings → Integration key → Rotate | Shown once; update the support desk | Old key stops working immediately |
| `AS_GATEWAY_HMAC_KEY` | secret store, shared by gateway and API | Deploy the new value to API and gateway together (dual-key acceptance is not implemented) | Requests in flight during rollout get 401 and are retried by SDKs with the same request id |
| Agent token signing key (Ed25519) | PEM file at `AS_JWT_PRIVATE_KEY_PATH` | v0 serves one key in JWKS; replacing it invalidates outstanding tokens (max 15 min). The gateway re-fetches JWKS; SDKs re-request tokens on 401. Overlapping keys are on the roadmap | Brief 401s, retried by SDKs |
| Session secret / pepper | secret store | Rotating the agent secret pepper invalidates all agent secrets: re-issue credentials | Plan a window |

Dev defaults (`dev-insecure-*`, `change-me`) are refused when `AS_ENV=production`.
