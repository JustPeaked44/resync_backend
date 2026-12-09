"""A scan can be limited to the sections a person chooses; nothing else is previewed, rated, scored or reported."""
import asyncio
import io
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import main
from services import parser, section_selection, v7_scan
from services.section_selection import apply_selection, clean_selection, normalize, scannable_names

FILL = (" This part goes on to describe the study in ordinary sentences, so that it is long enough to be a real part of the paper "
        "and not a table label or a short statement that the scan leaves out before it compares the parts.")
SECTIONS = {
    "Abstract": "The abstract says what the study found about students." + FILL,
    "Introduction": "The introduction explains why students need guidance." + FILL,
    "Review of Related Literature": "Earlier work says guidance matters to students." + FILL,
    "Objectives of the Study": "This study aims to test guidance for students." + FILL,
    "Methodology": "We surveyed students about the guidance they received." + FILL,
    "References": "Smith, J. (2020). Guidance for students. Journal of Study.",
}
ROLES = {"Abstract": "abstract", "Introduction": "introduction", "Review of Related Literature": "literature",
         "Objectives of the Study": "objectives", "Methodology": "methodology", "References": "references"}


@pytest.fixture(autouse=True)
def identity_calibration(monkeypatch):
    monkeypatch.setattr(v7_scan, "CALIBRATION", ((0.0, 0.0), (1.0, 1.0)))
    monkeypatch.setattr(main, "check_research_paper", lambda *_, **__: {"ok": True, "reason": ""})


# ---- the selection rules on their own -----------------------------------------------------------------------------------

def test_a_choice_is_cleaned_from_a_list_or_a_json_field():
    assert clean_selection(["Abstract", " abstract ", "Objectives  of the Study", 5, ""]) == ["Abstract", "Objectives of the Study"]
    assert clean_selection('["Abstract", "Methodology"]') == ["Abstract", "Methodology"]


@pytest.mark.parametrize("value", [None, [], "", "not json", '{"a": 1}', 7, [3, None]])
def test_no_readable_choice_means_every_section(value):
    assert clean_selection(value) is None


def test_names_match_without_case_spacing_or_a_repeat_suffix():
    assert normalize("  Methodology (2) ") == normalize("methodology")


def test_only_chosen_sections_are_kept_and_unchosen_ones_leave_no_trace():
    sections = [{"name": name, "text": text} for name, text in SECTIONS.items() if name != "References"]
    excluded = [{"name": "References", "reason": "x"}, {"name": "Acknowledgements", "reason": "y"}]
    kept, left_out, info = apply_selection(sections, excluded, ["abstract", "Objectives of the Study", "Nonsense"], ROLES)
    assert [s["name"] for s in kept] == ["Abstract", "Objectives of the Study"]
    assert left_out == [] and info["not_found"] == ["Nonsense"] and info["references"] is False
    _, left_out, info = apply_selection(sections, excluded, ["Abstract", "References"], ROLES)
    assert [item["name"] for item in left_out] == ["References"] and info["references"] is True


def test_no_choice_changes_nothing():
    sections, excluded = [{"name": "A", "text": "x"}], [{"name": "References", "reason": "r"}]
    assert apply_selection(sections, excluded, None, ROLES)[:2] == (sections, excluded)
    assert apply_selection(sections, excluded, None, ROLES)[2]["active"] is False


def test_the_names_on_offer_are_the_comparable_sections_and_the_reference_list():
    sections = [{"name": "Abstract"}, {"name": "Methodology"}]
    excluded = [{"name": "Acknowledgements"}, {"name": "References"}]
    assert scannable_names(sections, excluded, ROLES) == ["Abstract", "Methodology", "References"]


def test_a_choice_is_part_of_what_makes_two_scans_the_same():
    assert section_selection.selection_key(["B", "a"]) == section_selection.selection_key(["A", "b"])
    assert section_selection.selection_key(None) != section_selection.selection_key(["a"])


def test_the_request_accepts_a_list_or_a_form_string():
    assert main.ScanRequest(user_id="u", selected_sections=["Abstract"]).selected_sections == ["Abstract"]
    assert main.ScanRequest(user_id="u", selected_sections='["Abstract", "Methodology"]').selected_sections == ["Abstract", "Methodology"]
    assert main.ScanRequest(user_id="u").selected_sections is None


# ---- the whole pipeline -------------------------------------------------------------------------------------------------

def run_scan(monkeypatch, selected=None, doc_url=None, payload=b"doc", parsed=SECTIONS, roles=ROLES):
    seen = {"ml": [], "explained": [], "audited": [], "ai_text": [], "saved": None}

    class DB:
        def table(self, *_): return self
        def select(self, *_): return self
        def update(self, payload):
            self.updated = True
            return self
        def eq(self, *_): return self
        def single(self): return self
        def execute(self):
            return SimpleNamespace(data=[{}] if getattr(self, "updated", False) else {})

    async def ingest(*_, **kwargs):
        return ("raw manuscript", None) if kwargs.get("include_metadata") else "raw manuscript"

    def parse(*_):
        return {"parsed_sections": dict(parsed), "section_order": list(parsed), "section_roles": dict(roles), "structure": "headings"}

    def ml_v7(items):
        seen["ml"].append([item["name"] for item in items])
        ok = {"overall_coherence": 0.9, "objectives_alignment": 0.9, "methodology_fit": 0.9, "numeric_consistency": 0.9,
              "claim_support": 0.9, "pair_weight": 0.5}
        return {"pairs": [{"index_a": i, "index_b": i + 1, "scores": ok, "culprits_a": [], "culprits_b": []} for i in range(len(items) - 1)]}

    async def explain(sections, flow, section_roles, full_check_task=None, whole_paper_scanned=True):
        seen.setdefault("whole_paper", []).append(whole_paper_scanned)
        seen["explained"].append(([s["name"] for s in sections], [(p["section_a"], p["section_b"]) for p in flow]))
        return [], [], {"summary": "ok"}

    async def citation(references_text, body_text=None):
        seen["audited"].append(references_text)
        return {"citations": [], "crossmatch": {}}

    async def save(**kwargs):
        seen["saved"] = kwargs
        return {"status": "success"}

    async def notify(**_): return True

    async def gdoc_payload(url, filename=None): return None, filename
    async def gdoc_text(url): return "raw manuscript"
    async def no_cache(*_): return None

    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", lambda: DB())
    monkeypatch.setattr(main.DatabasePersistenceService, "save_scan_transaction", save)
    monkeypatch.setattr(main.DocumentIngestionService, "extract_plaintext_from_upload", ingest)
    monkeypatch.setattr(parser.ManuscriptParserService, "parse_manuscript_sections", parse)
    monkeypatch.setattr(main.ml_client, "analyze_v7", ml_v7)
    monkeypatch.setattr(main.ml_client, "analyze_ai_text", lambda texts: seen["ai_text"].append(sorted(texts)) or
                        {"overall_score": None, "section_scores": {}, "flagged_sections": [], "disclaimer": ""})
    monkeypatch.setattr(main, "explain_flow", explain)
    monkeypatch.setattr(main.CitationAuditService, "audit_citations", citation)
    monkeypatch.setattr(main.NotificationDeliveryService, "send_scan_completion_alert", notify)
    monkeypatch.setattr(main, "google_doc_payload", gdoc_payload)
    monkeypatch.setattr(main, "google_doc_text", gdoc_text)
    monkeypatch.setattr(main.SectionCache, "find", no_cache)
    monkeypatch.setattr(main.SectionCache, "save_in_background", lambda *args: None)
    main._scanned_manuscripts.clear()
    req = main.ScanRequest(user_id="user", manuscript_title="T", filename="t.docx" if payload else None, doc_url=doc_url,
                           selected_sections=selected)
    result = asyncio.run(main._execute_scan_pipeline(req, "run", "ms", 4, payload, "t.docx" if payload else None))
    return result.model_dump(mode="json"), seen


def test_parts_left_out_are_not_reported_as_missing(monkeypatch):
    _, seen = run_scan(monkeypatch, selected=["Abstract", "Objectives of the Study"])
    assert seen["whole_paper"] == [False]            # "no Methodology was found" would blame a part the person chose not to scan
    _, seen = run_scan(monkeypatch, selected=list(SECTIONS))
    assert seen["whole_paper"] == [True]             # choosing everything is the same as choosing nothing
    _, seen = run_scan(monkeypatch)
    assert seen["whole_paper"] == [True]


def test_without_a_choice_every_section_is_scanned_as_before(monkeypatch):
    result, seen = run_scan(monkeypatch)
    assert result["sections_analyzed"] == ["Abstract", "Introduction", "Review of Related Literature", "Objectives of the Study", "Methodology"]
    assert "selected_sections" not in result and seen["audited"] == [SECTIONS["References"]]


def test_only_abstract_and_objectives_are_scanned_previewed_and_reported(monkeypatch):
    result, seen = run_scan(monkeypatch, selected=["Abstract", "Objectives of the Study"])
    names = ["Abstract", "Objectives of the Study"]
    assert result["sections_analyzed"] == names and result["selected_sections"] == names
    assert [s["name"] for s in result["manuscript_sections"]] == names                       # the preview
    assert seen["ml"][0] == names                                                            # the model rated only these
    assert seen["explained"] == [(names, [("Abstract", "Objectives of the Study")])]         # the AI saw only this pair
    assert seen["ai_text"] == [sorted(names)]
    assert [(p["section_a"], p["section_b"]) for p in result["manuscript_flow"]] == [("Abstract", "Objectives of the Study")]
    assert seen["saved"]["sections_analyzed"] == names                                       # and so is what is stored
    assert {name for part in result["pairing"].get("sections_left_out", []) for name in [part["name"]]} <= set(names)


def test_nothing_unchosen_appears_anywhere_in_the_report(monkeypatch):
    result, _ = run_scan(monkeypatch, selected=["Abstract", "Objectives of the Study"])
    explanation_of_the_rules = ("roles", "rules")   # fixed text that names every kind of section, whatever was chosen
    text = str({k: v for k, v in result["pairing"].items() if k not in explanation_of_the_rules}) + str(result["manuscript_flow"]) + str(result["manuscript_sections"]) + str(result["scoring"])
    for unchosen in ("Introduction", "Review of Related Literature", "Methodology", "References"):
        assert unchosen not in text


def test_a_pair_is_only_compared_when_both_of_its_sections_are_chosen(monkeypatch):
    # objectives and methodology follow each other, but their roles must agree, so they are a cross-section pair
    result, seen = run_scan(monkeypatch, selected=["Objectives of the Study", "Methodology"])
    pairs = [(p["section_a"], p["section_b"]) for p in result["manuscript_flow"]]
    assert pairs == [("Objectives of the Study", "Methodology")]
    for a, b in pairs:
        assert {a, b} <= {"Objectives of the Study", "Methodology"}


def test_two_chosen_sections_whose_roles_need_not_agree_are_still_paired(monkeypatch):
    # every chosen section is paired with every other chosen section, whatever their roles
    result, seen = run_scan(monkeypatch, selected=["Introduction", "Methodology"])
    assert [(p["section_a"], p["section_b"]) for p in result["manuscript_flow"]] == [("Introduction", "Methodology")]

def test_the_reference_list_is_audited_only_when_it_is_chosen(monkeypatch):
    _, seen = run_scan(monkeypatch, selected=["Abstract", "Methodology"])
    assert seen["audited"] == [""]
    result, seen = run_scan(monkeypatch, selected=["Abstract", "Methodology", "References"])
    assert seen["audited"] == [SECTIONS["References"]]
    assert result["sections_analyzed"] == ["Abstract", "Methodology"]


def test_a_google_docs_link_is_narrowed_the_same_way_as_an_upload(monkeypatch):
    names = ["Abstract", "Objectives of the Study"]
    upload, _ = run_scan(monkeypatch, selected=names)
    link, seen = run_scan(monkeypatch, selected=names, payload=None, doc_url="https://docs.google.com/document/d/abcdefghijklmnop/edit")
    assert link["sections_analyzed"] == upload["sections_analyzed"] == names
    assert [s["name"] for s in link["manuscript_sections"]] == names and seen["ml"][0] == names
    assert link["overall_coherence_score"] == upload["overall_coherence_score"]


def test_one_section_alone_cannot_be_scored(monkeypatch):
    with pytest.raises(HTTPException) as error:
        run_scan(monkeypatch, selected=["Abstract"])
    assert error.value.status_code == 422 and error.value.detail == section_selection.TOO_FEW_MESSAGE
    assert main._safe_refusal(error.value.detail)      # the person is shown this message, not a generic failure


def test_a_choice_that_matches_nothing_is_refused_with_a_clear_message(monkeypatch):
    with pytest.raises(HTTPException) as error:
        run_scan(monkeypatch, selected=["Appendix Z", "Glossary"])
    assert error.value.status_code == 422 and error.value.detail == section_selection.NO_MATCH_MESSAGE


def test_a_rescan_with_another_choice_is_not_reported_as_unchanged(monkeypatch):
    first, _ = run_scan(monkeypatch, selected=["Abstract", "Objectives of the Study"])
    assert first["rescan_unchanged"] is False
    key = ("user", main.SectionCache.content_hash(b"doc", None), section_selection.selection_key(None))
    assert key not in main._scanned_manuscripts


# ---- the outline offers the same names the scan uses --------------------------------------------------------------------

def test_the_outline_lists_the_names_a_scan_can_be_limited_to(monkeypatch):
    text = "Title of Study\n\nABSTRACT\n" + "The study looks at guidance. " * 40 + "\nINTRODUCTION\n" + "This study is about guidance. " * 40 \
        + "\nMETHODOLOGY\n" + "We used a survey of students. " * 40 + "\nREFERENCES\nSmith 2020. Guidance. Journal."

    async def fetch(url): return text
    monkeypatch.setattr(main.DocumentIngestionService, "fetch_plaintext_from_gdoc", staticmethod(fetch))
    main._outline_cache.clear()
    result = asyncio.run(main.manuscript_outline(file=None, doc_url="https://docs.google.com/document/d/selection-outline/edit",
                                                 template_toc=None, authenticated_user_id="user"))
    main._outline_cache.clear()   # the cache is shared with the other outline tests
    assert [n.lower() for n in result.scan_sections] == ["abstract", "introduction", "methodology", "references"]


def test_a_missing_methodology_is_reported_for_a_whole_paper_but_not_for_a_chosen_part():
    results = "We report what the students answered about their guidance. " * 12
    sections = [{"name": "Results", "text": results}, {"name": "Discussion", "text": results + "More text here. " * 5}]
    roles = {"Results": "results", "Discussion": "discussion"}

    def flow():
        return [{"order": 1, "index_a": 0, "index_b": 1, "adjacent": True, "section_a": "Results", "section_b": "Discussion",
                 "scores": {"overall_coherence": 0.9}, "explanation": None}]
    whole = flow()
    v7_scan.apply_missing_part_conflicts(whole, sections, roles)
    assert whole[0]["explanation"] and any("No Methodology" in item["what"] for item in whole[0]["explanation"]["highlighted_inconsistencies"])
    import inspect
    assert inspect.signature(v7_scan.explain_flow).parameters["whole_paper_scanned"].default is True
