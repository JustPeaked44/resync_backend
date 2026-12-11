"""Seeded-defect data for the tuning harness. ALL TEXT HERE IS INVENTED: the papers, the passages and the contradictions are written for
this harness. Nothing is taken from a real manuscript, and no number in it was chosen from a real paper.

A case is one pair of sections (the two ends of one of the 14 fixed cross pairs) with ONE defect of one type inserted into the second
(later) section at the START, MIDDLE or END, plus untouched clean copies. The base paper is built from a seed, so it is reproducible.

Defect types and the sub-part (head) each is expected to disturb:
  numeric        a changed figure: the first section says "120 respondents", the inserted sentence says "150 respondents"   -> numeric_consistency
  topic_drift    an off-topic passage (volcanoes) inserted                                                                  -> objectives_alignment
  contradiction  one sentence that asserts the opposite of what the other section says                                      -> claim_support
"""
import json
import random
from typing import Dict, List

DATA_SEED = 20261210
SPLIT_SEED = 20261211
POSITIONS = ("start", "middle", "end")
TYPES = {"numeric": "numeric_consistency", "topic_drift": "objectives_alignment", "contradiction": "claim_support"}

# The 14 fixed cross pairs (services/pairing.CROSS_RELATIONSHIPS), written (first section, second section): the defect goes in the second.
PAIRS = [("objectives", "methodology"), ("objectives", "results"), ("objectives", "discussion"), ("objectives", "conclusion"),
         ("methodology", "results"), ("methodology", "discussion"), ("methodology", "conclusion"), ("introduction", "conclusion"),
         ("abstract", "results"), ("abstract", "conclusion"), ("abstract", "methodology"), ("abstract", "objectives"),
         ("results", "conclusion"), ("discussion", "conclusion")]

SIZES = {"abstract": 120, "introduction": 450, "objectives": 150, "literature": 600, "methodology": 900, "results": 700,
         "discussion": 600, "conclusion": 500}

POOLS = {
 "abstract": ["This study tests a writing programme for senior high school learners over one semester.", "Learners answered a survey before and after the programme.", "Essay scores were compared across the two points in time.", "The results show higher essay scores after the programme.", "The study concludes that the programme can help learners write better essays."],
 "introduction": ["Writing is a core skill that learners need in every subject.", "Many schools report that learners struggle to organise their ideas in essays.", "Teachers say they have little time to give feedback on each essay.", "A structured programme may give learners regular practice and feedback.", "This study asks whether such a programme improves essay scores.", "The problem is important because weak writing limits learning in other subjects.", "Schools need evidence before they spend time on a new programme."],
 "objectives": ["The objective of the study is to determine the effect of the writing programme on essay scores.", "The study also aims to describe how learners rated the programme.", "It further aims to compare essay scores before and after the programme.", "Each objective is answered by a part of the methods and results.", "The aims were set before any data were collected."],
 "literature": ["Earlier studies describe how structured practice supports writing.", "Feedback on drafts is linked to better revision in several studies.", "Large classes make individual feedback hard for teachers.", "Some programmes use peer review to share the load of feedback.", "Studies of short programmes report small to moderate gains in essay quality.", "The literature agrees that practice must be regular to help.", "Few studies in local schools have tested such a programme."],
 "methodology": ["The study used a pre-test and post-test design with one group of learners.", "Learners wrote one essay before the programme and one after it.", "Two trained raters scored every essay with the same rubric.", "The programme ran for twelve weeks with one session each week.", "Each session had a short lesson, a writing task and written feedback.", "Participants were learners from two schools chosen for convenience.", "Essay scores were compared with a paired test.", "The questionnaire asked learners how useful each part of the programme was.", "Ethics approval and learner consent were obtained before data collection."],
 "results": ["Essay scores were higher after the programme than before it.", "The rise in mean essay score was shown by the paired test.", "Most learners rated the feedback part as useful.", "Scores rose in both schools, with a slightly larger rise in the first school.", "Learners with low starting scores gained the most.", "The questionnaire showed that learners found the weekly task manageable.", "No learner dropped out during the twelve weeks."],
 "discussion": ["The rise in essay scores agrees with earlier studies of structured practice.", "Learners probably gained from regular feedback on their drafts.", "The gains of low-scoring learners suggest the programme helps those who struggle most.", "The design has no control group, so other causes cannot be ruled out.", "The two schools were chosen for convenience, which limits how far the results apply.", "The findings answer each objective of the study."],
 "conclusion": ["The writing programme was followed by higher essay scores.", "Learners found the programme useful and manageable.", "The programme may help schools that cannot give much individual feedback.", "A study with a control group is needed to confirm the effect.", "Schools can try the programme while such evidence is gathered."],
}
DRIFT = ("Volcanoes form when molten rock rises through the crust. The last big eruption of the volcano sent ash across the island. "
         "Geologists now track small earthquakes to warn nearby towns.")
NUMERIC_BASE = "A total of 120 respondents took part in the survey."
NUMERIC_DEFECT = "A total of 150 respondents took part in the survey."
# One sentence per pair that asserts the opposite of the first section, written for the second section's role.
CONTRADICTIONS = {
 ("objectives", "methodology"): "The study used a purely descriptive survey and made no attempt to test any effect on essay scores.",
 ("objectives", "results"): "Essay scores were no higher after the programme than before it, so the programme did not change them.",
 ("objectives", "discussion"): "The discussion finds that the programme had nothing to do with essay scores.",
 ("objectives", "conclusion"): "The conclusion is that the programme did not affect essay scores at all.",
 ("methodology", "results"): "The results come from a randomised trial with a control group of learners.",
 ("methodology", "discussion"): "The control group in this randomised trial shows that the programme caused the rise.",
 ("methodology", "conclusion"): "The randomised trial with a control group proves that the programme caused the gains.",
 ("introduction", "conclusion"): "The conclusion is that writing is not a problem in schools, so no programme is needed.",
 ("abstract", "results"): "Essay scores fell after the programme instead of rising.",
 ("abstract", "conclusion"): "The programme lowered essay scores.",
 ("abstract", "methodology"): "The study used interviews with teachers and no essays were scored.",
 ("abstract", "objectives"): "The objective is to find out why learners dislike reading.",
 ("results", "conclusion"): "The results showed that the programme had no effect on essay scores at all.",
 ("discussion", "conclusion"): "The finding in the discussion is rejected: the programme did not help any learner.",
}


def make_sentences(role: str, seed_offset: int) -> List[str]:
    rng = random.Random(DATA_SEED + seed_offset)
    pool, out, words = POOLS[role], [], 0
    while words < SIZES[role]:
        sentence = rng.choice(pool)
        out.append(sentence)
        words += len(sentence.split())
    return out


def base_paper() -> Dict[str, List[str]]:
    return {role: make_sentences(role, i) for i, role in enumerate(SIZES)}


def insert_at(sentences: List[str], text: str, position: str) -> List[str]:
    where = {"start": 0, "middle": len(sentences) // 2, "end": len(sentences)}[position]
    return sentences[:where] + [text] + sentences[where:]


def section(role: str, sentences: List[str]) -> dict:
    return {"name": role, "role": role, "text": " ".join(sentences)}


def build_cases() -> List[dict]:
    """Every defect case and every clean copy, in a fixed order. Each defect case carries the clean variant it is compared with."""
    paper, cases = base_paper(), []
    for first, second in PAIRS:
        plain = [section(first, paper[first]), section(second, paper[second])]
        prepped = [section(first, [NUMERIC_BASE] + paper[first]), section(second, paper[second])]   # the first section states the headcount
        cases.append({"id": f"clean-plain-{first}-{second}", "pair": [first, second], "type": None, "position": None, "clean": True,
                      "variant": "plain", "sections": plain, "clean_sections": plain, "inserted": None, "subpart": None})
        cases.append({"id": f"clean-numeric-{first}-{second}", "pair": [first, second], "type": None, "position": None, "clean": True,
                      "variant": "numeric_prepared", "sections": prepped, "clean_sections": prepped, "inserted": None, "subpart": None})
        for kind, head in TYPES.items():
            text = {"numeric": NUMERIC_DEFECT, "topic_drift": DRIFT, "contradiction": CONTRADICTIONS[(first, second)]}[kind]
            reference = prepped if kind == "numeric" else plain
            for position in POSITIONS:
                changed = [reference[0], section(second, insert_at(paper[second], text, position))]
                cases.append({"id": f"{kind}-{position}-{first}-{second}", "pair": [first, second], "type": kind, "position": position,
                              "clean": False, "variant": None, "sections": changed, "clean_sections": reference, "inserted": text,
                              "subpart": head})
    return cases


def split(cases: List[dict], seed: int = SPLIT_SEED) -> Dict[str, List[str]]:
    """A fixed-seed 50/50 split into tuning and held-out ids, defects and clean copies each split on their own so both sets have both.
    The held-out set is never used to choose a setting."""
    rng = random.Random(seed)
    out = {"tuning": [], "held_out": []}
    for group in ([c["id"] for c in cases if not c["clean"]], [c["id"] for c in cases if c["clean"]]):
        ids = sorted(group)
        rng.shuffle(ids)
        half = len(ids) // 2
        out["tuning"] += ids[:half]
        out["held_out"] += ids[half:]
    out["tuning"].sort()
    out["held_out"].sort()
    return out


if __name__ == "__main__":
    all_cases = build_cases()
    print(len(all_cases), "cases;", sum(c["clean"] for c in all_cases), "clean;", json.dumps(split(all_cases))[:80])
