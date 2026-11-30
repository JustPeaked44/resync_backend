"""A two-column journal paper converted to Word, and other layouts that hid a paper's parts (scoring-2026-11-30.4).

2026-11-30: a Frontiers paper converted to Word (each printed line "left column <tab> right column") was read as Introduction,
Statement of the problem and Data analysis only: 2 pairs were checked and it scored 100, although it claims an effect from a
correlational design."""
from services.parser import ManuscriptParserService as Parser
from services import v7_scan


def prose(topic, n):
    return " ".join(f"The {topic} part of this paper says something useful about teachers here, sentence {i}." for i in range(n))


def test_a_heading_joined_to_the_other_columns_text_gets_its_own_line():
    lines = ["teacher SES and how this may affect their overall teaching performance. \t2 Methodology",
             "3 Results \texamination (Table 4) accounted for the increasing trend. Still, the",
             "Sex \tClassification as male or female"]
    assert Parser._split_column_headings(lines) == [
        "teacher SES and how this may affect their overall teaching performance.", "2 Methodology",
        "3 Results", "examination (Table 4) accounted for the increasing trend. Still, the",
        "Sex \tClassification as male or female"]


def test_two_columns_joined_by_tabs_are_read_left_column_first():
    left = [f"left column line {i} of the first page goes on" for i in range(120)]
    right = [f"right column line {i} of the first page goes on" for i in range(120)]
    lines = [f"{a} \t{b}" for a, b in zip(left, right)]
    assert Parser._unweave_columns(lines) == left + right
    # an ordinary file with a few tabbed lines is left as it is
    ordinary = ["Name \tValue of the first field in the form"] * 3 + [prose("intro", 1)] * 50
    assert Parser._unweave_columns(ordinary) == ordinary


def test_a_numbered_heading_in_sentence_case_is_found_and_text_lines_are_not():
    role = lambda line: Parser._detect_heading_role(line, __import__("re").compile(r"(?i)^(chapter\s+[ivxlcdm\d]+[\:\.-]?|section\s+[\d\.]+|[\d\.]+)\s*"))
    assert role("5 Conclusion and recommendations") == "conclusion"
    assert role("(TIMSS 2019 International Results in Mathematics and Science, 2019)") is None
    assert role("Results-based Management System (RPMS) ratings for") is None
    assert role("Analysis-Design Phase") == "methodology"


def test_numbering_that_goes_back_is_text_read_out_of_order_not_a_new_part():
    text = "\n".join(["1 Introduction", prose("introduction", 20), "2 Methodology", prose("methods", 3), "1.2 Statement of the problem",
                      prose("methods", 20), "3 Results", prose("results", 20), "4 Discussion", prose("discussion", 20),
                      "5 Conclusion", prose("conclusion", 10)])
    found = Parser.auto_detect_sections(text)
    assert list(found["sections"]) == ["introduction", "methodology", "results", "discussion", "conclusion"]
    assert "statement of the problem" not in found["sections"]


def test_an_abstract_printed_without_a_heading_before_the_keywords_is_the_abstract():
    abstract = "The study evaluated the quality of graduates. " + prose("abstract", 12)
    text = "\n".join(["An exploration of teacher quality", abstract, "KEYWORDS", "teacher education, licensure",
                      "1 Introduction", prose("introduction", 40), "2 Methodology", prose("methods", 30), "3 Results", prose("results", 30),
                      "4 Discussion", prose("discussion", 30), "5 Conclusion", prose("conclusion", 10)])
    result = Parser.parse_for_scan(text, None, None)
    assert result["section_order"][0] == "abstract" and result["section_roles"]["abstract"] == "abstract"
    assert result["parsed_sections"]["abstract"] == abstract


def section(name, text):
    return {"name": name, "text": text}


def flow_for(sections):
    raw = [{"index_a": a, "index_b": b, "scores": {"pair_weight": 1, "overall_coherence": 0.8, "objectives_alignment": 0.8,
                                                  "methodology_fit": 0.8, "numeric_consistency": 0.8, "claim_support": 0.8}}
           for a in range(len(sections)) for b in range(a + 1, len(sections))]
    return v7_scan.assemble_flow(sections, raw)


def test_results_with_no_method_at_all_are_a_moderate_problem():
    sections = [section("Introduction", prose("introduction", 10)), section("Results", "The mean score was 4.2 overall. " + prose("results", 8)),
                section("Conclusion", prose("conclusion", 5))]
    roles = {"Introduction": "introduction", "Results": "results", "Conclusion": "conclusion"}
    flow = flow_for(sections)
    v7_scan.apply_missing_part_conflicts(flow, sections, roles)
    found = [p for p in flow if p["explanation"] and p["explanation"]["highlighted_inconsistencies"]]
    assert len(found) == 1 and found[0]["explanation"]["severity"] == "Moderate"
    assert found[0]["explanation"]["failed_dimension"] == "methodology_fit"
    assert found[0]["explanation"]["highlighted_inconsistencies"][0]["what"] == "No Methodology section was found"


def test_a_method_the_headings_did_not_show_or_a_proposal_without_results_is_not_flagged():
    roles = {"Introduction": "introduction", "Results": "results", "Conclusion": "conclusion"}
    described = [section("Introduction", "The respondents answered a questionnaire; the sample was 200 and the procedure took a week. "
                         + prose("introduction", 10)), section("Results", prose("results", 8)), section("Conclusion", prose("conclusion", 5))]
    flow = flow_for(described)
    v7_scan.apply_missing_part_conflicts(flow, described, roles)
    assert not any(p["explanation"] for p in flow)
    proposal = [section("Introduction", prose("introduction", 10)), section("Methodology", prose("methods", 10))]
    flow = flow_for(proposal)
    v7_scan.apply_missing_part_conflicts(flow, proposal, {"Introduction": "introduction", "Methodology": "methodology"})
    assert not any(p["explanation"] for p in flow)
