# Planted-error manuscript: first offline check (2026-12-16)

File: `C:\Users\Sheena\Resync-development\planted-manuscript\RESYNC-planted-errors-test.docx` (fictional paper, 12 planted errors, 7 look-alike traps) and `ANSWER-KEY.md` beside it.

Run: the real scan with the local AI stub, which had **no saved answers for this paper**, so the AI review contributed nothing. No Gemini request was sent. This checks pairing and the fixed rules only.

| Question | Result |
|---|---|
| Sections read | All 8 (abstract, introduction, objectives, methodology, results, discussion, conclusion, recommendations) |
| Listed pairings made | 23 eligible; all pairs that the answer key needs exist except same-section pairs (see below) |
| Planted errors found by the fixed rules alone | 1 of 12: P5 (120 teachers vs 118), charged Moderate, 5 points |
| Look-alike traps flagged | 0 of 7 flagged as a charged problem. One 120-teacher finding was placed on introduction-methodology, a pair on no list, so it took no points |
| Score | Withheld: 20 listed pairings were not evaluated (no AI answer). Correct behaviour |

Misses, stated plainly:
* **P4 (cross-sectional vs quasi-experimental in the same Methodology section):** the pairing Methodology-Methodology is on the framework list but the default scan never generates same-section pairs, so this can only be caught through another pair. A real gap.
* **P6 (45 is not 55% of 120):** no fixed rule checks a percentage against its count.
* **P7 (4.05 vs 3.50), P8 to P12:** need the AI review; not tested here.
* **P3 (random vs purposive):** the abstract-methodology pair passed on the model's rating alone (no AI), so the contradiction was missed. Without AI review such a pair is counted as aligned: this is the pre-existing "model rated 95% or more" pass.

Not tested: the AI review, severity grades and the score on this paper. That needs a Gemini scan (about 20-30 requests); none was run.
