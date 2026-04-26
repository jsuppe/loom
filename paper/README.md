# Paper build

## Files

- `paper.tex` — main document.
- `results.tex` — numeric placeholders pulled from FINDINGS-bakeoff-v2-phase{A,B,D,E,F,G}.md and the per-trial JSON summaries under `experiments/bakeoff/runs-v2/`. Update here when the bakeoff is rerun.
- `references.bib` — bibliography. A few entries are stubs that should be verified against the actual publication before submission (notably `anthropic2024claude` and `karpathy2024llmos`).
- `figures/` — currently empty; the architecture diagram referenced in §4 is omitted from this draft.
- `build.bat` — Windows build script.

## Build (Windows, MiKTeX)

```
cd paper
build.bat
```

Produces `paper.pdf`. MiKTeX will prompt the first time to install missing packages (natbib, algorithm, tcolorbox, etc) — accept.

## Updating numeric results

If experiments are rerun, update `results.tex` to point at the new numbers — the paper body uses only the macros, so no prose needs editing for a number swap. Don't forget to re-run `build.bat` twice (or use the script which does it 3× for cross-references).

## Clean build

```
del paper.aux paper.bbl paper.blg paper.log paper.out paper.pdf
build.bat
```
