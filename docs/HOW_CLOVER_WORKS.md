# How Clover Works

Clover is a multi-agent research and backtesting harness. You talk to **one** Lead Researcher chat, and Clover fans heavy scouting, coding, auditing, and backtesting out across specialized AI models in parallel—keeping every experiment isolated, point-in-time (PIT) audited, and logged to a ranked leaderboard.

---

## 1. End-to-End Flow

```text
You ──► Tab 0 (`0:home`): Command Center (`bash` + live `clover board --watch` across all projects)
         │  `clover open <project>` jumps to or launches a labeled 3-pane project tab
         ▼
        Project Tab (Left: Lead Researcher Chat — Gemini 4 Neon via `agy`)
         │  Strictly scoped to active `project_spec.yaml` + `STATUS.md`
         ▼
     Clover Orchestrator (SQLite WAL queue `clover.db` + `~/.config/clover/clover.yaml`)
       ├── 1. scout pool     ──► Gemini 3.8 Flash (parallel read-only catalog & paper scouts)
       ├── 2. build pool     ──► Alternates Claude Opus & Gemini 4 Neon (isolated `variants/`)
       ├── 3. audit pool     ──► Codex / GPT-6.3 Astra (fresh read-only PIT & look-ahead gate)
       │                          ├── runs automatically on sweeps AND via mandatory `clover audit`
       │                          ├── enforces SHA-256 locked-file + pre/post `git status` guards
       │                          └── if blocked, sends findings back to builder (up to 2 rounds)
       ├── 4. backtest pool  ──► Pure OS Python/R process (`nice -n 19`, zero LLM tokens)
       └── 5. summarize/curate ► Gemini Flash (leaderboard) + Claude Opus (skills & memory)
         │
         ▼
        Right Column (68 cols): Top `clover watch` (live pools, alerts, leaderboard)
                                Bottom `SHELL | <project>` (`bash` in `<research_dir>`, `$CLOVER_PROJECT` set)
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
| **Adversarial Review & PIT Audit** (`audit` & `clover audit`) | **Codex (`gpt-6.3-astra`) + Gemini 4 Carbon (`medium`)** | Always disjoint-provider from the builder (Clover enforces cross-vendor pairing automatically). Codex excels at blunt multi-file code/PIT critique ([Terminal-Bench](https://www.tbench.ai/); [Simon Willison](https://simonwillison.net/tags/coding-agents/)); Gemini 4 Carbon adds deep mathematical & statistical verification on Claude builds and via `clover audit --panel` (both in parallel). |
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
* **`STATUS.md` Handoff Contract**: A short (~15-line) overwritten status file (`Phase`, `Last Verified / Audit`, `Waiting on User`, `Next Step`) at each project's root, automatically surfaced in `clover board` and injected into resumed chats so switching between 5+ projects takes seconds instead of scrolling chat history.
* **`tmux` Control Plane**: A persistent terminal session anchored by **`0:home`** (`bash` + live `clover board`) plus labeled 3-pane project tabs (chat on left, 68-col `clover watch` top-right, project-scoped `bash` shell bottom-right) with 50,000-line scrollback, mouse scrolling, and tab-safe `clover open` / `clover reauth` that keep running even if your laptop sleeps or VPN drops.
