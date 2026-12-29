---
name: research-documentation
description: Organize existing quantitative research, document new experiments and decisions, maintain agent handoffs, and prepare team reports after scope confirmation.
---

# Research documentation and continuity

Implement this standard across my authorized research projects. Make it possible to return years later and trace an idea from its origin through every meaningful variation to the evidence behind the final decision. A teammate should understand the findings without opening the code. A new agent should be able to reproduce them without reading old chats.

## Choose the workflow

- **Initial rollout.** When asked to implement this across existing research, inventory the research roots in scope, establish the shared conventions below, and migrate each project. Do the work and verify it. If the roots are unclear, ask where they live.
- **New project.** Establish the project index, journal, registry and agent handoff at the start. Add other sections as evidence accumulates.
- **Ongoing work.** Maintain only the affected projects. Never repeat a workspace migration during an ordinary research session.
- **Model closeout.** Once candidates have clean standalone scripts, follow the report checkpoint below.

## Shared setup

Keep one version-controlled copy of this standard accessible to all agents. Merge a short instruction into the applicable research-root AGENTS.md and any independently opened repositories that need it. Preserve existing guidance. Resolve the actual path in each location.

> Read [research documentation standard](RELATIVE_PATH) before research work. Follow its startup, experiment, closeout and reporting instructions. Read the project handoff before continuing existing work.

Maintain a shared project index with plain-English names, objectives, status, last substantive update and links to each project. Under the shared research root, use .agent/ for cross-project statistical conventions, data catalog, infrastructure notes, production model references and verified lessons learned. Link to authoritative sources. Keep project-specific exceptions local.

## Reorganize existing research safely

1. Inventory current repositories, branches, uncommitted work, notebooks, scripts, reports, datasets, configurations, results and dependencies. Identify external consumers such as scheduled jobs and shared imports. Record a baseline of available checks and key outputs.
2. Create a migration map with original path or alias, descriptive name, destination, action, evidence and verification status. Keep a reverse lookup for names like study_e. Pilot one representative project, verify it, then apply the process to the remaining projects.
3. Work in reversible, reviewable changes. Preserve user edits, Git history, original results and working entry points. Move documentation where safe and update links. Keep code, large data, production dependencies and externally referenced artifacts in place when moving them could break consumers. Index them from the new structure. Do not delete, overwrite, publish, deploy or change model logic as part of migration.
4. Reconstruct chronology from dated reports, commits, configs, logs and outputs. Distinguish recorded motivations from retrospective interpretations. Mark unknown dates, missing results and conflicting evidence explicitly. Never invent a hypothesis, decision or performance figure to fill a gap.
5. Verify every original item is accounted for. Check links, imports, configuration paths, report rendering and safe reproduction commands where feasible. Compare available outputs against the baseline. Record untested dependencies and discrepancies. Leave uncertain items in place and continue independent work.
6. Return a project-by-project summary of changes, preserved paths, checks passed, unresolved gaps and links to the new indexes. A second pass should update existing records without duplicating them or renumbering experiments.

## Project reading order

Use these logical sections. Reuse equivalent existing locations and link them from the README. Avoid empty folders and duplicate sources of truth.

| Location | Purpose |
|---|---|
| README.md | Two-minute overview, current candidates, key findings, open questions, reading order and reproduction entry point |
| RESEARCH_JOURNAL.md | Dated narrative of how each finding led to the next question |
| EXPERIMENT_REGISTRY.csv | Searchable inventory of all trials, including rejected and failed variants |
| DECISION_LOG.md | Date, decision, evidence, alternatives, rationale and implications |
| 01_research_design/ | Motivation, literature, data availability, target and evaluation protocol |
| 02_experiments/ | Numbered investigations with scripts, configurations, results, tables and figures or links to them |
| 03_feature_library/ | Authoritative feature and interaction definitions and sources |
| 04_model_comparison/ | Comparable performance, robustness, correlations and production benchmarks |
| 05_final_models/ | One descriptive folder per selected model with a standalone entry point and reproduction instructions |
| 06_final_report/ | Approved presentation-style report, source and figures |
| 07_future_research/ | Prioritized open research questions and their motivation |
| .agent/ | Technical continuity and operational notes for agents |

Use stable IDs alongside meaningful names such as 003_volatility_conditioned_interactions. In prose, use descriptive model names. Preserve legacy aliases for search. Link each experiment to its parent or parents so parallel branches remain understandable.

## Run and document each investigation

Before testing, record the question, economic intuition, baseline, proposed change, evaluation period and success criteria if established. Identify exploratory work. Record which data have already influenced feature or model selection.

After testing, document what changed, quantitative results versus baseline, interpretation, limitations, decision and next question. Include null findings, failures and abandoned paths. Write a short journal entry connecting the result to the next investigation. Link detailed evidence instead of repeating tables.

Use one registry row per trial with a stable run ID. For large sweeps, generate a linked trial-level manifest and record its count. Include experiment and parent IDs, date, descriptive name, status, target, features, configuration, training and evaluation dates, benchmark, key metrics with units, code and data versions, artifact paths and decision. Separate reruns from distinct variants. Preserve superseded results and link corrections in both directions.

Each experiment README must include a runnable command, working directory, environment or lockfile, seeds, code revision and local changes, data snapshot, configuration, expected outputs and validation checks. Keep credentials and sensitive data out of documentation.

For time-series models, verify input availability at the trade cutoff, time zones, publication lags, target realization, overlapping labels, preprocessing and tuning within training windows, refit cadence, trading costs and execution assumptions. Align open and close exposures to the correct return intervals. Explain any differences in samples, scaling or benchmarks. Document material issues and affected runs in the human-facing record.

## Agent workspace and session routine

At startup, read local instructions, README, .agent/CURRENT_STATE.md and .agent/HANDOFF.md. Check them against current code and artifacts. Consult the journal, registry and relevant technical notes before repeating work.

At each substantive milestone and session close, update the affected research records and maintain these concise agent notes.

- CURRENT_STATE.md starts with a 4-line **Research Objective & Scope** block (`Current Goal / Question`, `Decision to Enable`, `Explicitly Out of Scope`, `Last Confirmed: YYYY-MM-DD`), followed by active candidates, verified findings and assumptions. Keep `STATUS.md`'s top `- **Objective:**` bullet in sync with it.
- **Goal-shift checkpoints:** Whenever findings suggest changing the goal, target, model family, scope, or deliverable, pause for a 2-line confirmation before proceeding. Once confirmed, update `STATUS.md`, `CURRENT_STATE.md`, and `README.md`, and record a short dated **Objective Pivot** (old goal → new goal + *why*) in `DECISION_LOG.md`. That pivot trail naturally forms the narrative arc of the final research paper.
- HANDOFF.md gives the next agent an ordered task list, unfinished work, blockers, relevant paths, exact commands and expected checks.
- TECHNICAL_NOTES.md covers architecture, environment and implementation details.
- DATA_NOTES.md covers vendor quirks, missing observations, timestamps and alignment.
- KNOWN_ISSUES.md tracks symptoms, impact, workarounds and verified resolutions.
- RESEARCH_BACKLOG.md links research questions to actionable technical tasks.
- session_logs/YYYY-MM-DD.md records completed work, evidence and remaining issues. Append on shared days.

Keep agent notes concise and version-controlled where appropriate. A hidden directory provides no access control. Never store secrets. Promote material findings, methodological caveats and corrections to the research record. Share verified cross-project lessons at the research root.

## Required checkpoint before writing the team report

When selected models have clean standalone scripts, verify that they reproduce the cited outputs. Review the original research and production reports for useful diagnostics and presentation conventions. Identify missing evidence.

Ask me in one concise message to confirm: (1) our current **Research Objective** and a proposed 4–5 section **paper story arc** (plus what moves to the Appendix), (2) which models, production versions, and periods to compare, and (3) who will read it, what decision it needs to enable, and any extra analyses or Excel companions wanted. Suggest defaults based on `STATUS.md`, `DECISION_LOG.md`, and existing reports, and ask only about unresolved choices. Wait for agreement before drafting the final report. Continue maintaining factual research records.

## Wording, Tone & Explanation Style

Write reports like a **readable applied-finance research paper** (short, clear prose for a smart teammate reading cold), not a compliance audit log or bulleted checklist.

1. **Flowing paragraphs over bold-label bullet walls.** Use short 3–4 sentence paragraphs to tell the story and build intuition. Reserve bullets for crisp recommendations or the 3-bullet method breakdowns (*Methodology → Toy example → Our result*).
2. **Progressive depth (Executive Summary → Intuition & Results → Details → Appendix).** Open with the research question, main findings, and recommendation plus a 1–2 sentence plain-English scope note. Move audit ticket IDs, sweep/config counts, `ddof`/rounding minutiae, and edge-case mechanics into a **Limitations & Technical Appendix** so they never clog Section 1.
3. **No unexplained shorthand or code identifiers in prose.** Spell out internal names, acronyms, and parameter tags on first use (`ERC` → Equal Risk Contribution, `db=0.08` → an `0.08` no-trade deadband, `rv_21_252` → trailing 21-day vs. 252-day realized volatility). Keep raw variant IDs inside tables or footnotes.
4. **Concept first, numbers second, formula third.** Explain *what* an idea does and *why* we tested it in 1–2 plain sentences before presenting equations or performance numbers.
5. **One idea per sentence — let tables carry dense numbers.** Never cram multiple variants, weight vectors, and parenthetical stats into one sentence, and never re-narrate every cell of a table in the paragraph right below it; use prose for the 2-sentence *so-what* takeaway.
   - *Avoid:* "Clock-balanced 30/20/20/30 tilts 3:2 inside each clock toward close_1 and open_2 (0.543 raw; 0.548 with db=0.08). Session-asymmetric 60/40 leans 60% toward the freshly updated clock ([24/16/24/36] Open, [36/24/16/24] Close; 0.553 with db=0.10)."
   - *Prefer:* "Split weight 50/50 between the close models (`close_1`, `close_2`) and open models (`open_1`, `open_2`), giving slightly more weight inside each group to the stronger sleeves (`30/20/20/30`). That lifts net Sharpe to `0.543` (`0.548` with an `0.08` no-trade deadband). We also tested shifting 60% of weight toward whichever models just updated at that auction (`Open` vs. `Close`), which reached `0.553`."
6. **Explain methods inline where they appear.** Do not bury definitions in a separate "Theory Appendix" at the bottom; explain each method directly where it is introduced using the 3-bullet *Methodology → Toy example → Our result* pattern.
7. **State scope and exclusions plainly.** Say clearly what is *not* included yet and why (e.g., excluding a different model family until a common onboarding framework is agreed on, rather than retuning weights by hand).
8. **Natural, restrained quant voice — zero AI fluff.** Avoid promotional adjectives ("robust", "comprehensive", "cutting-edge", "leverages", "seamlessly") and dramatic banners. State caveats, noise, and open decisions directly in plain English.
9. **Reference and link to exact code for easy verification.** Whenever stating a formula, feature transformation, sizing/deadband rule, or backtest metric, include a compact code pointer or clickable link (`path/to/file.py#L45-L78` or repo URL) in the feature table, formula caption, or technical appendix so the reader can verify the implementation in one click without cluttering executive prose.

## Build the approved report

Default to a navigable, self-contained HTML report styled with the **`html-report-style` skill** (canonical Plain Rmd theme in `skills/html-report-style/references/plain_rmd.css`: pure white paper, minimal sticky left TOC, classic booktabs tables, restrained slate-blue `#2C5282` accent, zero rounded cards, zero drop-shadows, zero gradients, zero pastel pill badges). Read the `html-report-style` skill before writing any report HTML or charts. Reuse existing R Markdown or Quarto workflows where helpful. Write it as a presentation someone can read independently.

1. Lead with the research question, main findings, recommendation and limitations. Put the simplest intuitive baseline first (e.g., equal-weight or naive fixed-increment drop-in) before more complex methods.
2. Show the progression from initial idea through key experiments, rejected alternatives and selection decisions. Link the complete trial inventory in an appendix.
3. Explain data, timing, target, validation and execution assumptions. Whenever comparing simulated strategies against live production, explicitly verify that backtest trading mechanics (rounding, deadbands, rebalancing, and live execution rules) match how production actually trades.
4. Unpack every method tested clearly rather than using dense one-line jargon summaries. Use a consistent **3-bullet structure** per method — **(a) Methodology** (plain-English definition), **(b) Toy example** (short concrete numerical walkthrough), and **(c) How it applies / our result** — and include a concise **At-a-Glance summary table** tying all tested methods together. Give each selected model a standalone section covering economic rationale, mathematical formulation, training window, refits, tuning, exposure scaling, caps, and exact differences from production.
5. Include a feature table with descriptive name, one-sentence explanation, mathematical definition, source and availability cutoff. Verify formulas, transformations, units, lags and interactions against code.
6. Show annual and cumulative P&L, annualized return and volatility, Sharpe, Sortino, maximum drawdown and recovery, rolling performance, active returns, **alpha consistency** (e.g., % of years/rolling windows with alpha `> 0%` and `> 2%/yr`), information ratio, out-of-sample R², IC, turnover and costs where applicable. Define conventions, benchmarks and partial years.
7. Plot coefficients and feature contributions over time. Discuss sign stability, selection frequency, regularization, effective degrees of freedom where valid, signal distributions, exposures and realized returns by prediction bucket.
8. Compare candidates with each other and current production on common dates. Separate signal, active P&L and total return correlations. Show rolling relationships, disagreement periods and incremental portfolio effects under stated allocation assumptions. When delivering Excel companion tables, follow the plain non-AI Excel formatting rules in `html-report-style` (bold headers, thin horizontal lines, frozen header row, zero blue borders or colored fills).
9. Summarize robustness across periods, regimes and parameters, selection bias, operational risks, unresolved questions and next steps.

Generate figures and tables from verified artifacts, and link to the exact source scripts/line ranges (`file.py#L10-L40` or repo links) for formulas, features, and scorecard calculations so work is easy to audit. Explain what each chart shows and why it matters. Use consistent names, colors, dates and units. Keep technical detail and audit logs in linked appendices. Label unavailable metrics and explain gaps. Check rendered output, navigation and numerical consistency before delivery.
