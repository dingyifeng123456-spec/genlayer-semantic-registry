# GenLayer Semantic Registry

A standalone, reusable **Consensus-Verified Schema & Content Compliance Registry** (`SemanticRegistry`) for GenLayer Intelligent Contracts.

DAOs, grant programs, curated developer directories, and agent registries need to prevent spam, dead links, duplicate submissions, and off-topic metadata without relying on a centralized moderator. `SemanticRegistry` enforces deterministic anti-spam invariants alongside two-stage GenLayer web + LLM validator consensus, plus permissionless live re-challenge for already verified entries.

## How Consensus Is Used

Every submission or challenge executes a two-stage consensus pipeline:

1. **Deterministic Reachability Check (`gl.eq_principle.strict_eq` + `gl.nondet.web.get`)**
   - Verifies that `source_url` responds with HTTP `2xx` and non-trivial body content (`>= 20` chars) before running LLM adjudication.
2. **Comparative Policy Evaluation (`gl.eq_principle.prompt_comparative` + `gl.nondet.web.render` + `gl.nondet.exec_prompt`)**
   - Each validator renders `source_url` and evaluates the submission against `policy_rubric` and `allowed_categories_csv`.
   - Validators must agree on `compliant` (bool), `passes_cutoff` (bool: whether `compliant` is true and `quality_score >= min_quality_score`), `category` (one of the configured allowed categories), and `quality_score` (within `+/- 10` points), ensuring deterministic gating across boundary scores.

## Lifecycle & Anti-Spam Design

```text
  submit_entry() ──▶ [score >= min & compliant] ──▶ VERIFIED ──(challenge fails)──▶ REVOKED
        │                                               ▲
        └──▶ [score < min or non-compliant] ──▶ REJECTED┘ (original author resubmits)
```

- **Deterministic Guards**:
  - Unique `slug` and unique `source_url` (`url_to_slug` deduplication).
  - Per-author quota (`max_entries_per_author` via `TreeMap[Address, u256]`).
  - Owner-governed `policy_rubric`, `allowed_categories_csv`, and `min_quality_score` (`update_policy`).
- **Permissionless Challenge (`challenge_entry`)**:
  - Any caller can challenge a `VERIFIED` entry; if its live URL goes offline (`404`/`5xx`) or fails re-evaluation under the current policy, the entry transitions to `REVOKED`.

## Running Tests

Offline unit tests mock the `genlayer` runtime to verify submission verification, rejection & resubmission, live URL challenge/revocation, anti-spam quotas, URL deduplication, and owner permissions:

```bash
python3 -m unittest discover -s tests -v
```

## Deploying to GenLayer Studio

1. Open [GenLayer Studio](https://studio.genlayer.com/) (or use the `genlayer` CLI).
2. Load `contracts/semantic_registry.py`.
3. Deploy with default constructor arguments or custom `policy_rubric`, `allowed_categories_csv`, `min_quality_score`, and `max_entries_per_author`.
4. Call `submit_entry("my-item", "My Artifact", "https://...", "contract")` and query `is_verified("my-item")` or `get_entry("my-item")`.

## Live Studio Deployment

- **Network:** GenLayer Studio (`v0.123.9`, Full Consensus)
- **Contract Address:** `0x4835c80D207F6100B1F3bD9A1cBDCE6e46B4F98E`
- **Explorer:** https://explorer-studio.genlayer.com/address/0x4835c80D207F6100B1F3bD9A1cBDCE6e46B4F98E
- **Deploy Tx:** `0xd956ffeef661b2320e458e40daf6f8e080adfbf19411007cc1ca84bd6ba84c75`
- **Verified Call:**
  - `submit_entry("genlayer-sla-oracle", "GenLayer SLA Oracle", "https://github.com/dingyifeng123456-spec/genlayer-sla-oracle", "contract")`: `0xe058c00815e697bd754a0d5bd50e9187b2b8075947e99d3958471cc4f305204a` (consensus evaluated at score `85 >= 60` and transitioned to `VERIFIED`)

## Limitations

- Source URLs must be publicly reachable without authentication walls during validator verification.
- Comparative LLM scoring can vary slightly across model providers; `min_quality_score` should leave margin above borderline quality levels.
