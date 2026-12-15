# Pairing framework: why Resync compares what it compares

Status: **design, pending expert validation.** The four categories are Resync's own grouping; no study defines them together. They
explain and validate *why a pairing exists*. Since scoring-2026-12-15 they are **not scored** (adviser decision: the literature does
not justify scoring each category on its own). The score is one Overall Score from the evaluated pairings (docs/SCORING.md).

## What a valid pairing needs

1. Its two section roles are on that category's list in `services/applicability.PAIR_LISTS` (or `PROOF_PAIRS`) **with a stated reason**.
   Being assignable to a category is never enough.
2. A source backs it (`applicability.BACKING`): **Direct** = a source says the two parts should agree; **Indirect** = it supports the
   idea but not this exact pair; **Design choice** = Resync's own rule, shown as such in every report.
3. The comparison is applicable: its conditions below hold. Otherwise the pairing is "outside the lists" or "not applicable" and costs nothing.

## The four categories

### Context

* **Question:** Does each part still serve the problem and objectives, and is each objective answered?
* **Principle:** Consistency of purpose: the problem, purpose and research questions of a study should agree with one another.
* **Valid pairing when:** One side states what the study is for (problem, aim, objectives, abstract) and the other is the part that should serve or answer it.
* **Not applicable / inappropriate when:** Neither side states or answers the study's purpose; a section is background only.
* **Evidence examined:** The aim or objective as written, and the outcome, interpretation or conclusion that should answer it.
* **Literature:** Newman & Covrig (2013), doi:10.1002/nha.20009: consistency among title, problem statement, purpose and research questions
* **Limit of that literature:** Covers the opening parts of a study. Carrying the idea to results and conclusions rests on reporting standards listed per pairing, or is a design choice.

### Operational

* **Question:** Can the method answer the objectives, and did it produce what is reported?
* **Principle:** Methodological coherence: the question matches the method, which matches the data and the analysis.
* **Valid pairing when:** One side describes how the work was done or had to be done, and the other states what it must achieve or reports what it produced.
* **Not applicable / inappropriate when:** The study has no stated procedure, or the section only describes a design artefact (screens, diagrams).
* **Evidence examined:** The design, participants, instruments and procedure, against the objective or the reported outcome.
* **Literature:** Morse et al. (2002), doi:10.1177/160940690200100202: methodological coherence (qualitative research)
* **Limit of that literature:** Written for qualitative research. Its use for system-development theses is a design choice.

### Logical

* **Question:** Is each claim no stronger than what supports it?
* **Principle:** Argument structure: a claim rests on data through a warrant, and its strength should match the support.
* **Valid pairing when:** One side is an interpretation, conclusion or recommendation and the other is what it rests on.
* **Not applicable / inappropriate when:** Both sides only report findings, or the claim is explicitly a hypothesis for future work.
* **Evidence examined:** The claim as worded (hedging, causal language) against the findings and the design that produced them.
* **Literature:** Toulmin, The Uses of Argument (updated ed., 2003), doi:10.1017/CBO9780511840005: data, warrant, claim
* **Limit of that literature:** A general theory of argument, not a study of theses. Which section pairs it covers is a design choice unless a reporting standard is listed for the pairing.

### Evidence

* **Question:** Are the same figures stated the same way everywhere?
* **Principle:** Data accuracy: a figure that appears twice, or is derived from another, must have one value.
* **Valid pairing when:** Both sides state a quantity, name or version that describes the SAME thing (same group, phase and measure).
* **Not applicable / inappropriate when:** The figures describe different groups, phases or measures, or one side holds no figure.
* **Evidence examined:** Both quoted figures with what each counts: the people or items, the phase, the measure and the denominator.
* **Literature:** Pitkin et al. (1999), doi:10.1001/jama.281.12.1110: abstract data inconsistent with or absent from the body
* **Limit of that literature:** Studied for abstracts of medical articles. Repeated figures between other sections are a design choice.

## Every listed pairing

| Category | Pairing | Why it is compared | Support | Source |
| --- | --- | --- | --- | --- |
| Context | Introduction ↔ Objectives | The objectives should respond to the problem the introduction raises. | Indirect | Jose (2026); APA JARS-Quant, Table 1 (2024) |
| Context | Introduction ↔ Conclusion | The conclusion should answer the problem raised at the start. | Direct | Mullins & Kiley (2002) |
| Context | Objectives ↔ Results | The findings should report an outcome for each objective. | Direct | ACM SIGSOFT Empirical Standards, General Standard |
| Context | Objectives ↔ Discussion | The discussion should interpret the findings against the objectives. | Direct | APA JARS-Quant, Table 1 (2024) |
| Context | Objectives ↔ Conclusion | The conclusion should answer each objective. | Direct | ACM SIGSOFT Empirical Standards, General Standard |
| Context | Abstract ↔ Objectives | The abstract should state the same aims. | Direct | Kamel & El-Sobky (2023) |
| Context | Abstract ↔ Conclusion | The abstract should reach the same outcome. | Indirect | ICMJE, Preparing a manuscript |
| Context | Abstract ↔ Methodology | The study described in the methods should be the one the abstract sets out to do. | Indirect | Kamel & El-Sobky (2023) |
| Context | Abstract ↔ Results | The findings should report on the aim the abstract states. | Indirect | Kamel & El-Sobky (2023) |
| Operational | Objectives ↔ Methodology | The methods should be able to answer each objective. | Direct | JBI Checklist for Qualitative Research (2024), item 2 |
| Operational | Methodology ↔ Methodology | The design described should match the procedure and implementation described. | Direct | JBI Checklist for Qualitative Research (2024), item 3 |
| Operational | Methodology ↔ Results | The findings should come from the participants, instruments and procedure described. | Direct | JBI Checklist for Qualitative Research (2024), item 4 |
| Operational | Methodology ↔ Discussion | The discussion should stay within what the methods can support. | Direct | JBI Checklist for Qualitative Research (2024), item 5 |
| Operational | Abstract ↔ Methodology | The abstract should describe the methods that were used. | Indirect | Li et al. (2017) |
| Logical | Results ↔ Discussion | Interpretations should be supported by the findings. | Direct | APA JARS-Quant, Table 1 (2024) |
| Logical | Results ↔ Conclusion | Conclusions should claim only what the findings show. | Direct | JBI Checklist for Qualitative Research (2024), item 10 |
| Logical | Results ↔ Recommendations | Recommendations should rest on the findings. | Direct | Gottardi et al. |
| Logical | Methodology ↔ Conclusion | Conclusions should not claim more than the methods can support. | Indirect | ACM SIGSOFT Empirical Standards, General Standard |
| Logical | Discussion ↔ Conclusion | The conclusion should agree with the interpretation. | Direct | JBI Checklist for Qualitative Research (2024), item 10 |
| Logical | Discussion ↔ Recommendations | Recommendations should follow from the discussion. | Indirect | Pangket et al. (2023) |
| Logical | Literature ↔ Discussion | Claimed agreement with earlier work should match what that work says. | Indirect | APA JARS-Quant, Table 1 (2024); Baethge & Jergas (2025) |
| Logical | Conclusion ↔ Conclusion | Recommendations should follow from the conclusions. | Indirect | Pangket et al. (2023) |
| Logical | Conclusion ↔ Recommendations | Recommendations should follow from the conclusions. | Indirect | Pangket et al. (2023) |
| Logical | Abstract ↔ Results | The abstract's claims should be supported by the findings. | Direct | Kamel & El-Sobky (2023) |
| Logical | Abstract ↔ Conclusion | The abstract's conclusion should be the paper's conclusion. | Indirect | ICMJE, Preparing a manuscript |
| Logical | Abstract ↔ Methodology | The abstract should not claim more than the methods can show. | Indirect | ACM SIGSOFT Empirical Standards, General Standard |
| Logical | Methodology ↔ Results | What the findings claim should be something the stated analysis can show. | Indirect | ACM SIGSOFT Empirical Standards, General Standard |
| Logical | Methodology ↔ Discussion | The interpretation should not claim more than the methods can show. | Indirect | ACM SIGSOFT Empirical Standards, General Standard |
| Logical | Objectives ↔ Conclusion | A conclusion should not claim more than the study set out to show. | Indirect | ACM SIGSOFT Empirical Standards, General Standard |
| Evidence | Methodology ↔ Methodology | The same figure or version stated in two method sections should agree. | Design choice | none: design choice, pending expert validation |
| Evidence | Methodology ↔ Results | Sample sizes and counts reported should match those planned or obtained. | Direct | APA JARS-Quant, Table 1 (2024) |
| Evidence | Methodology ↔ Discussion | Figures discussed should match those in the methods. | Design choice | none: design choice, pending expert validation |
| Evidence | Methodology ↔ Conclusion | Figures repeated in the conclusion should match the methods. | Design choice | none: design choice, pending expert validation |
| Evidence | Results ↔ Results | The same statistic reported twice should agree. | Indirect | Sahbaz et al. (2026) |
| Evidence | Results ↔ Discussion | Figures discussed should match those reported. | Design choice | none: design choice, pending expert validation |
| Evidence | Results ↔ Conclusion | Figures in the conclusion should match those reported. | Design choice | none: design choice, pending expert validation |
| Evidence | Results ↔ Recommendations | Figures cited by a recommendation should match those reported. | Design choice | none: design choice, pending expert validation |
| Evidence | Discussion ↔ Conclusion | Figures in the conclusion should match the discussion. | Design choice | none: design choice, pending expert validation |
| Evidence | Abstract ↔ Methodology | Sample sizes in the abstract should match the methods. | Direct | Kamel & El-Sobky (2023) |
| Evidence | Abstract ↔ Results | Figures in the abstract should match the findings. | Direct | Kamel & El-Sobky (2023) |
| Evidence | Abstract ↔ Conclusion | Figures in the abstract should match the conclusion. | Indirect | Kamel & El-Sobky (2023) |

A pairing can be listed under more than one category when each list gives its own reason. A problem found in it is charged **once**.

## What is established and what is not

* Established by reading the sources: the abstract or text of each source named above was read; where only the abstract was read the
  report says so in `docs/` notes and the literature document.
* Not established: that these four categories are the right grouping; that each design-choice pairing is needed; that the categories
  are told apart reliably. **Needed:** experts rate each pairing's relevance and sort sample comparisons into the four categories
  independently; report Cohen's kappa and a content validity index (Polit & Beck, 2006), with the pass mark agreed with the adviser first.
* Software tests prove the calculation does what this document says. They do not prove the grouping or the severity grades are valid.

## Coverage of the manuscript

The whole manuscript is parsed and every section with a recognised role, or recognised by meaning, is paired by the lists; unusual
headings are read by meaning (`understanding_v1`). Pairs are not made between every two sections. A section that no list covers is
read and reported as "read, not scored". Sections beyond the review limit are listed as "not reviewed" and are not problems.
