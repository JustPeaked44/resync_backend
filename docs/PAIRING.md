# How Resync pairs sections

Rules version: `pairing-2026-12-09.2` (stored in every report as `pairing.rules_version`).
The code is in `services/pairing.py`, `services/v7_scan.py` (`comparable_sections_report`, `select_pairs_to_explain`) and `services/v7_logic.py` (the model worker).

## Who does what

| Component | What it does | What it does NOT do |
|---|---|---|
| Parser (`services/parser.py`) | Finds the sections and gives each a role (abstract, introduction, objectives, literature, methodology, results, discussion, conclusion) from its heading. | It does not compare sections. |
| Pairing rules (`services/pairing.py`, `v7_logic._select_pairs`) | Decide which pairs of sections are compared. | They are fixed rules, not a model. |
| spaCy (blank English model with a sentence splitter) | Splits text into sentences, so the compared text starts and ends on a sentence. | It does **not** choose or pair sections. |
| PyTorch model (MultiHeadMiniLM v7) | Rates every compared pair from 0 to 1 in four categories. | It does not choose which pairs exist. |
| Gemini | Reviews the pairs the model rated below 0.95, the key far-apart pairs and every pair the user added, and quotes any real inconsistency. | It does not choose pairs. |
| MPNet (all-mpnet-base-v2) | Feeds only the advisory AI-text indicator. | It plays no part in pairing or the coherence score. |

## Step 1: which sections are compared

`comparable_sections_report()` keeps a section only if it is real argument text. Every section left out is listed in `pairing.excluded_sections` with its reason:

- **Reference list.** Its entries go to the citation audit instead.
- **Front or back matter.** This covers acknowledgements, dedication, contents, lists of tables or figures, appendices and similar.
- **Too little text.** The section has fewer than 5 words left after page numbers, table rows and repeated headers are removed.
- **Not sentences.** The section is mostly table rows or diagram labels.

## Step 2: which pairs are compared

**Every section is paired with every other section, as cross-section pairs** (owner decisions 2026-12-09, `pairing-2026-12-09.2`, `scoring-2026-12-09`). When the person chooses sections before scanning, every chosen section is paired with every other chosen section and only those appear in the results. When no choice is made, every comparable section is paired with every other one. There are no neighbour pairs: two sections that sit next to each other are an ordinary cross-section pair, never typed, listed, scored or shown as a neighbour pair, and the neighbour pairs (`pair_type: "neighbour"`) of earlier versions are gone (an old saved report is shown without them). The model worker on Modal was not redeployed and still returns neighbour pairs and only the role pairs, so the API drops the neighbour pairs after the worker call and rates every other pair itself, a few at a time (`main._apply_pair_overrides`).

**Many sections.** Every pair is compared only up to `ALL_PAIRS_LIMIT` pairs (default 60, about 11 sections). A paper or a choice with more pairs than that compares only the important ones: the fixed role pairs whose basis below is "literature" (JBI, CASP, Morse et al., Maxwell and Loomis), which includes the objective's pairs with Methodology, Results, Discussion and Conclusion. The pairs that are only a design decision (the Abstract and Introduction pairs) are left out. A paper where no role is recognised keeps every pair, because nothing can be called important. The pairs left out are listed as not compared.

**Order of importance.** The pairs are looked at, reviewed by the AI and listed in this order: first the pairs with the objective (with Methodology, Results, Discussion, Conclusion, in that order), then the 14 fixed role pairs below, then every other pair (`pairing.importance_rank`, `v7_scan.pair_importance`). The 14 role pairs keep their "What is checked" text and their literature basis; any other pair is labelled a design decision.

**Cross-section pairs (`pair_type: "cross_section"`).** Two sections are compared when their roles must agree, wherever they sit in the paper. A role pair that happens to sit next to each other (for example results then conclusion) is still a cross-section pair, because the roles chose it, not their position; the API rates those itself, on the start of both sections. When no section role is recognised, every pair of sections that do not follow each other is compared (two sections that follow each other are still left out). Each role pair in the table below comes with the relationship that is checked: Each role pair in the table below comes with the relationship that is checked:

| Roles | What is checked | Basis |
|---|---|---|
| objectives ↔ methodology | The methods described can actually answer the stated objectives. | literature (direct): JBI, CASP, Morse 2002, Maxwell & Loomis 2002 |
| objectives ↔ results | The results report on each objective the paper set. | literature (indirect): CASP |
| objectives ↔ discussion | The discussion interprets the results against the stated objectives. | literature (indirect): CASP |
| objectives ↔ conclusion | The conclusion answers the objectives the paper set out. | literature (indirect): CASP |
| methodology ↔ results | The results come from the methods described: same design, participants, instruments and analysis. | literature (direct): JBI |
| methodology ↔ discussion | The discussion stays within what the methods can support. | literature (direct): JBI |
| methodology ↔ conclusion | The conclusions are supported by the methods that were used. | literature (indirect): JBI |
| introduction ↔ conclusion | The conclusion answers the problem raised in the introduction. | design-decision |
| abstract ↔ results | The abstract reports the same results. | design-decision |
| abstract ↔ conclusion | The abstract's conclusion matches the paper's conclusion. | design-decision |
| abstract ↔ methodology | The abstract describes the same methods. | design-decision |
| abstract ↔ objectives | The abstract states the same aims. | design-decision |
| results ↔ conclusion | The conclusion only claims what the results show. | literature (direct): JBI |
| discussion ↔ conclusion | The conclusion agrees with how the discussion interpreted the results. | literature (direct): JBI |

**Basis of each rule.** "literature" means a source that was opened and read asks the same or a nearby question (the citation keys are in `pairing.provenance.sources`; the exact question numbers are in `pairing.provenance.cross_section[].note`). "direct" means the source asks that very question; "indirect" means the source asks a nearby one and applying it to this pair of sections is Resync's own step. "design-decision" means the owner chose the rule and no opened source states it. The abstract pairs are the weakest. No study validates this exact set of pairs (see `docs/METHOD_BASIS.md`).

Sources opened and read on 2026-12-09: JBI Critical Appraisal Checklist for Qualitative Research; CASP Qualitative Research Checklist (31.05.13, a copy hosted at UBC); Morse et al. (2002); Maxwell & Loomis (2002; the book details were not on the pages read).

**How a section gets its role.** From its heading (`services/parser.ROLE_MAPPING`). When a paper has no section for the
objective or purpose, methodology, results, discussion or conclusion under those usual words, other wording is accepted for that
part (`services/parser.OTHER_WORDING`, for example Hypotheses, Respondents or Emergent Themes), as long as it is the whole heading.
A paper whose objective is stated only in a sentence still gets it by its wording (`services/objectives.py`).

The last two rows were added on 2026-11-28. The model worker on Modal does not know them yet, so the API asks the worker to rate those pairs itself (`main._apply_pair_overrides`, `pairing.API_CROSS_ROLE_PAIRS`). No Modal redeploy is needed. When results and conclusion (or discussion and conclusion) sit next to each other, they are already a neighbouring pair.

3. **When no role is recognised** (for example a paper split into equal parts), every pair is compared, as with any other paper.
4. **User pairs (`pair_type: "user"`).** These are pairs the user added before scanning (see below).
5. **Whole-paper pairs (`pair_type: "whole_paper"`).** These are added after the check that reads the whole paper confirms two sections disagree, even though the rules did not pair them.

A pair appears in `pairing.pairs_not_compared` only when the user removed it before scanning.

### Grouping far-apart pairs by role

A paper split into many subsections has many pairs of the same kind. For example, three methodology subsections and two results
subsections make six methodology ↔ results pairs. In the score, all pairs with the same two roles form **one group that counts as one
check**, at the **lowest** score in the group (`pairing.group_key`). Every pair is still compared and reviewed, and each pair's
`score_trace` says which pair represents its group (`represented_by`). Pairs whose roles are unknown each count on their own.

## Step 3: what text is compared

The model reads about 170 words of each section:

- **Every pair:** the start of both sections, which carries each section's topic. (Before 2026-12-09 neighbouring pairs were read at the end of the first section; there are no such pairs any more.)

Each pair carries the exact text in `compared_passages`, with its location: `paragraph_start`, `paragraph_end`, `char_start` and `char_end` inside each section.

Gemini receives more than this window: it reads the sections in full (see `services/v7_explain.py`).

## Step 4: which pairs the AI reviews

Each pair says whether the AI reviewed it, and why, in `ai_review`.

| Reviewed when | Not reviewed when |
|---|---|
| The model rated it below 0.95. | The model rated it 0.95 or more, which counts as consistent. |
| It is one of the key far-apart pairs (objectives ↔ conclusion, methodology ↔ results, …), which are always reviewed. | One of the sections had too little text to rate. |
| The user added it. | The AI review did not finish. The result then rests on the model's rating and the report says so. |

## User choices

A scan request can carry pair choices as `pair_overrides`. Upload endpoints take it as a JSON form field.

```json
{"include": [["Introduction", "Results"]], "exclude": [["Abstract", "Introduction"]]}
```

- **Matching names.** Names match the section names, ignoring case. A name that is not found is ignored, and `pairing.user_changes.notes` says so.
- **Adding pairs.** Up to 10 pairs can be added. An added pair is rated exactly as the rules rate a far-apart pair (the start of each section), it is always reviewed by the AI, and it is marked `user_modified: "included"`.
- **Adding a pair the rules already compare.** Nothing changes, and the pair is not marked.
- **Removing pairs.** A removed pair is neither compared nor scored. It appears in `pairs_not_compared` as "You removed this pair."
- **Adding a pair** is no longer needed, because every pair is compared; removing a pair still works. With a section selection, a pair is compared only when both its sections are chosen, and fewer than two chosen sections give a clear message instead of a scan.
- **A pair both added and removed.** It is removed.

## Reproducibility

Each report stores:

- `pairing.rules_version`;
- the full rule text;
- the sections compared and their roles;
- the sections left out;
- every pair compared, with its reason, relationship, compared text and location, model ratings and AI verdict;
- every pair not compared;
- the user's changes.

A report is still deleted when the student leaves it (see the Terms). Keeping a text-free record after deletion is an open decision.

## Keeping the rules in step

`services/pairing.py` copies the worker's cross-section role table (`WORKER_CROSS_ROLE_PAIRS`), the window size and the window functions from `services/v7_logic.py`. In production, `v7_logic.py` runs in the Modal worker. The test `tests/test_pairing_rules.py::test_the_rules_match_the_model_worker` fails if the two copies drift apart.
