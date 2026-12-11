# Plan: batched pair-level experiment (not run; waits for labels and approval of the request count)

This replaces the 672-request plan. No request is sent and nothing under `services/` changes until approved. All text is invented. Results are counts, not accuracy claims.

## Cases
- 40 pairs from four invented papers (`labelled_pairs.py`): 20 with one inserted contradiction (7 explicit, 7 incompatible fact, 6 one-step) and 20 clean, both covering all 14 cross pairs.
- Two people label `output/labelling/pairs_to_label.csv` independently. The key is in `output/labelling_key/`. Pairs are dropped on your word after labelling.

## Batches
Each request holds up to 6 pairs of **one** paper, contradiction and clean mixed (the production prompt speaks of one manuscript and carries that paper's objective note). 40 pairs make 7 batches: two each for the three papers with 12 pairs, one of 4 for the fourth. Batch contents are fixed by a seed; send order is shuffled across arms and repeats.

## Arms
| Arm | Prompt |
|---|---|
| a | production batch prompt, unchanged |
| b | a, minus both score lines in each pair block |
| c | direct question, batched: for each numbered pair, "Do these two passages contradict each other? Quote the conflicting sentences verbatim from the text.", answered as `PAIR n: Yes/No` plus quotes |
| d (optional second stage) | a, minus the per-head `Model scores` line only |

Arms a, b and d keep the real rules lines (including those that mention model scores), culprit sentences and the app's own parsing. The only change is the stated deletion. Arm c's batched wording differs from the one-pair question used before. Settings as production: temperature 0, seed 7; answer cache off. Each prompt is sent twice.

## Recorded for every catch (arms a, b, d)
- Grade after parsing and `enforce_severity`.
- Whether both sections were quoted (highlighted or referenced), and whether the quote of the first section is the sentence in the key.
- **Second review:** as `second_opinion` in `v7_scan.py` does it, the flagged pairs of a paper (clean ones too) are sent again, up to 10 at a time, weakest model score first, with the same arm's prompt. Second grade not None: the first grade stands. None: it drops one level, so a Minor is removed. No answer: it stands.

Arm c has no grades, so no second review.

## What counts (fixed before running)
- **Caught, a, b, d:** a grade other than None after parsing, with a verbatim quote overlapping the inserted sentence. Reported before and after the second review.
- **Caught, c:** "Yes" for that pair and the inserted sentence quoted verbatim.
- **Clean false alarm:** any grade, or "Yes", on a clean pair. Minor is shown apart.
- Per arm: counts by type and position, each repeat separately, and the pairs whose answer changed between repeats.

## Requests and time (8 a minute)
| | Requests | Time |
|---|---|---|
| First pass: 7 batches x 3 arms x 2 | **42, fixed** | 5 min |
| Second review, arms a and b | **0 to 28** (up to 16 unless nearly every pair is flagged) | 0 to 4 min |
| **Total** | **42 to 70** | 5 to 9 min |
| Hard cap in the script, retries included | **80** | 10 min |
| Optional arm d later | 14 to 28, cap 35 | 2 to 4 min |

The second-review count depends on what is flagged, so it cannot be exact in advance. If pairs are dropped after labelling, the first pass is recounted and stated again before sending.

## Key
Gemini limits are applied per Google Cloud project, so a new key in the same project shares the app's quota. A key from a separate project keeps the app's AI reviews unaffected. It goes in its own env file, passed with `--env-file`; do not paste it in chat.

## Limits
Short, clean, invented text; one model; 40 pairs (about 20 per group) give wide uncertainty. A section appears in several pairs, once with an inserted sentence and otherwise without, so a labeller could notice the odd one out.
