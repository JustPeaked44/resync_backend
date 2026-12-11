"""40 section pairs for people to label (20 meant to hold a cross-section contradiction, 20 meant to be consistent). ALL TEXT IS INVENTED.

Writes two files under output/ (git-ignored), in separate folders:
  labelling/pairs_to_label.csv      pair_id, section_a_text, section_b_text, label (empty)   -> goes to the labellers
  labelling_key/pairs_key.csv       the intended answer for each pair_id                     -> never goes to the labellers
Rows are shuffled with a fixed seed and each pair gets a random four-letter code, so neither the code nor the row order says anything
about the answer, the invented paper or the case. The labelling file holds no paper or case identifier; the key maps each code back.

A contradiction pair is a clean pair of one invented paper with ONE sentence inserted into the second section, written to conflict with a
sentence of the first section that the second section does not repeat. Types: "explicit" (a negation), "incompatible" (two facts that
cannot both hold, no negation), "one_step" (a conflict that takes one step of reasoning, no negation).

    python -m scripts.tuning_harness.labelled_pairs
"""
import csv
import os
import random
import re

SEED = 20261214
CODE_SEED = 20261215
CODE_LETTERS = "BCDFGHJKLMNPQRSTVWXZ"   # no vowels, so a code spells nothing; letters only, so Excel keeps it as text
POSITIONS = ("start", "middle", "end")
NEGATION = re.compile(r"\b(?:no|not|never|none|nobody|nothing|neither|nor|without|cannot)\b|n't\b", re.I)

PAPERS = {
    "garden": {
        "abstract": ["This study examines whether a school garden programme changes what Grade 5 pupils eat.",
                     "Pupils from one public elementary school took part during one school year.",
                     "Vegetable intake was measured with a lunch plate record before and after the programme.",
                     "Pupils ate more vegetables at lunch after the programme.",
                     "The authors suggest that gardening can support healthier eating at school."],
        "introduction": ["Many children eat fewer vegetables than health guidelines advise.",
                         "Food habits formed in childhood often continue into adulthood.",
                         "Classroom lessons about nutrition alone have had limited effect on what children choose to eat.",
                         "School gardens let children grow and handle the food they are asked to eat.",
                         "Evidence from public schools in this region is still scarce."],
        "objectives": ["The study aims to determine the effect of the school garden programme on vegetable intake at lunch.",
                       "It also aims to describe how pupils felt about working in the garden.",
                       "A third aim is to compare the change in intake between boys and girls."],
        "methodology": ["The study followed one group of pupils and measured them before and after the programme.",
                        "Each pupil attended one garden session every week for thirty weeks.",
                        "Trained assistants weighed the vegetables left on each plate after lunch.",
                        "Pupils answered a short questionnaire about the garden at the end of the programme.",
                        "Parents gave written consent before any data were collected."],
        "results": ["The average weight of vegetables eaten at lunch rose from 38 grams to 55 grams.",
                    "The rise appeared among both boys and girls.",
                    "Most pupils said they enjoyed planting and harvesting.",
                    "Pupils who joined the harvest sessions showed the largest rise.",
                    "Attendance at garden sessions stayed high."],
        "discussion": ["The rise in vegetable intake agrees with earlier reports on hands-on food education.",
                       "Handling the plants may have made unfamiliar vegetables seem less strange.",
                       "Because the study had no comparison school, other causes cannot be ruled out.",
                       "Lunch menus may also differ across the year.",
                       "Teachers described the sessions as easy to fit into the timetable."],
        "conclusion": ["The garden programme was followed by higher vegetable intake at lunch.",
                       "Pupils enjoyed the garden work.",
                       "Schools with a small plot of land could try a similar programme.",
                       "A study that includes a comparison school is needed."],
    },
    "reminders": {
        "abstract": ["This study tests whether text message reminders reduce late returns at a university library.",
                     "Student borrowers were randomly assigned to receive reminders or to receive none.",
                     "The trial ran for one semester.",
                     "Late returns were less frequent among students who received reminders.",
                     "Reminders appear to be a cheap way to improve returns."],
        "introduction": ["Late returns keep books from students who are waiting for them.",
                         "Fines are the usual response, but they weigh most on students with little money.",
                         "Reminders have improved appointment attendance in health services.",
                         "Libraries have rarely tested them in a controlled way."],
        "objectives": ["The study aims to measure the effect of text reminders on the rate of late returns.",
                       "It also aims to estimate the cost of sending each reminder.",
                       "The study is limited to books borrowed by undergraduate students."],
        "methodology": ["A computer-generated random list placed each borrower in the reminder group or the usual-practice group.",
                        "The reminder group received one message two days before each due date.",
                        "Return dates were taken from the library's circulation system.",
                        "Messages were sent in the early evening.",
                        "The two groups were compared with a chi-square test."],
        "results": ["Late returns made up 12 percent of loans in the reminder group and 21 percent in the usual-practice group.",
                    "The difference was statistically significant.",
                    "Sending one reminder cost less than printing one page.",
                    "Few students asked to stop receiving messages."],
        "discussion": ["A short message seems enough to help students who simply forget.",
                       "The effect might fade once reminders become familiar.",
                       "The trial covered a single library, so other settings may differ.",
                       "Fines remained in place for both groups during the trial."],
        "conclusion": ["Text reminders lowered the share of late returns.",
                       "They cost little to send.",
                       "Libraries could add them to their loan systems.",
                       "Longer trials should check whether the benefit lasts."],
    },
    "flashcards": {
        "abstract": ["This study looks at whether a flashcard app helps first-year students remember Spanish vocabulary.",
                     "Students studied the same word list either with the app or with printed lists.",
                     "Recall was tested one week after study ended.",
                     "App users remembered more words than students using printed lists.",
                     "The app may be a useful addition to a language course."],
        "introduction": ["Beginners need to learn a large number of words before they can read with ease.",
                         "Spacing study over several days is known to help memory.",
                         "Printed lists leave the timing of review to the student.",
                         "Flashcard apps schedule reviews automatically.",
                         "Many teachers still wonder whether the apps are worth recommending."],
        "objectives": ["The study aims to compare vocabulary recall between app users and printed-list users.",
                       "It also aims to record how many minutes students spent studying.",
                       "The target words are two hundred everyday Spanish nouns."],
        "methodology": ["Sixty first-year students enrolled in a beginner course took part.",
                        "They were split at random into two groups of thirty.",
                        "Both groups were asked to study for fifteen minutes a day for four weeks.",
                        "A written recall test was given one week after the last study day.",
                        "The app recorded study time automatically, and the printed-list group kept a diary."],
        "results": ["The app group recalled an average of 142 words and the printed-list group 118.",
                    "Study time was similar in the two groups.",
                    "The difference in recall was statistically significant.",
                    "Three students missed the final test and were left out of the analysis."],
        "discussion": ["Automatic spacing is a likely reason for the higher recall in the app group.",
                       "Diary records may be less exact than app records.",
                       "Recall of nouns may differ from recall of verbs.",
                       "The test measured written recall and says little about speaking."],
        "conclusion": ["Students who used the app remembered more of the words.",
                       "Teachers can suggest the app as extra practice.",
                       "Longer follow-up would show whether the words are kept."],
    },
    "tutoring": {
        "abstract": ["This study examines peer tutoring in mathematics among Grade 8 students.",
                     "The tutors were students from Grade 10.",
                     "Test scores rose over the period of tutoring."],
        "objectives": ["The study aims to find out whether peer tutoring improves mathematics test scores.",
                       "It also aims to describe the experience of the tutors."],
        "methodology": ["Grade 10 volunteers tutored Grade 8 students in pairs.",
                        "Sessions took place after school, twice a week, for one term.",
                        "Students took the same mathematics test before and after the term.",
                        "Tutors wrote a short reflection at the end."],
        "results": ["The average test score rose from 54 to 63 out of 100.",
                    "Tutors reported that explaining problems helped their own understanding.",
                    "Attendance was lower in the final two weeks."],
        "discussion": ["The gain may reflect the extra practice time as much as the tutoring itself.",
                       "Volunteers may be more patient than the average older student.",
                       "The school had no comparison class, which limits what can be concluded."],
        "conclusion": ["Peer tutoring was followed by higher mathematics scores.",
                       "Schools could try it where staff time is short.",
                       "Further work would make the evidence stronger."],
    },
}

# (paper, first section, second section, type, sentence inserted into the second section, the sentence of the first it conflicts with)
CONTRADICTIONS = [
    ("garden", "objectives", "methodology", "incompatible", "Only girls were enrolled in the programme.",
     "A third aim is to compare the change in intake between boys and girls."),
    ("garden", "objectives", "conclusion", "explicit", "The study did not compare boys with girls.",
     "A third aim is to compare the change in intake between boys and girls."),
    ("garden", "methodology", "results", "one_step", "Gains were already clear at the forty-fifth garden session.",
     "Each pupil attended one garden session every week for thirty weeks."),
    ("garden", "abstract", "results", "incompatible", "The rise was similar across all four participating schools.",
     "Pupils from one public elementary school took part during one school year."),
    ("garden", "results", "conclusion", "explicit", "Girls did not eat any more vegetables than before.",
     "The rise appeared among both boys and girls."),
    ("garden", "methodology", "discussion", "one_step", "The gap between the garden pupils and the pupils in ordinary lessons widened each month.",
     "The study followed one group of pupils and measured them before and after the programme."),
    ("reminders", "objectives", "results", "incompatible", "Doctoral students accounted for a third of the loans analysed.",
     "The study is limited to books borrowed by undergraduate students."),
    ("reminders", "methodology", "conclusion", "explicit", "No message went out before a due date; students heard from the library after books were late.",
     "The reminder group received one message two days before each due date."),
    ("reminders", "abstract", "conclusion", "incompatible", "Students chose for themselves whether to receive the reminders.",
     "Student borrowers were randomly assigned to receive reminders or to receive none."),
    ("reminders", "abstract", "objectives", "one_step", "The study will follow each borrower across three consecutive academic years.",
     "The trial ran for one semester."),
    ("reminders", "discussion", "conclusion", "explicit", "The reminder group was not charged any fines during the trial.",
     "Fines remained in place for both groups during the trial."),
    ("reminders", "objectives", "discussion", "one_step", "Each of the printed letters took about a week to reach its reader.",
     "The study aims to measure the effect of text reminders on the rate of late returns."),
    ("flashcards", "introduction", "conclusion", "explicit", "Spreading study over several days does not help students remember words.",
     "Spacing study over several days is known to help memory."),
    ("flashcards", "abstract", "methodology", "incompatible", "The word list was drawn from a French textbook.",
     "This study looks at whether a flashcard app helps first-year students remember Spanish vocabulary."),
    ("flashcards", "objectives", "methodology", "one_step", "By the last day each student had mastered nine hundred words from the target list.",
     "The target words are two hundred everyday Spanish nouns."),
    ("flashcards", "methodology", "results", "incompatible", "Students chose which of the two groups to join.",
     "They were split at random into two groups of thirty."),
    ("flashcards", "abstract", "results", "explicit", "The two groups did not study the same words.",
     "Students studied the same word list either with the app or with printed lists."),
    ("flashcards", "results", "conclusion", "explicit", "The two groups did not spend similar time studying, since app users studied far longer.",
     "Study time was similar in the two groups."),
    ("tutoring", "methodology", "conclusion", "incompatible", "The tutoring took the place of the regular morning mathematics lessons.",
     "Sessions took place after school, twice a week, for one term."),
    ("tutoring", "discussion", "conclusion", "one_step", "Tutored students gained eight points more than their untutored classmates.",
     "The school had no comparison class, which limits what can be concluded."),
]

CLEAN = [
    ("garden", "objectives", "results"), ("garden", "objectives", "discussion"), ("garden", "methodology", "conclusion"),
    ("garden", "introduction", "conclusion"), ("garden", "abstract", "conclusion"), ("garden", "abstract", "methodology"),
    ("reminders", "objectives", "methodology"), ("reminders", "objectives", "conclusion"), ("reminders", "methodology", "results"),
    ("reminders", "methodology", "discussion"), ("reminders", "abstract", "results"), ("reminders", "results", "conclusion"),
    ("flashcards", "abstract", "objectives"), ("flashcards", "discussion", "conclusion"), ("flashcards", "objectives", "results"),
    ("flashcards", "objectives", "conclusion"), ("flashcards", "methodology", "discussion"), ("flashcards", "abstract", "conclusion"),
    ("tutoring", "objectives", "methodology"), ("tutoring", "abstract", "results"),
]


def build_pairs():
    """The 40 pairs with their codes, in the row order of the labelling file."""
    pairs = []
    for number, (paper, first, second, kind, inserted, partner) in enumerate(CONTRADICTIONS):
        position = POSITIONS[number % 3]
        sentences = list(PAPERS[paper][second])
        sentences.insert({"start": 0, "middle": len(sentences) // 2, "end": len(sentences)}[position], inserted)
        pairs.append({"paper": paper, "section_a": first, "section_b": second, "text_a": " ".join(PAPERS[paper][first]),
                      "text_b": " ".join(sentences), "contradiction": True, "type": kind, "position": position,
                      "inserted": inserted, "conflicts_with": partner})
    for paper, first, second in CLEAN:
        pairs.append({"paper": paper, "section_a": first, "section_b": second, "text_a": " ".join(PAPERS[paper][first]),
                      "text_b": " ".join(PAPERS[paper][second]), "contradiction": False, "type": "", "position": "",
                      "inserted": "", "conflicts_with": ""})
    random.Random(SEED).shuffle(pairs)
    rng, codes = random.Random(CODE_SEED), []
    while len(codes) < len(pairs):
        code = "".join(rng.choice(CODE_LETTERS) for _ in range(4))
        if code not in codes:
            codes.append(code)
    for pair, code in zip(pairs, codes):
        pair["pair_id"] = code
    return pairs


def main() -> None:
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
    pairs = build_pairs()
    for folder in ("labelling", "labelling_key"):
        os.makedirs(os.path.join(out, folder), exist_ok=True)
    with open(os.path.join(out, "labelling", "pairs_to_label.csv"), "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["pair_id", "section_a_text", "section_b_text", "label"])
        for p in pairs:
            writer.writerow([p["pair_id"], f"[{p['section_a'].title()}] {p['text_a']}", f"[{p['section_b'].title()}] {p['text_b']}", ""])
    with open(os.path.join(out, "labelling_key", "pairs_key.csv"), "w", encoding="utf-8-sig", newline="") as handle:
        keys = ["pair_id", "contradiction", "type", "position", "paper", "section_a", "section_b", "inserted", "conflicts_with"]
        writer = csv.DictWriter(handle, fieldnames=keys, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(pairs)
    print(f"{len(pairs)} pairs written ({sum(p['contradiction'] for p in pairs)} with an inserted contradiction)")


if __name__ == "__main__":
    main()
