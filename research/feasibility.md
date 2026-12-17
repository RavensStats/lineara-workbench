# Feasibility decisions

One entry per go/no-go, newest first. The procedure and thresholds for the runes test are in
[runes/FEASIBILITY_PLAN.md](runes/FEASIBILITY_PLAN.md); they were fixed before any photo was
boxed and are not changed after results are seen.

## Runes with the Linear A pipeline: (not run yet)

Template: copy it, fill it in, and commit it with `split.json`, `recall.json` and `top3_*.json`.

| Field | Value |
| --- | --- |
| Date, commit | |
| Who boxed, who checked the sign names | |
| Photos boxed (by script, by licence) | |
| Objects train / test; boxes train / test | from `split.json` |
| Test share of boxes (should be 25-40%) | |
| Detector: data, epochs, imgsz, where it ran, minutes | |
| **Detector recall** (IoU >= 0.5, conf >= 0.25) | x% of n true boxes (95% interval) |
| Comparer: epochs, where it ran, minutes | |
| **Comparer top-3**, `preproc` (headline) | x% of n boxes (95% interval) |
| Comparer top-3, `raw` (pipeline as it is) | |
| **Verdict** (GO only if recall >= 70% and top-3 >= 60%) | GO / NO-GO / borderline (interval spans a threshold) |
| Deviations from the plan | |
| Next step | |
