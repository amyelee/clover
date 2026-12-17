# How Clover Works

Clover is a multi-agent research and backtesting harness. You talk to **one** Lead Researcher chat, and Clover fans heavy scouting, coding, auditing, and backtesting out across specialized AI models in parallel—keeping every experiment isolated, point-in-time (PIT) audited, and logged to a ranked leaderboard.

---

## 1. End-to-End Flow

```text
You ──► Left Pane: Lead Researcher Chat (Gemini 4 Neon via `agy`)
            │   Plans, inspects data, and kicks off scouts/sweeps
            ▼
     Clover Orchestrator (SQLite queue `clover.db` + `examples/clover.yaml`)
       ├── 1. scout pool     ──► Gemini 3.8 Flash (parallel read-only catalog & paper scouts)
       ├── 2. build pool     ──► Alternates Claude Opus & Gemini 4 Neon (isolated variant dirs)
       ├── 3. audit pool     ──► Codex (fresh read-only session; checks look-ahead & PIT)
       │                          └── if blocked, sends findings back to builder (up to 2 rounds)
       ├── 4. backtest pool  ──► Pure OS Python/R process (`nice -n 19`, zero LLM tokens)
       └── 5. summarize/curate ► Gemini Flash (leaderboard) + Claude Opus (skills & memory)
            │
            ▼
Right Pane (`clover watch`): Live pool status, active models, PIT alerts, leaderboard & auto-sync
```

Every hypothesis gets its own folder (`<research_dir>/variants/<variant_id>/`) so many agents can build and audit at once without git merge conflicts or touching locked engine files (`locked_files`, verified by SHA-256 before and after every step).

---

## 2. Which Models Run What (and Why)

Mixing disjoint model families (Google, Anthropic, OpenAI) avoids **self-preference bias**—research shows LLMs recognize their own output patterns and miss their own bugs when reviewing their own code ([Panickssery et al., arXiv:2404.13076](https://arxiv.org/abs/2404.13076)), while cross-family review panels catch significantly more errors ([Verga et al., arXiv:2404.18796](https://arxiv.org/abs/2404.18796); [Du et al., arXiv:2305.14325](https://arxiv.org/abs/2305.14325)).

| Task / Pool | Default Model | Why This Model |
| :--- | :--- | :--- |
| **Planning & Lead Chat** (`clover workspace`) | **Gemini 4 Neon (High)** | Huge native context (1M+ tokens) to hold full repo maps, data catalogs, and plans at once, plus strong algorithmic/math synthesis ([LiveCodeBench](https://livecodebench.github.io/leaderboard.html)). |
| **Parallel Scouting** (`scout`) | **Gemini 3.8 Flash (High)** | Fast, cheap, large-context read-only scanning across data catalogs, codebase maps, and literature. |
| **Implementation** (`build`) | **Claude Opus + Gemini 4 Neon** *(alternating or per-variant)* | Claude Opus leads multi-file repo engineering and convention-following ([SWE-bench](https://www.swebench.com/)); Gemini Neon excels at vectorized math and large-context formulas. You can pin either per variant via `agent:` in a sweep YAML. |
| **Adversarial Review & PIT Audit** (`audit`) | **Codex (OpenAI)** | Always cross-vendor from the builder. Codex excels at blunt critique and empirical shell probing ([Terminal-Bench](https://www.tbench.ai/); [Simon Willison](https://simonwillison.net/tags/coding-agents/)). |
| **Scorecard Extraction** (`summarize`) | **Gemini 3.8 Flash (High)** | Low-entropy structured JSON extraction from finished backtest outputs. |
| **Skill & Memory Curation** (`curate`) | **Claude Opus** | Distills verified PIT traps and corrections into concise, deduplicated skills and memory bullets. |

---

## 3. How Memory & Skills Stay Up to Date

* **Rules & Shared Memory (always loaded)**: Global preferences (`~/.gemini/config/GEMINI.md`), repo `AGENTS.md`, and Clover's auto-curated `memory/CLOVER_MEMORY.md` (capped at 4,000 chars, oldest bullets evicted first).
* **Progressive-Disclosure Skills (loaded on demand)**: Only skill names and 1-line descriptions are injected upfront; agents read the full `SKILL.md` only when relevant. Clover reads both `clover/skills/` and external skill directories configured in `~/.gemini/config/skills.json` (treating external skill libraries as read-only).
* **Closed-Loop Capture, Safe Patching & Versioning**:
  1. Every `audit` automatically logs verified PIT arrival times and blocking traps as `learn` tickets in `clover.db` (searchable via `clover recall`).
  2. When $\ge 3$ open learnings accumulate (surfaced in `clover watch` and auto-run after sweeps, or via `clover curate`), the curator patches specific sections of `SKILL.md` or modular `references/*.md` files, promotes bullets out of `CLOVER_MEMORY.md` before hitting the 4,000-char cap, and stamps `last_verified` dates.
  3. A **shrinkage guard** blocks any edit that drops >25% of an existing skill and stages it in `clover attention` for human review. If your skills directory is a Git repo, each curation pass auto-commits locally for clean `git log -p` diff history.
  4. `clover skills --lint` audits staleness, oversized skills, broken links, and audit-trap recurrence across runs; `clover watch` and `curator.py` keep live chat prompts synced automatically.

---

## 4. Plain-English Glossary

* **ACP (Agent Client Protocol)**: An open JSON-RPC standard ([agentclientprotocol.com](https://agentclientprotocol.com)) that acts like a universal plug between a chat UI ("host") and any coding agent (`agy acp`, `claude-code-acp`, `codex-acp`). Projects like [gfx-labs/acphost](https://github.com/gfx-labs/acphost) run each ACP agent behind a detached Unix socket with a replayable event journal (`journal.ndjson`), letting a future browser UI swap between Gemini, Claude, and Codex tabs without losing state on disconnect.
* **MCP (Model Context Protocol)**: Complementary to ACP. While **ACP** connects the *UI to the agent*, **MCP** connects the *agent to external tools and data sources* (databases, APIs, dashboards).
* **PIT (Point-in-Time) Audit Gate**: A mandatory fresh-session review before any backtest runs. It checks both static code (target purging, no full-sample stats) and empirical snapshots (confirming a series was actually available and unrevised before the model's decision clock). Unverifiable assumptions pause in `needs_human` until you approve them.
* **Walk-Forward & `(k, N)` Plateau**: Every experiment is appended to an immutable JSONL ledger tracking how many trials were run in that feature family (`k`) and project (`N`), plus whether neighboring parameter choices also beat the baseline (**plateau**) or only one setting worked (**isolated spike**—likely overfitting).
* **SQLite WAL (Write-Ahead Logging)**: Clover's local task queue (`~/.local/share/clover/clover.db`) kept on local `ext4` disk (never NFS) so dozens of concurrent workers can claim tickets atomically and survive crashes or restarts.
* **`tmux` Workspace**: A persistent terminal session split into two panes—your interactive chat on the left and the live `clover watch` status sidebar on the right—that keeps running even if your laptop sleeps or VPN drops.
