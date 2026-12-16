# Pairing test on the two labelled datasets (2026-12-16)

Method: the app's real scan pipeline was run on every manuscript up to, not including, the AI review. **No AI request was sent (0).**
`scripts/eval_dataset_pairings.py` then checks, for each planted problem in `ground_truth.csv`: both passages were read, a pair joins the
sections that hold them, that pair is on a category list (so a finding counts), and it was chosen for the AI review.

| Dataset | Planted problems | Both passages read | Pair made, on a list, chosen for review |
|---|---|---|---|
| real-dataset (10 real papers x 4 copies) | 40 | 40 | 39 (97.5%) |
| test-dataset (synthetic manuscripts) | 45 | 44 | 44 (97.8%); 44 of the 44 that were readable |

Misses, both explained:
* **LS-06-1 (real-dataset):** the planted contradiction is between *Conclusion* and *Implications and Limitations*. No list compares those two
  roles, so no pair is made. A real gap in pairing coverage; the dataset itself marks the pair "neighbor" and the passages as not both in the
  model's excerpts.
* **EC-04-1 (test-dataset):** the second passage is a table caption, removed before reading by design (the dataset expects "not read").

**Not tested, because it needs the AI review:** whether the planted problem is then *found*, its severity, the resulting score vs the clean
paper, and the 19 negative controls (false alarms). Pairing a passage is necessary, not sufficient. The scoring accuracy is therefore NOT
measured by this run. The earlier 15-paper check (perfect = 100, planted < 100) was on documents the rules were developed with.
