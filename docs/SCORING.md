# How Resync scores a manuscript

Scoring version: `scoring-2026-12-17` (stored in every report as `scoring.scoring_version`, and shown in the score explanation and in the PDF).

The newest rules are in the last sections (32 onward; the credits a check can earn are in section 36; neighbour checks were removed in section 38); where an earlier section disagrees with them, the newest one applies.

A report keeps the rules it was scored with. A report made with older rules says so ("Newer rules exist: scan again to use them"), so its numbers are never mistaken for the current rules. Bump `SCORING_VERSION` in `services/v7_scan.py` and `CURRENT_SCORING_VERSION` in the frontend (`src/screens/results/traceability.ts`) together on every rule change.

## Current rules (scoring-2026-12-17): one Overall Score from the evaluated pairings

**Adviser decision:** the four categories (Context, Operational, Logical, Evidence) are no longer scored. They are a framework that
explains and validates why a pairing is compared (docs/PAIRING_FRAMEWORK.md). Nothing below depends on a category score, and no
category score is shown. Everything from section 1 on that scores a category describes the earlier method.

**Formula** (server default, profile `penalty_v1`):

    Overall = 100 - (points of every distinct confirmed problem), never below 0.
    Points: Critical 15, Moderate 5, Minor 1.

**How one pairing contributes** (`services/overall_score.py`; every pairing is a row of `scoring.ledger`):

| Row result | Meaning | Points |
|---|---|---|
| `problem` | Both statements are quoted and cannot both stand. Charged once, at its worst grade, even when two categories found it | 15, 5 or 1 |
| `aligned` | Evaluated, nothing quotable | 0 |
| `duplicate` | The same sentence is already charged to another pairing | 0 |
| `held` | A suspect the second reading did not confirm, listed under To check | 0 |
| `not_selected` | Left out by the review limit | 0, and no score is shown if any listed pairing is `not_evaluated` |
| `not_evaluated` | The AI review did not finish for it | 0, and **no score is shown** |
| `outside_lists` | Read, but on no category's list | 0 |

`scoring.coverage` counts the rows and says when the report is `complete`, `limited`, `incomplete` or `none`. An unevaluated,
skipped, duplicate or unlisted pairing is never treated as an inconsistency.

**Strict rules added 2026-12-16 (same version, local work):**

1. **A pairing counts when it is on a category list** (docs/PAIRING_MATRIX.md). With a verified published source it is described as backed by
   it; without one (including the four sources that could not be found: Jose 2026, Sahbaz et al. 2026, Gottardi et al., Pangket et al. 2023) it
   is a **Resync design rule, pending expert validation**, and still counts (project owner's decision, 2026-12-16). A pair on no list is a **whole-manuscript cross-check**:
   a conflict quoted word for word from both of its sections costs the standard points (project owner's decision, 2026-12-17); with one side only it is "held" at 0 points; no conflict, 0 points. The category the AI labelled a finding with does not decide whether the
   pair counts (a test showed a stricter rule hid a planted defect).
2. **A sentence is charged once.** Two problems that quote the same sentence are one inconsistency: the worst grade is charged, the other is
   a `duplicate` and its advice is dropped (`overall_score._verdicts`, `tie_recommendations`).
3. **Every recommendation says what it did to the score** (`score_effect`): its points, a writing tip (0), or why it took none.
4. See docs/PAIRING_MATRIX.md (generated) for every pairing, its source and whether it counts, and docs/AUDIT_2026-12-16.md for the audit.

**Why points are absolute, not divided by the number of pairings.** A deduction belongs to one confirmed problem, so adding pairings
that agree cannot lower the score, and a paper is not marked down for having more sections or generating more pairings (test:
`test_more_aligned_pairings_never_lower_the_score`). Dividing by the number of pairings would let aligned pairings hide a problem.
**Open, not decided here:** a long paper can contain more problems than a short one. Scoring by problems per length (as translation-quality
scoring does) needs a divisor and a scale that no one has validated; adding one now would be an arbitrary constant. This needs the
adviser's decision and a study of real manuscripts. The report states coverage so the reader sees how much was evaluated.

**What is measured and what is not.** The score measures the confirmed inconsistencies the AI could quote. It is not a measure of the
quality of the research. The grades and the points (1 and 5 from Freitag et al., 2021, for translation quality; 15 is the owner's choice)
are not validated for theses. Tests prove the arithmetic; they do not prove the score is a valid or reliable measure.

**Older reports** keep the numbers they were saved with and are labelled "scored with the earlier method". They carry no ledger, so
the website shows their saved overall only, with no category scores, and asks for a new scan. Nothing is recalculated silently.


| Version | What changed |
|---|---|
| `scoring-2026-11-28` | Check statuses, severity rulebook, role groups, score cap, honest N/A. A missing transition cost nothing. |
| `scoring-2026-11-29` | The AI reviews every pair rated below 0.95 (was 0.85). A missing transition is a Minor issue: 0.5 of the point. Area = average of the neighbouring rate and the far-apart rate. |
| `scoring-2026-11-29.2` | **Area = points earned ÷ checks counted** (Option A): every counted check weighs the same. See section 13. |
| `scoring-2026-11-29.3` | **A missing link is decided by the whole pair**: two neighbouring parts whose overall rating is below 0.5. It costs 0.5 in Context, Operational and Logical, not in Numbers & data. Before, one area below 0.5 was enough, which flagged pairs that read fine. |
| `scoring-2026-11-29.4` | **No missing link for a part under 40 words** (a heading, one line and a table). See section 15. |
| `scoring-2026-11-29.5` | **A part under 40 words is never estimated from its rating.** See section 16. |
| `scoring-2026-11-29.6` | **100 only when nothing lost a point**, and **reported statistics are compared**. See section 17. |
| `scoring-2026-11-29.7` | **A missing link costs in Logical Support only**, not in Context and Operational too. See section 19. |
| `scoring-2026-11-29.8` | **A missing link is a writing tip and costs no point.** The score only drops when parts disagree. See section 20. |
| `scoring-2026-11-29.9` | **Two fixed-rule checks:** a number written in words and digits that differ, and an effect claimed in a correlational study. See section 21. |
| `scoring-2026-11-30` | **Area = 100 minus a fixed cost per verified problem** (Critical 30, Moderate 15, Minor 5), whatever the length of the paper. A result called significant with p above 0.05 is found. "Table 2 shows..." paragraphs are read again. See section 22. |
| `scoring-2026-11-30.2` | **Objective-first check**, the **AI's own area** for its findings, a finding the recheck misses is **lowered, not dropped**, near-exact quotes stand, and every recommendation says **where it came from**. See section 23. |
| `scoring-2026-12-02.4` | **A check earns only 1.0, 0.5, 0.25 or 0.0.** A weak link, an unfinished AI review and an unconfirmed subject earn the nearest of 0.5, 0.25 and 0.0 to the model's rating, not the rating itself. See section 36. |
| `scoring-2026-12-17` | A whole-manuscript cross-check with a conflict quoted from both sections now costs its severity points. A sentence already charged in a listed pairing is not charged again. |
| `scoring-2026-12-15` | **One Overall Score**: 100 minus every distinct confirmed problem; categories label pairings and are not scored; a ledger lists every pairing. |
| `scoring-2026-12-02.5` | **No advice under a description, table or diagram.** A recommendation is never given for a sentence under a part headed as one, and no linking sentence is asked for next to it. See section 37. |
The code is `manuscript_score`, `_check`, `enforce_severity`, `score_cap` and `scoring_summary` in `services/v7_scan.py`.
How the pairs are chosen is in [PAIRING.md](PAIRING.md).

## 1. Checks

A **check** is one pair of sections judged for one of the four categories:

| Category | In the report | What it asks |
|---|---|---|
| `objectives_alignment` | Context Alignment | Do the two sections serve the same aims? |
| `methodology_fit` | Operational Alignment | Do they describe and use the same methods? |
| `numeric_consistency` | Evidence Consistency (Numbers & data) | Do the figures agree? |
| `claim_support` | Logical Support | Are the claims supported by the evidence? |

Every check is worth **1 point**.

## 2. The status of every check

Each pair's `score_trace.checks` gives every category a `status` and the `rule` that decided it.

| Status | Counted? | When |
|---|---|---|
| `evaluated` | Yes | The check was judged (by the AI, or by the model when it rated the pair 0.95 or more). |
| `ai_failed` | Yes, marked as an estimate | The AI review did not finish, so the check rests on the model's rating alone. Counted in the category's `estimated`. |
| `not_applicable` | No | The category does not apply: Numbers & data with no figures in one of the sections, or a pair found only by the whole-paper check, in the categories it does not contradict. |
| `insufficient_evidence` | No | Too little text to rate, or no rating and no AI verdict to fall back on. |
| `same_issue` | No | The same quoted sentence was already counted for another pair. |

A check that is not counted neither lowers nor raises the score.

## 3. The points a check earns

| Rule | Points | When |
|---|---|---|
| `contradiction` | Critical 0, Moderate 0.25, Minor 0.5 | The AI quoted an inconsistency **in this category**. |
| `pass_reviewed` | 1 | The AI reviewed the pair and found nothing it could quote in this category. |
| `pass_model` | 1 | The model rated the pair 0.95 or more, so it counts as consistent without an AI review. |
| `loose_link` | The nearest of 0.5 / 0.25 / 0.0 to the model's rating, in every area (section 36; before: −3 points of Logical Support, section 24) | Two neighbouring sections loosely linked **as a whole** (overall rating below 0.5), with no transition between them, and the AI found nothing to quote. Recorded in Logical Support only; at most 3 are charged; never after a standalone Abstract. A linking sentence to add is suggested. (Sections 19-20: earlier it cost half a point, then nothing.) |
| `no_figure_conflict` | 1 | Both sections hold figures, but not where the model reads. The headcount comparison, the AI review and the whole-paper check found no conflicting figures. |
| `ai_failed` | 1 at a rating of 0.5 or more, otherwise the nearest of 0.5 / 0.25 / 0.0 to the rating (section 36) | The AI review did not finish. |
| `subject_not_checked` | The nearest of 0.5 / 0.25 / 0.0 to the rating (section 36) | The AI cleared a neighbouring pair rated below 0.30 overall, but the check that both sections are about the same study did not answer. Without this rule, unrelated text that has nothing to contradict would score 100. |

**A Critical contradiction never spills over.** It costs points only in the category it was charged to (plus any category the AI says the same quote also breaks, `also_failed`). The pair's other categories are judged on their own.

**What costs points.**

- **A verified inconsistency**, graded by the severity rulebook.
- **Not a missing transition.** Two neighbouring sections loosely linked as a whole (overall rating below 0.5) get a linking sentence to add, as a writing tip, but keep their point (`scoring-2026-11-29.8`, section 20). Before, they earned 0.5. The recommended linking sentence fixes it. The same test decides both the half point and the linking-sentence recommendation, so the score and "To fix" always agree.
- **The two fallbacks above**, where the AI could not give a verdict.

A low model rating alone never costs points.

**Which pairs the AI reviews.** Every pair the model rates below **0.95** is reviewed by the AI (owner decision of 2026-11-29; it was 0.85), so close-to-consistent pairs are checked for small term and figure differences too.

## 4. The severity rulebook

A grade is decided by what the AI can **quote** from the paper, never by the model's rating band. `enforce_severity` applies these rules to every verdict, and the rule used is stored in the verdict's `severity_rule`.

| Grade | Rule | Points |
|---|---|---|
| Critical | Both sections are quoted, and the two statements cannot both be true about the same study (a different sample size, design or answer to an objective), or the two sections are about different studies. | 0 |
| Moderate | A specific claim, method, aim or figure is quoted from one section and is clearly inconsistent with, or unsupported by, what the other section says or promises. | 0.25 |
| Minor | A small but real difference in a quoted figure, term or name between the two sections. | 0.5 |
| None | No quotable inconsistency. | 1 |

- **Critical needs both sides.** A Critical grade with only one section quoted is lowered to Moderate, and the report says so.
- **A grade needs a quote.** A grade with no verified quote at all becomes None.
- **Quotes must be real.** Every quote must be found word for word in the section (`normalize_explanation`). A finding the AI could not quote is listed as `unverified` and never counted.
- **"Different studies" needs three checks to agree.** See section 12.

## 5. From checks to a category score

Each category has two kinds of checks:

- **Neighbouring pairs (`flow`):** a section and the one right after it.
- **Far-apart pairs (`cross`):** these are grouped by their two roles. All methodology ↔ results pairs together are **one check**, scored at the lowest score in the group. Subsections therefore cannot inflate the number of checks (see PAIRING.md).

```
category = points earned ÷ checks counted × 100
         = (neighbouring points + far-apart points) ÷ (neighbouring checks + far-apart groups) × 100
overall  = average of the applicable categories, rounded up
final    = overall, capped by the worst verified finding (section 6)
```

Every counted check weighs the same: 100 ÷ (checks counted) points of its category. Not applicable and not-rated checks are
not counted (section 2), so they change neither the points nor the number of checks.

Each counted check also shows what it is worth:

- `category_points`: the points it adds to its category;
- `category_points_lost`: what it cost that category;
- `overall_points_lost`: what it cost the overall score.

## 6. The score cap

The per-check and per-category maths above never change. As the **very last step**, the worst verified finding sets a ceiling on
the overall score (owner decision, 2026-11-29):

| Worst verified finding | Highest possible overall score | Band |
|---|---|---|
| At least one Critical | **69** | Needs Revision |
| No Critical, but at least one Moderate | **84** | Solid |
| Only Minor, or none | no ceiling | (from the score) |

- **Verified** means the grade survived the severity rulebook (section 4) on a pair the model rated. A grade the AI could not quote never sets a ceiling.
- **A score already below the ceiling is kept.** For example, a paper at 60 with a Critical finding stays at 60.
- **The report always says what happened**, in `scoring.score_cap`:

```json
"score_cap": {
  "score": 69.0, "uncapped": 99.0, "applied": true,
  "grade": "Critical", "ceiling": 69.0, "band": "Needs Revision", "pairs": ["P2"],
  "note": "Overall Score: 69% (Capped from 99% due to Critical finding in P2)"
}
```

When the score is already below the ceiling, `applied` is false and the note says so. For example: "Overall Score: 80% (already at or below the 84% ceiling set by the Moderate findings in P4 and P8)". With no Critical or Moderate finding, `grade` is null.

**Why.** Without a cap, a design contradiction the AI quoted from both sections cost 1.79 points, and the paper scored 99 ("Strong"); see the worked example. Three decisions make one finding light in the maths:

- **No spillover:** it costs only its own category.
- **Grouping:** it is one of several far-apart groups.
- **Nothing else cost points then:** this was before the 2026-11-29 rule that a missing transition costs half a point.

The cap makes sure such a paper can never look strong.

## 7. Honest "Not applicable"

- **Numbers & data applies only when both whole sections hold figures.** Percentages, decimals, numbers of two or more digits and `n = …` count as figures. Years, citations, page and table numbers do not.
- **When no pair qualifies, the category is N/A.** `score` is `"N/A"`, with `na_reason: "Not applicable: no numerical data"`.
- **N/A is left out of the overall score.** It counts neither as 0 nor as full marks.
- **No score.** When every area is N/A (nothing could be compared, for example every section is too short), `scoring.no_score` is true and the report shows **"No score"**, never a 0. `overall_coherence_score` stays 0 only for older clients.

## 8. What the report keeps

- **`scoring`:** the version, the severity rulebook, the score caps and the cap applied (`score_cap`), the check rules and statuses, how many checks had each status, how many were represented by their group, the categories that are N/A and why, and the limitations. Examples of limitations: pairs the AI could not review, AI suggestions left out because their sentence is not in the paper, and findings that could not be quoted.
- **`manuscript_flow[].score_trace`:** every check of every pair, with its status, rule, rating, points and cost.
- **`dimension_breakdown`:** per category, the counts behind the score (`flow`, `cross` with `pairs` and `groups`) and every check that lost points (`failures`). Each failure has a `reason`:
  - `contradiction`: a quoted finding;
  - `loose_link`: a missing transition;
  - `estimate`: the AI could not finish, so the model's rating was used.

  It also has the exact `rule`.

**One calculation.** The score is calculated once, in the backend. The screen and the PDF only display it: the score cards, the overall breakdown, the area pop-ups and the PDF's pair and section tables all read `dimension_breakdown`, `scoring` and each pair's `score_trace`. Until 2026-11-29, the PDF's section tables recalculated pair points with older rules; `src/lib/scoreConsistency.test.ts` now checks that they match.

## 9. Recommendations

Each recommendation has:

- `title`;
- `severity` (the pair's grade; a linking sentence to add is "Minor": the missing transition costs 0.5 of the point in each area where it is loose);
- `sections`;
- `problem`;
- `why_it_matters`;
- `action`;
- `passages`: the sentence to change, the sentence it disagrees with, or the sentence a new one goes next to, each with its `paragraph` and character range in the text the reader sees.

A suggestion whose quoted sentence is not in the section is left out, and `scoring.limitations` says how many were left out.

## 10. Worked example

These are real numbers from `11_BAD_Operational_Alignment.docx` (scanned locally on 2026-11-29 with the local model and real Gemini), scored with
`scoring-2026-11-29.3`. The same calculation is an automated test: `tests/test_score_math.py::test_paper_11_from_its_pairs_to_its_final_score`,
with the pairs' verdicts (no manuscript text) in `tests/fixtures/paper11_pairs.json`.

**1. The pairs.** The paper compared 13 pairs:

- **6 neighbouring pairs.**
- **7 far-apart pairs.** Each has a different role pair, so they make 7 groups.

13 pairs × 4 areas = **52 possible checks**. Evidence does not apply to P5 and P7 (no figures in one of their sections), so **50 checks count**.

**2. Every check.**

| Pair | Kind | Context | Operational | Evidence | Logical |
|---|---|---|---|---|---|
| P1 abstract → introduction (overall 0.496) | neighbouring | 1 | 1 | 1 | 1 (missing link: a tip) |
| P2 abstract ↔ methodology | far-apart | 1 | **0 Critical** | 1 | 1 |
| P5 introduction → literature | neighbouring | 1 | 1 | not applicable | 1 |
| P7 literature → methodology | neighbouring | 1 | 1 | not applicable | 1 |
| P13 discussion → conclusion (overall 0.495) | neighbouring | 1 | 1 | 1 | 1 (missing link: a tip) |
| P3, P4, P6, P8, P9, P10, P11, P12 | 3 neighbouring, 5 far-apart | 1 | 1 | 1 | 1 |

In total: **49 checks earned 1, 1 earned 0, and 2 were not applicable.**

**3. The finding behind the 0.** Pair P2 quotes both sections:

- Abstract: "A quasi-experimental pre-test and post-test design was used with 120 Grade 8 students from two public high schools…"
- Methodology: "The study used a qualitative phenomenological design based on in-depth interviews with 12 teachers."

Both sides are quoted, and they cannot both be true, so the grade is **Critical**. It is charged only to Operational Alignment (no spillover).

**4. The areas.** Each area is points earned ÷ checks counted.

| Area | Neighbouring | Far-apart groups | Score |
|---|---|---|---|
| Context Alignment | 6 / 6 | 7 / 7 | (6 + 7) ÷ (6 + 7) = 13 ÷ 13 = **100** |
| Operational Alignment | 6 / 6 | 6 / 7 | (6 + 6) ÷ (6 + 7) = 12 ÷ 13 = **92.31** |
| Evidence Consistency | 4 / 4 | 7 / 7 | (4 + 7) ÷ (4 + 7) = 11 ÷ 11 = **100** |
| Logical Support | 6 / 6 | 7 / 7 | (6 + 7) ÷ (6 + 7) = 13 ÷ 13 = **100** |

**5. Overall before the cap.** (100 + 92.31 + 100 + 100) ÷ 4 = 98.08, rounded up to **99**.

This is not the same as pooling all 50 checks: 49 ÷ 50 = 98.0. Pooling would weigh the Evidence area (11 checks) less than the
others (13 checks), so the score keeps the average of the four areas (section 13).

**6. The cap.** P2 is a verified Critical finding, so the ceiling is 69:

> **Overall Score: 69% (Capped from 99% due to Critical finding in P2)**, band "Needs Revision".

**7. What each pair cost.** One check is worth 100 ÷ 13 = 7.69 points in Context, Operational and Logical, and 100 ÷ 11 = 9.09 in Evidence.

- **P2** costs 1.92 points: its Operational check earned 0, losing 7.69 in that area, ÷ 4 areas.
- **P1** and **P13** cost nothing: their missing links are writing tips.

Together: 1.92 = 100 − 98.08. A pair's cost is shown on its recommendation and in its details.

**8. The recommendation.**

- `title`: "Research Design Conflict"
- `severity`: Critical
- `sections`: abstract, methodology
- `action`: replace the highlighted sentence in "methodology" with the suggested revision
- `passages`: the methodology sentence (paragraph 1, characters 0–107) and the abstract sentence it contradicts (paragraph 1, characters 268–464)

**A correction.** On 2026-11-29 this example and a chat summary said "51 of 52 checks earned full points" and "uncapped 99". That was
wrong on two counts:

- **The total.** Evidence does not apply to two pairs, so 50 checks count, not 52.
- **Old rules.** Those numbers came from the 2026-11-28 rules, under which a missing transition cost nothing.

The paper was uncapped 91 with `scoring-2026-11-29`, 92 with `scoring-2026-11-29.2` (Option A), 93 with `scoring-2026-11-29.3` (missing links no longer cost in Numbers & data), 97 with `scoring-2026-11-29.7` (missing links cost in Logical Support only), and is 99 with `scoring-2026-11-29.8` (missing links are tips). It is capped to 69 every time.

## 11. Before and after on the test papers

Scored with `scoring-2026-11-28`, before the 0.95 review threshold and the missing-transition rule. These are the same AI verdicts for every paper (one scan each, 2026-11-29), scored three ways:

- **Before:** the rules before Phase 2.
- **Phase 2 uncapped:** the new rules without the cap.
- **Final:** with the cap and the three-check rule for "different studies" (section 12).

| Paper | Before | Phase 2 uncapped | Final | Why |
|---|---|---|---|---|
| 00 GOOD control | 84 | 100 | **100** Strong | no finding |
| 05 PERFECT coherent | 88 | 100 | **100** Strong | no finding |
| 06 PERFECT context | 92 | 100 | **100** Strong | no finding |
| 07 PERFECT operational | 92 | 100 | **100** Strong | no finding |
| 08 PERFECT evidence | 92 | 100 | **100** Strong | no finding |
| 09 PERFECT logical | 88 | 100 | **100** Strong | no finding |
| 01 BAD numerical | 91 | 92 | **69** Needs Revision | Critical in P1, P4, P5 |
| 02 BAD unrelated sections | 57 | 74 | **69** Needs Revision | 11 Critical "different studies" (all three checks agree), plus 1 other Critical |
| 03 BAD method/result/conclusion | 82 | 90 | **69** Needs Revision | Critical in P2, P3, P4, P5, P8, P11, P12 (the false "different studies" on P15 is overruled) |
| 04 BAD citation problems | 63 | 95 | **100** Strong | The two false "different studies" findings are overruled. Its citation problems are reported in the citation audit, not in this score |
| 10 BAD context | 73 | 81 | **69** Needs Revision | Critical in P1, P4, P5 |
| 11 BAD operational | 90 | 99 | **69** Needs Revision | Critical in P2 |
| 12 BAD evidence | 90 | 99 | **69** Needs Revision | Critical in P2 |
| 13 BAD logical | 84 | 94 | **69** Needs Revision | Critical in P4, P10, P12, P13 |
| B qualitative (planted) | 76 | 80 | **80** Solid | Moderate in P4, P8; already below 84 |

### Rescanned with `scoring-2026-11-29`

These numbers use the previous area formula (`scoring-2026-11-29`). The same verdicts under Option A (`scoring-2026-11-29.2`) are in section 13.

7 of the papers were rescanned with the current rules. The other 9 stopped when the Gemini quota ran out.

| Paper | 2026-11-28 rules | 2026-11-29 rules | Why |
|---|---|---|---|
| 00 GOOD control | 100 | **88** Strong | 3 loosely linked neighbouring pairs |
| 05 PERFECT coherent | 100 | **90** Strong | 3 loosely linked neighbouring pairs |
| 06 PERFECT context | 100 | **84** Solid | A quoted overclaim in the Conclusion (Moderate, so capped at 84) and 2 loose links |
| 04 BAD citation problems | 100 | **75** Solid | 5 loose links and no findings; its citation problems are reported separately |
| 01 BAD numerical | 69 | **69** | 3 Critical, 2 Moderate, 3 Minor (capped from 84) |
| 03 BAD method/result/conclusion | 69 | **69** | 6 Critical, 4 Moderate (capped from 81) |
| 02 BAD unrelated sections | 69 | **66** | 11 Critical "different studies" |

## 12. "Different studies": three checks must agree

The subject check asks whether two sections belong to the same study. A "different studies" finding is Critical, and Critical caps
the score at 69, so one wrong AI answer must never decide it. The code is `apply_subject_check`, `fits_paper` and `topic_words` in
`services/v7_scan.py`.

The finding stands only when all three of these agree:

1. **The first AI answer says "different".** This is the usual subject check, asked about every neighbouring pair the AI cleared
   with an overall rating below 0.30.
2. **The words say "different".** A section's topic words are its 30 most frequent words, cut to five letters so "spaced" and
   "spacing" match. Common words, and words every paper uses such as "study", "results" or "respondents", are left out.
   - At least one of the two sections must share **less than 15%** of its topic words with the rest of the paper (`OFF_TOPIC_BELOW`).
   - A section with fewer than 8 topic words is too short to judge, so the words cannot confirm.
3. **A second, stricter AI answer also says "different".** It is asked only when 1 and 2 already agree, and reminded that sections
   of one study (background, theory, earlier studies, limitations) often use very different words.

Every pair the first answer called different keeps how each check answered, in `manuscript_flow[].subject_check`:

```json
"subject_check": {
  "first_ai": "different",
  "topic_overlap": {"section_a": 0.2, "section_b": 0.7778},
  "off_topic_below": 0.15,
  "words_agree": false,
  "second_ai": null,
  "accepted": false,
  "reason": "Overruled: the sections share topic words with the rest of the paper."
}
```

An overruled pair stays cleared, and counts as checked: a loose link in it is an ordinary Minor issue (0.5, section 3), not an estimate.

### On the 15 test papers

The first AI answers come from the saved scans, the word check ran locally, and the second AI answer took **one** Gemini call.

| Paper | Pair | Share of topic words also elsewhere in the paper | Second AI answer | Result |
|---|---|---|---|---|
| 02 unrelated sections | P1–P7, P10–P13 (11 pairs) | lowest side 0.05–0.10, every section at most 0.13 | different, all 11 | **kept** |
| 04 citation problems | P5 introduction ↔ literature | 0.20 / 0.20 | not asked | **overruled** |
| 04 citation problems | P6 introduction ↔ conclusion | 0.20 / 0.78 | not asked | **overruled** |
| 03 method/result/conclusion | P15 discussion ↔ limitations | 0.57 / too short | not asked | **overruled** |

### Limits of this check

- **The threshold rests on a small sample.** Unrelated sections shared at most 13% of their topic words, and real ones at least 20%. The margin is narrow, so 15% should be checked again on real student papers.
- **One kind of mismatch is not caught.** A paper whose halves come from two different studies, each half coherent on its own, shares words within each half, so the word check would not confirm.
- **Very short sections are never called "different studies".** The words cannot judge them, so the check leans towards not penalising.

## 13. The formula change: Option A (`scoring-2026-11-29.2`)

Before this version, each area was the **average of two rates**: neighbouring points ÷ neighbouring checks, and far-apart points ÷ far-apart groups. Now each area is **points earned ÷ checks counted**. The four areas, the points per grade, the evidence rules, the pairing rules, the role grouping, the average of the areas, the rounding and the caps did not change. The comparison was approved on 2026-11-29 before the change was made.

**Why.** "Points earned out of points possible" can be read at a glance, and every check weighs the same.

**The exact difference.** For one area, with n neighbouring checks at rate rₙ and g far-apart groups at rate r_g:

```
previous − Option A = (rₙ − r_g) × (g − n) ÷ (2 × (n + g))
```

- **No difference** when n = g, or when both kinds score the same rate.
- **The gap** is always smaller than half the gap between the two rates.

This is checked by `tests/test_score_math.py::test_the_two_formulas_differ_by_exactly_the_documented_amount`.

**What changes in the weighting.**

- **Before:** "flow" (neighbouring checks) and "agreement" (far-apart groups) always counted 50/50.
- **Now:** each kind counts in proportion to how many checks it has. In a paper with 21 neighbouring checks and 11 far-apart groups, flow is 66% of each area, so missing links cost a little more. In a paper with 7 and 8, they cost a little less.
- **Dilution:** many easy far-apart checks could dilute weak flow. **Role grouping** bounds this: at most one far-apart check per role pair, and there are 14 role pairs. Repeating a role pair never changes the score (`test_repeating_one_role_pair_never_changes_the_score`).

**The comparison on 16 papers** (same AI verdicts; uncapped → final):

| Paper | Previous | Option A | Without grouping | Pooled 50-check style |
|---|---|---|---|---|
| 11 BAD operational | 91 → 69 | **92 → 69** | 92 → 69 | 91 → 69 |
| 00 GOOD control | 88 | **91** | 92 | 91 |
| 02 BAD unrelated | 66 | **64** | 64 | 57 |
| 04 BAD citations | 75 | **73** | 73 | 74 |
| 05, 09 PERFECT | 90 | **91** | 91 | 90 |
| 07, 08 PERFECT | 93 | **94** | 94 | 93 |
| B qualitative | 76 | **75** | 75 | 88 → 84 |
| RESYNC (real thesis) | 96 | **95** | 98 | 93 |
| 01, 03, 06, 10, 12, 13 | unchanged | unchanged | unchanged | within 6 |

**Results:**

- **Option A** stayed within 3 points of the previous formula, with no change of band. Every capped paper kept its final score.
- **Without grouping**, papers with many subsections are inflated (the real thesis: 96 → 98).
- **The pooled figure** can be 12 points off (paper B). So Option A keeps grouping and the average of the four areas.

The comparison script is `resync_why_tmp/formula_compare.py` (not part of the app).

**Older reports.** Reports scored with `scoring-2026-11-29` or earlier keep their numbers. The screen and the PDF show the formula they were scored with ("older report: the two kinds counted for half each"), and the version note asks for a new scan to use the current rules.

## 14. A missing link is decided by the whole pair (`scoring-2026-11-29.3`)

> **Superseded 2026-12-09 (documentation note; the text below is kept for history).** The missing-link rule no longer exists. Owner decision 2026-12-09, [section 38](#38-only-cross-section-pairs-are-compared-and-scored-scoring-2026-12-09-owner-decision-2026-12-09): two sections that merely follow each other are no longer compared, so there are no neighbour checks, weak links or linking sentences. Where this section disagrees, section 38 applies.

Before this version, a neighbouring pair was flagged as a missing link when **any one area** was rated below 0.5, even when the AI found nothing wrong and the pair read fine overall. On a real thesis scan, Discussion part 2 → Conclusions (overall 0.58) was flagged because its Operational rating alone was 0.45. Its recommended "linking sentence" was generic.

**The rule now:** a missing link needs the **pair's overall rating below 0.5**. It costs 0.5 in Context, Operational and Logical, because it is about how ideas flow. It does not cost in Numbers & data: whether the figures agree does not depend on a transition. The same test decides the linking-sentence recommendation, so every flagged pair both loses its half point and gets its sentence. (Since `scoring-2026-11-29.7` the half point is lost in Logical Support only: section 19.)

**Effect on the real thesis scan** (same verdicts, rescored):

- **Linking sentences:** 4 pairs had them before, 2 now. Only Discussion part 1 → Methodology part 2 (overall 0.23) and Methodology part 2 → Results part 2 (0.44) remain.
- **Score:** 92 before, 95 now.

**Effect on paper 11:** the same two pairs are flagged (overall 0.496 and 0.495), now in 3 areas each instead of 4. The uncapped score goes from 92 to 93, and the final score stays 69.

## 15. Short parts and whole-section reading (`scoring-2026-11-29.4`, prompt version 8)

**Short parts.** A part with fewer than 40 words (`MIN_LINK_WORDS`), such as "Workload Interpretation" (a heading, one line introducing a
scale, and a table), has too little text to tell whether a transition is missing. Such a pair is never flagged for a missing link and
loses no half point for one. Contradictions are still checked as before. Each pair in the report now carries `words_a` and `words_b`.

**The AI reads whole sections.** Before, the AI review saw only about 3,500 characters of each part: the end of the first and the start of
the next for neighbours, and the start of each for far-apart parts. A problem in the middle of a section could be missed. Now it sees
each part in full up to 9,000 characters (about 1,400 words, which covers nearly every thesis section). A longer part keeps its start,
its middle and its end. Neighbours are still judged on how the first part ends and the next begins, but an inconsistency quoted from
anywhere in either part counts. To keep each request a reasonable size, at most 6 pairs are reviewed per request (was 12). This uses
more of the Gemini quota per scan. Saved verdicts from the old prompt are not reused (prompt version 8).

## 16. Short parts keep the AI review's verdict (`scoring-2026-11-29.5`)

A part under 40 words always gets a very low model rating, because there is too little text to rate. On a real scan,
"Workload Interpretation" (11 words: a heading, one line and a table) → "Attention Design" was rated 0.18 overall. The AI review read
both parts and found no problem. But the safety net for very low ratings (section 7: a pair rated below 0.30 earns its point only once
the same-study check confirms it) used the 0.18 rating as an estimate instead. The pair lost about 0.78 of a point in three areas, and
the cards said "1 pair estimated", although nothing was wrong in the paper.

**The rule now:** when either part has fewer than 40 words, the safety net does not apply and the AI review's verdict stands. Such a
pair is still sent to the same-study check, so a short part that is really about another study is still caught (Critical); only an
unanswered check no longer costs points. Pairs of longer parts are unchanged.

## 17. No rounding up to 100, and reported statistics compared (`scoring-2026-11-29.6`)

**A real thesis scored 100 with a mistake in it.** The abstract reported intrinsic motivation as "F(6, 88.04) = 8.054", the results
section as "F(6, 86.87) = 8.054". The AI review missed it: the line sat in the middle of a 3,300-word results section, which the review
did not see (section 15), and the whole-paper check did not report it either.

**Reported statistics are now compared directly** (`apply_stat_conflicts`), like headcounts: over the whole text of both parts of every
pair. When both parts report the same test (F, t, r, H, U, z, χ²) with the same value (at least two decimals, so a match is no
coincidence) but different degrees of freedom, it is a **Minor** issue in Numbers & data, quoted from both parts. The fix goes in the
shorter part (usually the abstract or a summary, which repeats the results), and asks the student to check which is correct.

**The AI review sees more of a long section.** A part is now read whole up to 20,000 characters (about 3,000 words), up from 9,000.

**100 means nothing lost a point.** The overall score rounds up. On that thesis, (100 + 100 + 98.33 + 100) ÷ 4 = 99.58 would have
rounded up to 100 despite the finding. Now a paper with any lost point gets at most **99** (`PERFECT_SHOWN_BELOW`). Rounding up below 100
is unchanged.

## 18. The general objective is found by its wording (prompt version 10)

"Parts that must agree" compares the objectives with the methodology, results, discussion, conclusion and abstract. Before, a section
only counted as the objectives when its heading said so ("Objectives", "Statement of the Problem", "Purpose"...). A paper that states
its aim inside the introduction or the rationale ("This study aims to...") had no objectives part, so its aim was never compared.

`services/objectives.py` now finds the sentence that states the general objective by its wording, whatever the research type: "the
general/main objective", "the purpose of this study is", "this study aims/seeks to", "it had three objectives", "the research question
was", "this study examined/tested whether", "Objective:". A section headed as the objectives always wins. Results, discussion and
conclusion are never taken as the objective (they report on it), and the abstract only when nothing else states the aim.

- When no section is headed as the objectives, the section that states the objective takes the **objectives role**, so the usual
  must-agree pairs are made with it.
- Every AI pair review is told the objective and asked to report a section that states a different aim, reports on something the
  objective does not cover, or leaves it unanswered where it should answer it.
- The report holds it in `pairing.general_objective` and "What we checked" shows it.

On the 18 saved test papers, the objective was found in all 18 (8 by a heading or the introduction's "It had three objectives", 4 only
in the abstract, the rest in the introduction).

## 19. A missing link costs in Logical Support only (`scoring-2026-11-29.7`)

> **Superseded 2026-12-09 (documentation note; the text below is kept for history).** The missing-link rule no longer exists. Owner decision 2026-12-09, [section 38](#38-only-cross-section-pairs-are-compared-and-scored-scoring-2026-12-09-owner-decision-2026-12-09): two sections that merely follow each other are no longer compared, so there are no neighbour checks, weak links or linking sentences. Where this section disagrees, section 38 applies.

**Three areas showed the same score for one problem.** A nursing thesis scored Context 96.67, Operational 96.67 and Logical 96.67. All
three had 30 checks, and the only points lost were the same two missing links (Rationale of the Study → Theoretical Background, Research
Design → Dry Run Procedure), each charged half a point in all three areas. The four areas measure different things, so one problem
showing up as three identical losses was misleading, and it took three times the points off the overall score.

**The rule now:** a missing link is one problem, about how one part leads to the next, so it costs half a point in **Logical Support
only** (`LINK_AREAS` in `services/v7_scan.py`). Context and Operational only lose points to what the AI quotes in them. On that thesis:
Context 100, Operational 100, Evidence 100, Logical 29 ÷ 30 = 96.67, overall 99.17, shown as 99 (section 17). How a missing link is
decided (overall rating below 0.5, both parts at least 40 words) and its linking-sentence recommendation are unchanged.

## 20. A missing link is a writing tip, not a point lost (`scoring-2026-11-29.8`)

> **Superseded 2026-12-09 (documentation note; the text below is kept for history).** The missing-link tip no longer exists. Owner decision 2026-12-09, [section 38](#38-only-cross-section-pairs-are-compared-and-scored-scoring-2026-12-09-owner-decision-2026-12-09): two sections that merely follow each other are no longer compared, so there are no neighbour checks, weak links or linking sentences. Where this section disagrees, section 38 applies.

**The goal of the score is to check that the parts of a paper agree** (the aims, methods, results, conclusion and abstract say the same
thing). A missing link is about writing: two neighbouring parts with no sentence joining them. The fix is a linking sentence, and a
student could add one and get the half point back without the two parts agreeing any more than before. So it measured style, not
agreement.

**The rule now:** a missing link keeps its point (`LOOSE_LINK_CREDIT = 1.0`). It is still found the same way (overall rating below 0.5,
both parts at least 40 words), still recorded in Logical Support with the rule `loose_link`, and still listed in "To fix" with a
linking sentence to add, marked as a **tip** (`severity: "Suggestion"`). Points are now lost only to a disagreement the AI quoted, a
number or statistic reported two ways, unrelated text the same-study check did not clear, or an AI review that did not finish.

On the nursing thesis of section 19 every area is now 100, and the overall score is 100 (nothing lost a point; the two linking
sentences are still suggested).

## 21. Two mistakes the AI review missed, now found by fixed rules (`scoring-2026-11-29.9`)

The nursing thesis of sections 19 and 20 scored 100, but a manual reading found two real mistakes. The AI pair review did not report
them, so they are now found by fixed rules (no AI), like the headcount and statistics checks. They run on every scan, after the AI
review, so a reused (cached) review never hides them.

**1. A number written in words and in digits that differ** (`apply_words_digits_conflicts`). Theses write numbers twice, as in "two
hundred ninety-two (292)". The thesis said "one thousand ninety-three (1,081) students"; Slovin's formula gives its 292 sample only from
1,081, so the words were wrong. Both numbers are in one sentence of one section, which the section-pair checks cannot see, so every
section is read for it. A mismatch is a **Minor** issue in Numbers & data, recorded on the first pair that holds the section. The fix keeps
the digits (what the calculations use) and rewrites the words, and asks the student to check which is right. Words that are not one
well-formed number ("four three") are ignored. On the 18 saved test papers and the thesis, 36 numbers written both ways agreed and the
one mismatch was the real one.

**2. An effect claimed in a correlational study** (`apply_causal_claim_conflicts`). A correlational design shows that two things are
related, not that one causes the other. The thesis title said "Leadership Styles ... and its Effects on the Learning Engagement" and the
summary "how instructors' leadership styles affect students' learning engagement", while the methods said "descriptive-correlational"
and the conclusion "the weak relationship did not establish causation". The rule fires when:

- a methodology section says **correlational**, and no methodology section describes an experiment (experimental, quasi-experimental,
  randomized, pre-test/post-test, control or treatment group); and
- the title (the first line of the first section, in capitals) or a sentence about **this study** in the abstract, objectives,
  conclusion or introduction says "effect(s) of/on", "impact(s) of/on", "affect(s)" or "affected", and is not negated ("did not").

It is a **Moderate** issue in Logical Support (a claim the design cannot support), quoting the claim and the methods sentence, so the
score is capped at 84. At most 2 claims are reported (the title or objectives first, then the conclusion), because one wording mistake
repeated in every chapter is one thing to fix. The fix rewords the claim as a relationship ("its effects on" becomes "its relationship
with", "affect" becomes "relate to"). None of the 18 saved test papers triggered it.

**Each finding on its own pair.** A finding is recorded on a pair, and the report shows one card per pair. The effect claim goes on
the pair of the claim and the methods; a number written two ways goes on a pair of its section that holds no other finding
(neighbouring pairs first). Before, both landed on Abstract ↔ Research Design and the card showed one finding's heading with the
other's quotes.

## 22. A fixed cost per problem, and what the test set showed (`scoring-2026-11-30`)

**Why the scores looked like 100 for every paper.** An area was the checks that passed ÷ the checks made. A paper has 14 to 90 section
pairs, so one Critical contradiction cost its area 1/14 to 1/90: the areas read 93 to 99 next to an overall score capped at 69, and a
paper with one serious problem looked almost perfect area by area. On the planted-error test set (3 real Philippine papers, each with
one copy per area that changes one sentence), every planted error was found, but each area only fell to about 93.

**The rule now:** every area starts at 100, and every verified problem costs a fixed amount, however long the paper is
(`PROBLEM_COST` in `services/v7_scan.py`):

| Grade | Cost to its area |
|---|---|
| Critical | 30 |
| Moderate | 15 |
| Minor | 5 |

- A problem is charged once: the same quoted sentence found by several pairs is one problem (`same_issue`, section 6).
- Far-apart pairs are still grouped for the count of checks shown in "What we checked", but a problem inside a group costs even when
  another pair represents the group: grouping only stopped many subsections from inflating the number of checks, which no longer
  sets the cost.
- A check the AI could not judge (`ai_failed`, `subject_not_checked`) is not a verified problem, so it keeps the old proportional
  estimate: it costs the share of one check that the model's rating says it lost. A document of unrelated sections still scores low.
- An area cannot go below 0. The overall score is still the average of the areas, rounded up, at most 99 when any area lost points,
  and capped at 69 / 84 by a Critical / Moderate finding.
- The report keeps `points` (earned / total) for "What we checked", and adds `penalty` and `deductions` (each problem and its cost).
  The score explanation shows "100 − 30 (Critical) = 70%".

Example: the planted aim mismatch in `comm_context` used to give Context 92.86; it now gives Context 70, and the overall is capped at 69.

**Three more things the test set showed.**

1. **Whole Results paragraphs were thrown away.** Ingestion removed every line starting with "Table" or "Figure" and a number, to
   drop captions. Theses start the interpretation of each table that way ("Table 2 shows the bivariate correlations..."), so those
   paragraphs, and the figures in them, never reached the scan. Now only a caption line goes: one of 30 words or fewer with no verb
   such as shows, presents, reveals or indicates (`strip_document_noise` in `services/ingestion.py`).
2. **A result above p = 0.05 called significant** (`apply_significance_conflicts`): "Self-awareness was significantly correlated
   with ... working status (t = 2.66, p = 0.088)". A sentence that calls results significant, reports a p-value above 0.05 and says
   nothing that sets that result apart ("not", "but", "except", "approached", "trend"...) is a **Moderate** issue in Numbers & data.
   The fix moves that result out of the list and reports it as not significant.
3. **Effect claims without "this study"**: the abstract (from the sentence naming the study or its aim) and the conclusion speak for
   the study, so their sentences are read too: "a graduate's score on the licensure exam has an impact on their success" in a
   correlational study is now found. Sentences about other work ("et al.", "(2020)", "previous studies") and hedged ones ("may",
   "should", "future", "how", "whether") are left out.

None of the new rules fired on the 30 other saved and test papers.

**Progress bar.** The bar was a curve over time only, so a two-minute scan stood near 30% and then jumped to 100%. The status of a
running scan now carries `progress` (0-99) from its real steps: reading 3, parsing 8, model rating 15, AI review 35 to 90 (moved by
each AI request against the expected number), scoring 92, saving 97 (`services/scan_progress.py`).

## 23. Objective first, stricter AI findings, and where each finding came from (`scoring-2026-11-30.2`)

**Objective-first check** (`services/objective_trace.py`, `apply_objective_conflicts`). A paper is consistent when it answers what it set
out to study. Before any pair is judged, the paper's aims are read:

- the general objective (section 18), when it is a whole sentence stating this paper's aim, in the abstract, objectives or introduction;
- the aim stated in the abstract;
- every numbered specific objective or sub-problem, with its sub-items ("1. What is the profile ... in terms of: 1.1 gender; 1.2 age;
  ..."). A line that wraps is joined to its item; the list stops at the hypotheses, scope or definitions.

The key terms of each aim are its content words: question words, research verbs ("determine", "assess"), number words and the names of
places and institutions (a capitalised word inside the sentence) are left out. A profile variable also counts when the paper reports its
values: "female" answers "gender", "single" answers "marital status" (`VALUE_WORDS`). Each aim is looked for in the Methodology, the
Results and Discussion, and the Conclusion: a short aim (1-2 terms) needs all of them, 3 terms two of them, a longer aim 40%.

An aim found in neither the Results/Discussion nor the Conclusion is a **Moderate** issue in Context Alignment. The finding quotes the aim,
sits on a pair of the aim's part and a results part, and its card says what to do ("Report what the study found about ... or remove it
from the objectives"). The Methodology is traced and shown, but never flagged: it says how the study was done, not the outcome words of an
aim. The whole trace is kept in `pairing.objective_trace` and shown in "What we checked" as a table (objective × Methods / Results /
Conclusion), so the basis of the check can be read and defended.

Tested on 33 papers: the nursing thesis's 22 objectives and sub-items all trace; the only two flags are real (an aim about
gamification with results about wine tasting; an app study whose results never mention the app).

**Stricter, still quoted, AI findings** (`services/v7_explain.py`, `explain_flow`; prompt version 11):

1. **The AI's own area.** An AI finding is charged to the area the AI named for it (aims, methods, numbers or claims). Before, it went to
   whichever area the model happened to rate lowest for the pair, so a conclusion overclaiming its results could cost Operational
   Alignment. The model's weakest area is only the fallback when the AI names none.
2. **A finding the recheck misses is lowered, not dropped.** Every AI finding gets a second review. When the second review does not find
   it, the finding is lowered one grade (Critical to Moderate, Moderate to Minor), and only an unconfirmed Minor is dropped. Before, a
   real, quoted problem counted only when two AI answers agreed.
3. **A near-exact quote stands.** A finding whose quote differs from the paper by a word or a comma (at least 85% alike to one sentence,
   or wholly inside it) is kept and shown with the paper's own sentence. Before, it was dropped as "not quoted".

**Where each finding came from.** Every recommendation carries `found_by`, shown on its card: the fixed rule that found it (objective
trace, headcount, statistics, number in words and digits, p-value, design check), marked "a fixed rule, the same on every scan", or
"AI review of the two parts, quoting the paper". The score explanation already lists what each problem cost (section 22).

## 24. A missing link costs 3 points again, and a structured abstract stays one abstract (`scoring-2026-11-30.3`)

**Why the change.** With fixed costs (section 22), only quoted contradictions lost points, so on most papers only one area moved and every
other recommendation was a missing link that cost nothing. A missing link is a coherence problem: the reader cannot follow how one part
leads to the next. It is not a contradiction, so it costs less than a Minor one.

**The rule now** (`LINK_COST`, `MAX_CHARGED_LINKS` in `services/v7_scan.py`):

- each missing link costs **Logical Support 3 points** (a Minor contradiction costs 5);
- at most **3** are charged, the weakest-rated first; any more are still listed with their linking sentence but cost nothing, so a paper
  split into many short parts is not crushed by them;
- it never triggers the 84 or 69 ceiling, which belongs to Moderate and Critical findings;
- it shows in the area's formula as "100 − 3 (Missing link) = 97%" and on its card as "Missing link (−3 points, Logical Support)".

**Never after an Abstract** (`link_expected`). An abstract is a summary that stands on its own; no paper writes a sentence joining it to
the Introduction. On paper 11 the Abstract → Introduction pair (overall 0.496) was a "missing link"; it no longer is. Its other one,
Discussion → Conclusion (0.495), costs 3: Logical Support 97, average 91.75, shown as 92 before the Critical ceiling of 69.

**Structured abstracts** (`ManuscriptParserService._fold_structured_abstract`). A PLOS ONE paper (Anbesaw et al. 2023) has an abstract
with the subheadings Background, Methods, Results and Conclusion. They were read as the paper's own Methods, Results and Conclusion, so:

- the scan compared the abstract with its own parts and flagged three missing links inside it (Abstract → Methods, Methods → Results,
  Conclusion → Background);
- the abstract was never compared with the paper's real Methods.

Now short parts (300 words or fewer) that follow the Abstract in the usual order (background, aims, methods, results, conclusion), ending
with results or a conclusion, are joined back into the Abstract when the paper then starts over (its Background, Introduction or Methods
comes next). On 163 local test files only that paper is changed. Rescanned, its three false missing links are gone and a real mistake
appears: the abstract reports **940** articles found, the Methods **935**, and then "making the total ... 930" (Critical, Evidence).


## 25. Papers whose parts were hidden, and results with no method (`scoring-2026-11-30.4`)

**What happened.** A Frontiers journal paper (Olvido et al. 2024) converted from PDF to Word scored **100 with nothing to fix**. The
converter keeps each printed line as "left column, a tab, right column", so its headings were glued to the other column's text ("3
Results <tab> examination (Table 4) accounted for ..."). Only 3 parts were found, 2 pairs were checked, and the AI had nothing to
compare. The paper claims an effect from a correlational design, which a full reading finds.

**How the paper is read now** (`services/parser.py`):

- **Two columns joined by tabs** (`_unweave_columns`): when at least 25% of a file's lines, and at least 100 lines, hold 4+ words on
  both sides of a tab, each run of such lines is put back as its left parts, then its right parts. Converted two-column papers: 28-39%
  of lines; all other local files at most 19% or a handful of lines.
- **A heading sharing its line** with the other column's text gets a line of its own (`_split_column_headings`).
- **Numbered sentence-case headings** ("5 Conclusion and recommendations") are found when the line starts with a section word.
- **Not a heading**: a citation in brackets ("(TIMSS 2019 International Results ...)"), a line cut mid-sentence ("... ratings for")
  and a section word followed by a hyphen ("Results-based").
- **Numbering that goes back** ("2 Methodology" then "1.2 Statement of the problem") is a page read out of order: the lower heading is
  kept as text.
- **An abstract with no heading** (the long paragraph just before "Keywords" in the front matter) becomes the Abstract.

On 163 local files, 11 change, every one for the better (fake headings removed, or real Methods, Results, Discussion, Conclusion and
Abstract found); no capstone changes. The teachers paper goes from 3 parts and 2 pairs to 7 parts and 19 pairs.

**Results with no method** (`apply_missing_part_conflicts`, Moderate). A paper that reports Results but has no Methodology part
**and** fewer than 3 method words in all of it (participants, respondents, sample, questionnaire, instrument, interview, procedure,
research design, data were collected) cannot show how its results were obtained (Operational Alignment). Results with no Discussion
or Conclusion **and** no concluding or recommending words in the last third of the paper never answer the objectives (Context
Alignment). The content test keeps a PDF whose headings were not found from losing points for parts it has; a proposal (no results
yet) is never flagged.

**The design check** also reads a design sentence outside the Methodology when no Methodology part was found ("The
descriptive-correlational design has been used ..."), never in the Introduction, where other studies are described.

Rescanned, the teachers paper scores **84**: Logical Support 85 for the abstract's "a graduate's score on the teacher licensure exam has
an impact on their success" in a correlational study (Moderate, capped at 84).

## 26. Main parts only, every neighbour, a stricter Minor review, and findings in paper order (`scoring-2026-11-30.5`, prompt 12)

> **Superseded 2026-12-09 (documentation note; the text below is kept for history).** Only its statement that every neighbour pair is rated no longer applies. Owner decision 2026-12-09, [section 38](#38-only-cross-section-pairs-are-compared-and-scored-scoring-2026-12-09-owner-decision-2026-12-09): two sections that merely follow each other are no longer compared, so there are no neighbour checks, weak links or linking sentences. Where this section disagrees, section 38 applies.

**Only the main parts are compared** (`MAIN_PART_ROLES`, `MIN_PART_WORDS`, `MIN_OTHER_PART_WORDS` in `services/v7_scan.py`). A part
needs 15 words when it is a main part (Abstract, Introduction, Objectives, Literature, Methodology, Results, Discussion, Conclusion,
Recommendations, Limitations) and 40 words otherwise. What this leaves out on the local test files: table labels ("Variables r-value
p-value interpretation", 11 words; "Workload interpretation", 11 words) and short statements (funding, consent, data availability).
Their findings were noise: they say nothing another part must agree with.

**Every neighbour pair is rated** (`pairing.rule_pairs_to_rate`). Each part is compared with the part right after it, from the first
to the last; a neighbour pair the model worker did not return is rated by the API, so none is skipped.

**What the student sees** ("What we checked"), in the order of the paper:

1. **Part by part, in order**: each part with the next one.
2. **Checked against your objective**: the objectives with the Methodology, Results, Discussion and Conclusion, in that order.
3. **Other parts that must match**: for example the Methods and the Results, or the Abstract and the paper.

**"To fix" runs in the order of the paper**: each card is placed by where its quoted sentence is (the section, then how far into it),
and numbered ("2 of 5"), so "Show me where" moves forward through the paper. The severity is still on every card.

**A stricter Minor review** (`services/v7_explain.py`, prompt version 12). The AI rules said "assign None whenever the text flows
logically", "only flag an issue if there is a direct, undeniable contradiction" and "if it makes sense, pass it", which cancelled the
rule that a thesis always holds small differences: on the test papers every pair came back "None". Now a Critical or Moderate issue
still needs a direct, quoted contradiction, but a Minor issue needs only a real, quotable difference: the same thing named differently,
a figure that differs, a result described more strongly in one part than the other shows, or a claim beyond what the other part supports
(a conclusion about all students from one school's sample). Quotes must still be word for word, and the second review still drops a
Minor it does not confirm.

**A result that is not significant, read as a relationship** (`apply_nonsignificant_claim_conflicts`, Minor, Numbers & data, at most
2): "a weak negative correlation (r = -0.221, p = 0.448), suggesting that study strategies had a small inverse link". On about 160
local files it finds exactly the 2 such sentences of one student paper, and none in the published papers.

## 27. Continued tables and database table descriptions join their part (`scoring-2026-11-30.6`)

A capstone's data dictionary ("RECOMMENDATION", "INCONSISTENCY cont'd": "The Recommendation table stores suggested improvements ...")
and a continued table in the literature review ("Comparative Matrix Summary Cont'd") were read as parts of their own. Their headings
gave them the Conclusion role, so the AI compared a database table with the Results and Findings, and flagged it.

Now a part whose heading says it continues ("cont'd", "continued", "(cont.)") or whose text describes a database table ("The ...
table stores", or column keys and types) is joined to the part before it (`continues_previous_part`): its text is still read, as
part of the Database Design or the Related Studies, but it is not compared on its own. On the local test files only capstones with a
data dictionary or a continued table change; no journal paper does.

## 28. Tables, figures and lists are supporting context (`scoring-2026-11-30.7`, prompt 13)

Linking sentences were suggested after a data-dictionary entry ("The Payment Transaction table stores credit purchase records ...")
and after a user guide's list ("4. Scroll to read the rest of the manuscript." then "1. The tag shows which two sections ..."). No
reader needs a sentence there. For every kind of manuscript (research papers, theses, capstone and system documents):

- **No missing link where two parts meet in structured content** (`structured_edge`): when the first part ends, or the next begins,
  with a list item, a table row, a caption, a database table description or a sentence introducing a figure or table, the pair is
  not a missing link and no linking sentence is asked for. On the local test files this is 135 of 874 neighbour boundaries.
- **Advice that only rewrites a table description or a figure introduction is dropped** (`senseless_recommendation`).
- **The AI is told** (rule 12) to treat captions, labels, table and figure titles, the sentences that introduce or describe a table,
  figure, diagram, screen or data dictionary, step-by-step instructions and list items as supporting context; to report them only
  when they take part in a real contradiction (for example a table description with a different sample size from the Methodology);
  and to leave out stylistic, formatting or trivial observations.

## 29. Supporting text is filtered from what is read, not whole checks (`scoring-2026-11-30.8`)

**What 30.7 got wrong** (found on review, 2026-12-01):

1. It skipped the whole neighbour check (no missing link could be found) when a part ended or the next began with a list, a table row,
   a caption or a table description, even when the research prose around it needed a connection. It also fired on a line with a single
   database word ("not null").
2. It dropped any advice on a sentence starting "Table N" or "Figure N", including a results sentence such as "Table 2 shows that 45%
   of the respondents ...".
3. Captions and data-dictionary lines were still in the text the model and the AI read, which is where the irrelevant findings came from.

**The rule now** (`descriptive_line`, used by `clean_analysis_text` and `senseless_recommendation`): a line is taken out of what is read
when it is supporting text with no research claim of its own:

- a **data-dictionary entry** ("The User table stores account and profile information ...", a line of columns with keys and types);
- a **figure, diagram, illustration or screen description** ("The following figures presented here are the User Interface Design ...",
  "The figure above illustrates ...");
- a **bare caption title** ("Table 1. Characteristics of studies on depression ...").

A line is only taken out when it is whole (it ends a sentence or its paragraph; a PDF line cut mid-sentence is kept), when it is at most
60 words (a long paragraph that opens with "Figure 4 presents ..." and then explains the system's modules is research content and is
read), and when it carries no research figure ("Table 2 shows that 45% ..." and every "Table N shows ..." sentence of the Results are
kept). The pairs themselves are unchanged: every neighbour pair and every must-match pair is checked on the text that is left, a
missing link between two parts' prose still costs 3 points, and a part left with nothing to compare is not compared (no deduction).

On the local test files the filter takes out data-dictionary entries and interface or diagram descriptions in the capstones, and at most
one bare caption title in a journal paper; no results sentence of any journal paper is touched.

Tests: `tests/test_relevance_filtering.py` covers the ten cases of the review (caption, illustration description, data dictionary,
prose next to a technical part, a real objectives-conclusion contradiction, a methodology mismatch, a numeric disagreement, a pair mixing
prose and captions, insufficient evidence, one problem charged once) and that a results sentence about a table is never filtered.

## 30. No missing link asked of a design-description part (`scoring-2026-11-30.9`)

> **Superseded 2026-12-09 (documentation note; the text below is kept for history).** The missing-link rule no longer exists, so this exception has nothing to apply to. Owner decision 2026-12-09, [section 38](#38-only-cross-section-pairs-are-compared-and-scored-scoring-2026-12-09-owner-decision-2026-12-09): two sections that merely follow each other are no longer compared, so there are no neighbour checks, weak links or linking sentences. Where this section disagrees, section 38 applies.

A linking sentence was suggested between Analysis-Design Phase (a use case diagram walked through) and User Interface Design (its
screens described one by one): "These system requirements and architectural diagrams directly shape the visual layout ...". Such parts
describe an illustration, so a sentence joining them helps no reader. A part whose heading names a design artefact (`DESIGN_PART`:
user interface, storyboard, wireframe, use case, data flow diagram, ERD, data dictionary, database or network design, system
architecture, functional decomposition, flowchart, context diagram, site map) is not asked for a missing link; the pair is still
reviewed for contradictions. On the local test files only capstone design subsections are affected; no journal paper is.

The report also changed: the "What we checked" tab is called "Pairings", and a missing-link card with no suggested sentence has "Show
me the end of ..." and "Show me the start of ..." buttons.

## 31. Every point lost has a recommendation (`scoring-2026-12-01.1`)

A report lost 4 x 5 points to four Minor problems but showed one card in "To fix". The AI had graded four pairs, but the advice for
three of them was left out afterwards: it quoted supporting text (a diagram, screen or data-dictionary description, a label or
caption), a sentence that is not in the part, or a sentence another card already shows. The grade still cost points, so the score
named problems the reader could not see or fix.

Now the grade is tied to what is shown (`flatten_explanations`):

- A graded pair with at least one recommendation shown is charged as before.
- A graded pair whose only advice repeats a sentence already shown for another pair is the same issue: status `same_issue`, not
  counted again.
- A graded pair with no recommendation left to show is not a problem in the argument: its grade is withdrawn (`severity` "None",
  the AI's grade kept in `advice_filtered`), its findings are dropped, and its checks pass with rule `advice_filtered`. It costs
  nothing and sets no score cap. The scan log still reports the AI's own grades.

So "Where points were lost" and "To fix" always list the same problems (missing links excepted: each charged missing link has its
own linking-sentence card).

## 32. Points over checks again; weak neighbours lose points in every area (`scoring-2026-12-01.2`)

> **Superseded 2026-12-09 (documentation note; the text below is kept for history).** Only the weak-neighbour (loose link) part no longer applies; points over checks stays. Owner decision 2026-12-09, [section 38](#38-only-cross-section-pairs-are-compared-and-scored-scoring-2026-12-09-owner-decision-2026-12-09): two sections that merely follow each other are no longer compared, so there are no neighbour checks, weak links or linking sentences. Where this section disagrees, section 38 applies.

Owner decision 2026-12-01: with a fixed cost per quoted problem (sections 24-31), an area with nothing quoted always showed 100. The
area score is points earned / checks counted again, as in `scoring-2026-11-29.6` (sections 10-12): a check earns 1 point when the parts
agree, Minor 0.5, Moderate 0.25, Critical 0; far-apart pairs with the same two roles are one check at their lowest result; the overall
is the average of the areas, capped at 69 (Critical) and 84 (Moderate). The fixed-cost rules are kept on branch
`scoring/fixed-cost-2026-12-01`.

A neighbouring pair the model rates below 0.5 for an area, with nothing quoted, is weakly connected there and that check earns its
rating (at most 0.5), in every area, Evidence Consistency included where both parts hold figures (the rule of 3031d10, 2026-11-25).
It is charged once, through its ratings: there is no separate missing-link cost. A part after a standalone Abstract and a
design-description part are never asked to link (sections 24 and 30). Each weak pair has a card in "To fix" naming the weak areas.

Kept from the later rules: what is compared and read (sections 25-30) and "every point lost has a card" (section 31). "Where points
were lost" shows each loss by its severity (Critical, Moderate, Minor, Weak link), not its points.

Paper 11 (section 10) now: Context 95.71, Operational 87.97, Evidence 100, Logical 95.51; uncapped 95, capped at 69 by the Critical
finding in P2. On 19 saved scans, areas at 100 went from 28 of 75 to 12 (from 18 of 57 to 3 outside Evidence Consistency).

## 33. Every deduction has a visible card; a link reads like an upload (`scoring-2026-12-02.1`, audit 2026-12-02)

A scan of the team's own manuscript showed Logical Support losing points to two pairs with one card in To fix. Reproduced on
the DOCX: the backend produced recommendations for both pairs (P43 Related Literature -> Related Studies, P44 Related Studies ->
Research Methodology), and the report hid P43's.

1. **The report hid prose as "table content".** `quotesTable` (frontend `src/lib/tableContent.ts`) treated any sentence that
   contained a table cell of 8+ characters as quoting the table. Data-dictionary cells such as "manuscript", "platform" and
   "recommendation" made it hide 624 of the paper's 1,045 prose sentences (29 of 35 in Related Studies), so their findings cost
   points with no card. A sentence now counts as table content only when it is a cell or row, lies inside a cell, or contains a
   cell of 6+ words (100 of 1,045 left, nearly all table text the reader turns into lines).
2. **The backend drops what the report would hide.** Advice whose sentence exists only inside table rows ("a | b | c") is dropped
   (`quoted_only_in_table`), so by section 31 its problem is withdrawn instead of costing points with no card.
3. **A card names the weak link of its own pair.** A pair with a Minor/Moderate/Critical card that is also a weak link in other
   areas says "Also a weak link: Logical Support", so the -3 of that weak link is explained on the same card.
4. **A Google Docs link reads like an upload on every platform.** The web app downloads a link's Word export and uploads it; a
   link sent as a link (the mobile app, the API) used only the Word text, without its paragraph styles or the saved sections. It
   now goes through the same upload path (`google_doc_payload`), with Google's plain-text export only as the fallback.

Still different by nature: a Google Doc's Word export is Google's own conversion, not byte-for-byte the Word file it was made from,
so a link and an upload of the "same" paper can differ slightly in text; any text difference gives the pairs new fingerprints and
a fresh AI review.

## 34. No score caps; the remaining lost points without a card (`scoring-2026-12-02.2`, audit 2026-12-02)

**No caps (owner decision 2026-12-02).** A test paper scored areas of 100, 100, 80 and 100 (average 95) but 69 overall, because one
Critical finding capped the overall at 69. That read as a contradiction, so the caps are removed: the overall is the average of
the areas, rounded up (at most 99 when anything lost a point). A Critical finding costs its own check (0 of its share) and so its
area. Reports made before this version still show the cap they were scored with.

**Lost points that still had no card:**

1. **A same-study mismatch** (two parts about different studies, `apply_subject_check`) was graded Critical with no recommendation,
   so section 31 withdrew it: a real mismatch cost nothing. It now has a note card ("Make B report on the same study as A").
2. **A whole-paper conflict with no rewritten sentence** (`full_check._add_finding`) had no recommendation either and was
   withdrawn the same way. It now has a note card ("Make this sentence agree with ...").
3. **A pair that lost points on an estimate** (the AI review or the same-study check did not answer, so the model's rating was
   used) had no card, and To fix listed it nowhere while other cards existed (the "weakest connections" list appears only when
   there are no cards). It is now listed under "could not be fully checked by the AI".

So in To fix every pair that lost points is a card (a quoted problem, a weak link) or a not-fully-checked entry.

## 35. More heading words for the parts that must agree (`scoring-2026-12-02.3`)

The objective or purpose is compared with the methodology, results, discussion and conclusion (the Cross-Section Pairs). Those
pairs exist only when the parser knows which part each section is, and many headings used by other kinds of research were not
known ("General Objective", "Hypotheses", "Respondents", "Key Informants", "Emergent Themes", "Concluding Remarks").

- `services/parser.OTHER_WORDING` lists other wording for the five parts, across quantitative, qualitative, developmental
  (capstone), experimental and review papers.
- Such a heading counts only when it is the **whole** heading, has writing under it, and the paper has **no section of that part
  under the usual words**. A paper that was already read well keeps its sections, pairs and score; text under an extra
  sub-heading is still read as part of the section above it.
- "Concluding Remarks", "Final Remarks" and "Closing Remarks" are always the conclusion. "Data Analysis Procedure" is part of the
  methodology, not the results.
- Checked on 120 manuscripts on 2 December 2026: none changed its sections, roles or far-apart pairs.

The report no longer lists "Objective Pairs" apart: they are shown in Cross-Section Pairs, objective first. Nothing about how
they are scored changed.

## 36. A check earns only 1.0, 0.5, 0.25 or 0.0 (`scoring-2026-12-02.4`, owner decision 2026-12-02)

Before, a check that rested on the model's rating earned the rating itself: a weak link rated 37% earned 0.37, one rated 30% earned
0.30. The formula shown on each card then held values that are not in the rulebook. Now every check earns one of four credits:

| Credit | When |
|---|---|
| 1.0 | Perfect: the parts agree (the AI found nothing to quote, or the model rated the pair 0.95 or more). |
| 0.5 | Minor: a small quoted difference. A weak link, unfinished review or unconfirmed subject whose rating is 0.375 up to 0.5. |
| 0.25 | Moderate: a quoted mismatch. A weak link, unfinished review or unconfirmed subject whose rating is 0.125 up to 0.375. |
| 0.0 | Critical: a serious quoted contradiction. A weak link, unfinished review or unconfirmed subject whose rating is under 0.125. |

`rating_credit` in `services/v7_scan.py` is the one place a rating becomes a credit: the nearest of 0.5, 0.25 and 0.0 (a tie goes
to the lower credit). It applies to the three rules that rest on a rating: `loose_link`, `ai_failed` (rating under 0.5) and
`subject_not_checked`. A rating of 0.5 or more still passes with 1.0 and never comes here. Graded contradictions are unchanged.

An area is still the points earned out of the checks counted, so a weak link now costs about a half, three quarters or the whole of
its share (a rating of 0.4, 0.3 or 0.1) instead of a share that moved with every thousandth of the rating. Papers with weak links
score slightly differently: a link rated 0.45 earns 0.5 instead of 0.45, and one rated 0.30 earns 0.25 instead of 0.30. A report
keeps the rules it was scored with.

On the real paper 11 (13 pairs), the three weak links of P13 were rated 0.4169, 0.4356 and 0.442; each now earns 0.5. The areas
move from 95.71 / 87.97 / 100 / 95.51 to 96.15 / 88.46 / 100 / 96.15, what P13 cost the overall score from 3.28 to 2.88, and the
overall stays 95. The paper 11 examples in sections 11 and 32 are the figures of the version they describe.

## 37. No advice under a description, a table or a diagram (`scoring-2026-12-02.5`, owner decision 2026-12-02)

A card in "To fix" must be about the argument of the paper. Text under a part that only describes or shows something (a description of a
tool or screen, a table, a diagram, a figure, a chart, a matrix, a screenshot) is supporting material: rewriting it fixes nothing about
whether the parts of the paper agree.

- `SUPPORTING_PART` in `services/v7_scan.py` matches a section heading that **ends** with description(s), table(s), diagram(s), figure(s),
  chart(s), graph(s), matrix, illustration(s), screenshot(s), wireframe(s) or mock-up(s), or that **starts** with Table, Figure, Diagram,
  Chart, Graph, Illustration or Screenshot ("Turnitin description", "Comparative Matrix", "Use Case Diagram", "Table 3 Profile of the
  respondents"). "Description of the Respondents" is not one: the word must end the heading.
- No recommendation is kept whose section is such a part, and none whose sentence opens with a "Description:" label. This applies to the
  AI's advice and to the fixed rules.
- `link_expected` is false when either part is one, so no linking sentence is asked for and a loosely linked pair next to it costs nothing.
- Existing rules stay: a sentence found only in a table row, a caption, a figure or diagram description and a data-dictionary entry are
  never advised (section 31).
- A pair whose advice is all removed this way loses nothing and is not listed (the rule of section 33: every point lost has a card).

## 38. Only cross-section pairs are compared and scored (`scoring-2026-12-09`, owner decision 2026-12-09)

Owner decision (the owner's words: "only the cross section should show now, no more neighbouring, so not just hiding but removing the neighbouring"). Pairing rules: `pairing-2026-12-09` (`docs/PAIRING.md`).

- **What is removed.** A pair of two sections that merely follow each other (`pair_type: "neighbour"`) is no longer rated, kept, reviewed by the AI, scored, recommended on, stored or shown. The Modal worker was not redeployed and still returns them; the API drops them after the worker call. The `flow` part of every category, `flow_score`, the neighbour counts, the lowest-neighbour logic, the `loose_link` and `subject_not_checked` rules, the weak-link cards and the linking sentences ("bridges") are gone.
- **What stays.** Every check earns 1.0, 0.5, 0.25 or 0.0; no score caps (`SCORE_CAPS = ()`); pairs are grouped by role pair and count once, at their lowest credit; Numbers & data is N/A when no pair holds figures; the overall is the average of the applicable categories, rounded up.
- **The score now.** A category is the points its cross-section checks earned over the cross-section groups counted, times 100. There is no second kind of check, so `score_breakdown.dimension_breakdown[...]` has `cross` but no `flow`.
- **A role pair next to each other** (for example results then conclusion) is still a cross-section pair; the API rates it itself on the start of both sections. With no section role recognised, only pairs that do not follow each other are compared. A finding inside one section goes on a cross-section pair that section belongs to; a section that is in no such pair has none.
- **Section selection** still applies: a pair is checked only when both its sections are chosen; fewer than two sections that belong to a pair give a clear message.
- **Scores change on purpose.** Paper 11 (the recorded paper) scored 95 with its 13 pairs under `scoring-2026-12-02.5` (context 96.15, operational 88.46, evidence 100, logical 96.15) and scores 97 with its 7 cross-section pairs (context 100, operational 85.71, evidence 100, logical 100). Both results are kept in `tests/fixtures/score_regression_golden.json`.
- **Old saved reports** keep the score they were saved with; the web app shows them without their neighbour pairs, so their pair lists no longer add up to that stored score.
- **Calibration.** Nothing here touches `CALIBRATION` (it only fills the legacy `dimensions` field).

## Template uploads (not part of the score)

A template may be at most 5 MB and is refused when it is a written paper: 2 or more paragraphs of 40 or more words that make up
at least 20% of its words. It must still have Methodology and two other research headings. The web app checks this itself
(`src/lib/templateCheck.ts`); other apps ask `POST /api/templates/check` (`services/template_check.py`). Scan requests carry only
the template's headings, so an app that does not call the check is not protected by it.

