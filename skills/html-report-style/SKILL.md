---
name: html-report-style
description: "Use whenever creating, editing, or restyling any HTML research report, technical spec, walkthrough, matplotlib/Plotly figure, or Excel comparison workbook. Enforces the Plain Rmd visual standard (plain_rmd.css), overlap-free chart layouts, and plain non-AI Excel formatting (bold headers, simple lines, frozen header row, zero blue borders or pastel fills)."
---

# Plain Rmd HTML Report & Chart Visual Standard

Apply this standard to **every** HTML report, technical spec, Excel comparison workbook, and figure generated for quantitative research. Simpler, calmer, and print-clean always beats dashboard-style styling. Pair this visual standard with the plain-English **Wording, Tone & Explanation Style** rules in `research-documentation` (no jargon dumps, concept before numbers/formulas, inline 3-bullet method explanations, zero AI fluff).

## Canonical Assets
- **Bundled master stylesheet:** `references/plain_rmd.css` in this skill folder (or the workspace's `plain_rmd.css` template if configured).

## Hard Visual Rules (Avoid "AI Dashboard" Tells)
1. **Pure white document canvas (`#FFFFFF`)** with dark slate ink (`#202428`), muted secondary text (`#5C6670`), hairline rules (`#E3E7EB`), and **one** restrained accent: slate blue (`#2C5282`) (plus muted brick `#9B2C2C` / `#A34848` only for negative/drop indicators).
2. **NO rounded cards or slide boxes:** Never wrap sections in floating white `.card`/`.slide` containers on a gray background, never use `box-shadow`, and never use `border-radius` on sections, tables, callouts, or images.
3. **NO dark hero banners or gradients:** Render the title block flat on white with a crisp `1px` bottom rule (`<header class="doc-header">`).
4. **NO KPI card boxes:** Present headline metrics either in a single inline `<div class="kpi-line">` or a flat hairline-bounded `.kpi-grid` with zero borders, boxes, shadows, or colored per-metric stripes.
5. **NO pastel rounded pill badges:** Render status labels (`PASS`, `Kept`, `Dropped`, `Rejected`) as clean plain monospace text (slate-blue for positive, muted gray for neutral, brick for negative) — never green/pink/blue oval pills.
6. **Classic booktabs tables:** Bold `1.5px` top/bottom rules, `1px` header mid-rule, subtle horizontal row dividers, **zero** vertical borders, **zero** striped or light-blue highlighted row backgrounds (highlight the primary model simply with `font-weight: 600; color: #2C5282;`), right-aligned tabular numerals (`font-variant-numeric: tabular-nums`).
7. **Minimal sticky left Table of Contents:** Wrap the document in `<div class="layout"><nav class="toc">...</nav><main>...</main></div>` with plain text links and a single `1px` right hairline border (no background box).
8. **Understated notes & equations:** Use a thin left hairline (`border-left: 3px solid #CBD5E1`) on white for caveats/notes — never bright yellow/green/red alert boxes.

## Required Implementation Pattern (Python Report Builders & Pandoc)
- **Python HTML builders:** Never hand-write a new `<style>` block. Load `references/plain_rmd.css` from this skill folder (or your workspace's `plain_rmd.css`) directly at build time:
  ```python
  CSS_PATH = Path("<path-to-plain_rmd.css>")  # e.g. skills/html-report-style/references/plain_rmd.css
  css = CSS_PATH.read_text(encoding="utf-8")
  ```
  and embed `<style>\n{css}\n</style>` inside `<head>` so the output remains 100% self-contained with zero external CDN dependencies.
- **Pandoc / R Markdown:** Copy `plain_rmd.css` to `report_style.css`, compile with `--standalone --toc --css report_style.css --embed-resources`, and if needed wrap `<nav id="TOC">` + `<main>` into `<div class="layout">`.

## Required HTML Skeleton
```html
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Report Title</title>
  <style><!-- contents of plain_rmd.css --></style>
</head>
<body>
<div class="layout">
  <nav class="toc">
    <div class="toc-title">Contents</div>
    <a href="#sec1">1. Executive Summary</a>
  </nav>
  <main>
    <header class="doc-header">
      <h1>Report Title</h1>
      <div class="meta">Sample · Clock · Costs · Date</div>
    </header>
    <section id="sec1">...</section>
    <footer>Source path · Audit status</footer>
  </main>
</div>
</body>
</html>
```

## Matching Chart Style (`matplotlib` & `Plotly`)
Keep charts visually cohesive with the white Plain Rmd page:
- **Palette:** Primary candidate `#2C5282` (slate blue), incumbent/secondary `#202428` (charcoal, `alpha=0.65–0.75`), passive/benchmark `#5C6670` (muted gray, dashed `--`), negative/drawdown `#A34848` (muted brick). Avoid rainbow palettes, neon teal/magenta/violet, and heavy fills.
- **`matplotlib` baseline:**
  ```python
  plt.rcParams.update({
      "font.family": "DejaVu Sans",
      "font.size": 9.5,
      "axes.edgecolor": "#E6EAEE",
      "axes.linewidth": 0.7,
      "xtick.color": "#5C6670",
      "ytick.color": "#5C6670",
      "text.color": "#202428",
      "figure.facecolor": "#FFFFFF",
      "axes.facecolor": "#FFFFFF",
      "savefig.dpi": 200,
      "savefig.bbox": "tight",
  })
  # Per axis: hide top/right/left spines, tick_params(length=0, pad=6), subtle horizontal grid (#E6EAEE, lw=0.6)
  ```
- **Direct labels & overlap-free legend placement:** Never let titles, subtitles, legends, axis headers, or scatter annotations collide.
  - **`matplotlib`:** Prefer clean right-edge end-of-line labels or frameless (`frameon=False`) legends placed in open whitespace or below the plot (`bbox_to_anchor=(0.5, -0.18)`). Always visually inspect generated PNGs before delivery.
  - **`Plotly`:** Place multi-series horizontal legends **below the x-axis** (`legend=dict(orientation="h", yanchor="top", y=-0.20, xanchor="left", x=0.0)` with generous bottom margin `b=80–95`) rather than above the plot where they overlap titles/headers; render with `config={"displayModeBar": "hover"}` (hover-only toolbar); wrap dense scatter labels onto 2 clean lines with explicit offsets.
- **Plotly baseline:** Set `paper_bgcolor="white"`, `plot_bgcolor="white"`, `font=dict(family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif", color="#202428", size=12)`, `gridcolor="#E6EAEE"`, `zerolinecolor="#CBD5E1"`, and use the same restrained palette (`#2C5282`, `#202428`, `#5C6670`, `#A34848`).

## Plain Excel / Spreadsheet Outputs (`.xlsx`)
Apply the same restrained, non-AI aesthetic to any Excel comparison table or deliverable:
- **Zero decorative AI styling:** No blue/colored borders, no dark-navy or pastel header fills, no zebra-striped colored rows, no thick outer box frames, and no colored badge cells.
- **Simple booktabs structure:** Pure white background across all cells, **bold header row** (`10–11pt` clean sans-serif) with a thin top/bottom border (`thin` dark gray `#202428` or `#CBD5E1`), subtle thin horizontal rules only between section groups or totals, and **zero vertical grid borders**.
- **Usability defaults:** Freeze the header row (`ws.freeze_panes = "A2"`), apply explicit clean number formats (`0.000` Sharpe, `0.00%` / `+0.00%` Alpha, `0.0%` MaxDD, `0.0` Turnover), left-align text/description columns with `wrap_text=True`, right-align numeric columns, and auto-fit readable column widths with padding.
