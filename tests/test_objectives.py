"""The general objective is found by its wording, whatever the paper calls the section (services/objectives.py)."""
from services import v7_explain
from services.objectives import find_general_objective, with_objective_role


def sections(*texts):
    names = ["abstract", "introduction", "methodology", "results", "conclusion"]
    return [{"name": name, "text": text} for name, text in zip(names, texts)]


ROLES = {"abstract": "abstract", "introduction": "introduction", "methodology": "methodology", "results": "results", "conclusion": "conclusion"}


def test_an_objective_stated_in_the_introduction_makes_it_the_objectives_part():
    paper = sections("Objective: This study examined whether quizzes help Grade 8 students learn algebra.",
                     "Students struggle with algebra. This study aims to determine whether a quiz app improves algebra achievement of Grade 8 students.",
                     "A quasi-experimental design was used with 120 students.", "Scores rose.", "The app helped.")
    result = with_objective_role(paper, ROLES)
    assert result["roles"]["introduction"] == "objectives"            # now compared with methodology, results, conclusion, abstract
    assert result["objective"]["section"] == "introduction" and "aims to determine" in result["objective"]["sentence"]


def test_each_way_of_stating_the_aim_is_recognised():
    for sentence in ("The general objective of this study is to evaluate the coherence of research manuscripts written by students.",
                     "The purpose of this study was to explore the lived experiences of public school teachers in Cebu.",
                     "It had three objectives: first, to compare the post-test scores of students who used the app with those who did not.",
                     "The research question was: Does eight weeks of use of the app improve Grade 8 algebra achievement?",
                     "This capstone project aims to develop a web and mobile system that checks manuscripts for inconsistencies.",
                     "The researchers sought to identify the factors that affect the retention of engineering students."):
        found = find_general_objective(sections("Abstract text here.", "Background. " + sentence, "", "", ""), ROLES)
        assert found and found["sentence"].startswith(sentence[:30]), sentence


def test_a_section_headed_as_the_objectives_keeps_its_role_and_the_results_never_become_the_objectives():
    paper = [{"name": "objectives of the study", "text": "This study aims to develop Resync, a system that checks research manuscripts."},
             {"name": "results", "text": "The main aim of this study was met: the system found most inconsistencies in the test papers."}]
    result = with_objective_role(paper, {"objectives of the study": "objectives", "results": "results"})
    assert result["roles"] == {"objectives of the study": "objectives", "results": "results"}
    assert result["objective"]["section"] == "objectives of the study"


def test_an_aim_stated_only_in_the_abstract_does_not_turn_the_abstract_into_the_objectives():
    paper = sections("Objective: This study tested whether a spaced-repetition app improves Grade 8 algebra achievement.",
                     "Algebra is hard for many students in public schools.", "", "", "")
    result = with_objective_role(paper, ROLES)
    assert result["roles"]["abstract"] == "abstract" and result["objective"]["section"] == "abstract"


def test_every_ai_pair_review_is_told_the_general_objective():
    token = v7_explain.PAPER_OBJECTIVE.set({"section": "introduction", "sentence": "This study aims to improve algebra achievement."})
    try:
        view = v7_explain._pair_view("results", "Scores rose.", "conclusion", "The app helped.", False)
        assert "This study aims to improve algebra achievement." in view["view_note"]
    finally:
        v7_explain.PAPER_OBJECTIVE.reset(token)
    assert "general objective" not in v7_explain._pair_view("results", "a", "conclusion", "b", False)["view_note"]


def test_a_methodology_that_states_the_aim_keeps_its_role_and_the_introduction_becomes_the_objectives():
    paper = sections("Abstract text about the study.",
                     "Many older adults live alone. This study aims to explore how they cope with loneliness in the province.",
                     "Objective: To determine how older adults in the province cope with loneliness. A survey was used with 120 respondents.",
                     "Most coped by prayer.", "Prayer helps.")
    result = with_objective_role(paper, ROLES)
    assert result["roles"]["methodology"] == "methodology"            # not taken away: the paper still has a methodology to check
    assert result["roles"]["introduction"] == "objectives"


def test_with_no_part_free_to_take_the_role_nothing_is_reassigned():
    paper = [{"name": "methodology", "text": "This study was conducted to determine how students cope with stress in school. A survey was used."},
             {"name": "results", "text": "Most coped well."}]
    result = with_objective_role(paper, {"methodology": "methodology", "results": "results"})
    assert result["roles"] == {"methodology": "methodology", "results": "results"}
    assert result["objective"]["section"] == "methodology"            # the aim is still found and used by the AI review


def test_a_paper_with_no_objective_is_not_scored_higher_for_lacking_one():
    from services import objectives
    assert objectives.objective_missing(None, {"abstract": "abstract", "methodology": "methodology"}) is True
    assert objectives.objective_missing({"section": "introduction", "sentence": "This study aims to test X."}, {"introduction": "introduction"}) is False
    assert objectives.objective_missing(None, {"objectives section": "objectives"}) is False   # a part headed as the objectives counts
    assert "no score" in objectives.NO_OBJECTIVE_NOTE
