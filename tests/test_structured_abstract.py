"""A structured abstract (Background / Methods / Results / Conclusions subheadings) stays inside the Abstract (scoring-2026-11-30.3).
Before, a PLOS ONE paper's abstract parts were read as the paper's own Methods, Results and Conclusion: the scan compared the abstract
with itself, flagged three "missing links" inside it, and never compared the abstract's article count with the real Methods."""
from services.parser import ManuscriptParserService


def para(topic, n):
    return " ".join(f"This sentence describes the {topic} of the study in plain words number {i}." for i in range(n))


def paper(abstract_parts=True):
    parts = ["Title of a study on student depression", "Abstract"]
    if abstract_parts:
        parts += ["Background", para("background", 4), "Methods", para("methods", 4), "Results", para("results", 5),
                  "Conclusions", para("conclusion", 3)]
    else:
        parts += [para("summary", 12)]
    parts += ["Introduction", para("introduction", 40), "Methods", para("methods", 50), "Results", para("results", 50),
              "Discussion", para("discussion", 40), "Conclusions", para("conclusion", 12), "References", "Author A. 2020. A title. Journal 1(1)."]
    return "\n".join(parts)


def test_a_structured_abstract_is_one_abstract_and_the_paper_keeps_its_own_sections():
    result = ManuscriptParserService.parse_for_scan(paper(), None, None)
    order = result["section_order"]
    assert order == ["abstract", "introduction", "methods", "results", "discussion", "conclusions", "references"]
    abstract = result["parsed_sections"]["abstract"]
    assert "describes the background" in abstract and "describes the conclusion" in abstract
    # the paper's own Methods and Results are the long ones, not the abstract's short paragraphs
    for name in order[1:]:
        if result["section_roles"].get(name) in ("methodology", "results"):
            assert len(result["parsed_sections"][name].split()) > 300
    assert not any(name.endswith("(2)") for name in order)


def test_a_paper_without_a_structured_abstract_is_split_as_before():
    plain = ManuscriptParserService.parse_for_scan(paper(abstract_parts=False), None, None)
    folded, unfolded = ManuscriptParserService._fold_structured_abstract(
        plain["parsed_sections"], plain["section_order"], plain["section_roles"], plain["display_names"])[1], plain["section_order"]
    assert folded == unfolded


def test_a_short_paper_whose_sections_are_all_brief_is_not_folded():
    """Short sections in their usual order after the Abstract are the paper itself when nothing starts over after them."""
    sections = {"abstract": para("summary", 5), "introduction": para("introduction", 5), "methodology": para("methods", 5),
                "results": para("results", 5), "discussion": para("discussion", 5), "conclusion": para("conclusion", 3), "references": "x"}
    roles = {"abstract": "abstract", "introduction": "introduction", "methodology": "methodology", "results": "results",
             "discussion": "discussion", "conclusion": "conclusion", "references": "references"}
    _, order, _, _ = ManuscriptParserService._fold_structured_abstract(sections, list(sections), roles, {})
    assert order == list(sections)
