import pytest
import json
import asyncio
from copy import deepcopy
from types import SimpleNamespace

import main
from services.scan_access import locked_scan_view


def test_locked_view_withholds_report_content_everywhere():
    full = {
        "access": {"unlocked": False, "unlock_cost": 1, "locked_counts": {}},
        "manuscript_sections": [
            {"name": "Results", "text": "Visible first section. First source. Second source. Third source."},
            {"name": "Discussion", "text": "HIDDEN_SECTION_TEXT"},
            {"name": "References", "text": "HIDDEN_REFERENCE_TEXT"}],
        "sections_analyzed": ["Results", "Discussion", "References"],
        "recommendations": [
            {"id": "r-2-1", "section": "Discussion", "original_sentence": "HIDDEN_ORIGINAL",
             "recommended_revision": "HIDDEN_REVISION"},
            {"id": "r-1-3", "section": "Results", "original_sentence": "Third source.",
             "recommended_revision": "HIDDEN_THIRD_REVISION"},
            {"id": "r-1-2", "section": "Results", "original_sentence": "Second source.",
             "recommended_revision": "Visible second revision.", "category": "claims"},
            {"id": "r-1-1", "section": "Results", "original_sentence": "First source.",
             "recommended_revision": "Visible first revision.", "category": "objectives"}],
        "citations": [{"raw": "HIDDEN_CITATION_ENTRY"}], "citations_audited": 1,
        "inconsistencies_found": 1,
        "inconsistencies": [{"evidence_a": "HIDDEN_FINDING_QUOTE", "explanation_why": "HIDDEN_FINDING_EXPLANATION"}],
        "manuscript_flow": [{"order": 1, "section_a": "Results", "section_b": "Discussion",
                             "scores": {"overall_coherence": 0.4}, "pair_weight": 0.5,
                             "culprit_sentences": {"section_a": [{"sentence": "HIDDEN_CULPRIT"}], "section_b": []},
                             "explanation": {"summary": "HIDDEN_PAIR_EXPLANATION"}}],
        "ai_synthesis": {"summary": "HIDDEN_SUMMARY", "strongest_pair": None, "weakest_pair": None},
        "score_breakdown": {"overall_score": 60, "band": "Needs Revision",
                            "dimensions": {"claim_support": 0.6}, "dimension_weights": {"claim_support": 1}},
    }
    original = deepcopy(full)
    locked = locked_scan_view(full)
    raw = json.dumps(locked)
    assert full == original
    assert locked["manuscript_sections"][0] == original["manuscript_sections"][0]
    for source, projected in zip(original["manuscript_sections"][1:], locked["manuscript_sections"][1:]):
        assert projected["name"] == source["name"] and projected["text"] is None
        assert len(projected["placeholder"]["heading"]) == len(source["name"])
        assert projected["placeholder"]["paragraphs"]
    assert [r["id"] for r in locked["recommendations"]] == ["r-1-1", "r-1-2"]
    assert [r["category"] for r in locked["recommendations"]] == ["objectives", "claims"]
    assert locked["access"]["locked_counts"] == {"sections": 2, "recommendations": 2, "citations": 1, "all_clear": 0, "minor_points": 0}
    assert locked["citations"] == locked["inconsistencies"] == []
    assert locked["manuscript_flow"][0]["scores"]["overall_coherence"] == 0.4
    assert locked["score_breakdown"]["dimension_weights"] == {"claim_support": 1}
    assert locked["inconsistencies_found"] == locked["citations_audited"] == 1
    for secret in ("HIDDEN_SECTION_TEXT", "HIDDEN_REFERENCE_TEXT", "HIDDEN_ORIGINAL", "HIDDEN_REVISION",
                   "HIDDEN_THIRD_REVISION", "HIDDEN_CITATION_ENTRY", "HIDDEN_FINDING_QUOTE",
                   "HIDDEN_FINDING_EXPLANATION", "HIDDEN_CULPRIT", "HIDDEN_PAIR_EXPLANATION", "HIDDEN_SUMMARY"):
        assert secret not in raw
    assert locked_scan_view(dict(original, access={"unlocked": True})) == dict(original, access={"unlocked": True})
    assert locked_scan_view({k: v for k, v in original.items() if k != "access"}) == {
        k: v for k, v in original.items() if k != "access"}


def test_all_clear_excludes_hidden_suggestions_unreviewed_and_invalid_pairs():
    full = {"access": {"unlocked": False}, "manuscript_sections": [
        {"name": "Intro", "text": "Visible."}, {"name": "Method", "text": "Hidden."}],
        "recommendations": [
            {"section": "Intro", "original_sentence": "Visible.", "pair_order": 1, "recommended_revision": "A suggestion."},
            {"section": "Method", "pair_order": 2, "recommended_revision": "Another suggestion."},
            {"section": "Method", "pair_order": 3, "recommended_revision": "Hidden advice."},
            {"section": "Method", "pair_order": 4, "recommended_revision": " ** ` "}],
        "manuscript_flow": [
            {"order": order, "section_a": "Intro", "section_b": "Method", "severity": "None",
             "scores": {"overall_coherence": 0.8}, "culprit_sentences": {}}
            for order in range(1, 7)],
        "citations": [], "inconsistencies": [], "ai_synthesis": {"summary": None}}
    full["manuscript_flow"][4]["scores"]["overall_coherence"] = None
    full["manuscript_flow"][5]["section_b"] = "Intro"
    locked = locked_scan_view(full)
    assert len(locked["recommendations"]) == 2
    # Of the reviewed valid pairs, the unlocked list has one without usable advice.
    unlocked_clear = [pair for pair in full["manuscript_flow"][:4]
                      if pair["severity"] == "None" and not any(
                          rec["pair_order"] == pair["order"] and rec["recommended_revision"].strip(" *`")
                          for rec in full["recommendations"])]
    assert len(unlocked_clear) == locked["access"]["locked_counts"]["all_clear"] == 1
    assert "Hidden advice." not in json.dumps(locked)


def test_placeholders_are_bounded_deterministic_and_do_not_echo_withheld_words():
    words = ("albatross ambergris anemone antelope aperture armadillo asparagus avalanche "
             "basilisk bellflower blackbird bluegrass breadfruit brontosaurus buttercup "
             "caterpillar chamomile chestnut cinnamon clockwork cloudburst coralreef "
             "crocodile dandelion dragonfly eucalyptus firefly flamingo foxglove "
             "galapagos gardenia goldfinch grapeseed grasshopper hammerhead hawthorn "
             "hibiscus honeycomb hummingbird jacaranda kingfisher lavender lemongrass "
             "magnolia marigold moonflower nightingale oleander peppermint periwinkle "
             "pineapple primrose rhinoceros rosemary sandpiper seahorse snowdrop "
             "starfish sunflower tamarind tangerine watercress woodpecker").split()
    assert len(set(words)) >= 50 and all(len(word) >= 6 for word in words)
    full = {
        "analysis_run_id": "fixed-scan", "access": {"unlocked": False},
        "manuscript_sections": [{"name": "First", "text": "Readable opening."}] + [
            {"name": f"Chapter {index}", "text": " ".join(words) + "\n" + "a" * 9000}
            for index in range(12)],
        "recommendations": [], "citations": [], "inconsistencies": [],
        "ai_synthesis": {"summary": None}, "manuscript_flow": [],
    }
    locked = locked_scan_view(full)
    assert locked == locked_scan_view(full)
    assert locked != locked_scan_view(dict(full, analysis_run_id="another-scan"))
    placeholders = [section["placeholder"] for section in locked["manuscript_sections"][1:]]
    assert all(len(item["heading"]) == len(section["name"]) for item, section in zip(placeholders, full["manuscript_sections"][1:]))
    assert all(len(item["paragraphs"]) == 2 for item in placeholders[:10])
    assert all(sum(map(len, item["paragraphs"])) + len(item["heading"]) <= 4000 for item in placeholders)
    assert sum(len(item["heading"]) + sum(map(len, item["paragraphs"])) for item in placeholders) <= 40000
    assert len(placeholders[0]["paragraphs"][0]) % 40 == 0
    raw = json.dumps(locked).lower()
    assert all(word not in raw for word in words)
    assert all("placeholder" not in section for section in locked_scan_view(dict(full, access={"unlocked": True}))["manuscript_sections"])


def test_scan_provision_keeps_zero_balance_and_rate_limit(monkeypatch):
    calls = []

    class DB:
        def table(self, name):
            self.name = name
            return self

        def select(self, *_):
            return self

        def eq(self, *_):
            return self

        def insert(self, *_):
            return self

        def execute(self):
            return SimpleNamespace(data=[{"user_id": "owner"}])

    async def check(user):
        calls.append(("rate", user))

    async def balance(user):
        calls.append(("balance", user))
        return 0

    async def forbidden(*_):
        raise AssertionError("scan debit must not run")

    monkeypatch.setattr(main, "_check_scan_rate_limit", check)
    monkeypatch.setattr(main, "quota_reached", lambda: False)   # an earlier test may have left the shared AI quota state blocked
    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", DB)
    monkeypatch.setattr(main.credits_service, "get_balance", balance)
    monkeypatch.setattr(main.credits_service, "debit_scan_credit", forbidden)
    run_id, _, remaining = asyncio.run(main._provision_analysis_run(main.ScanRequest(user_id="owner")))
    assert run_id and remaining == 0 and calls == [("rate", "owner"), ("balance", "owner")]


def test_get_and_manuscript_routes_use_locked_view(monkeypatch):
    unlocked = {"value": False}
    result = {"access": {"unlocked": False, "unlock_cost": 1},
              "manuscript_sections": [{"name": "First", "text": "Visible first."},
                                      {"name": "Second", "text": "SECRET SECOND."}],
              "recommendations": [], "citations": [], "inconsistencies": [],
              "ai_synthesis": {"summary": "SECRET SUMMARY"}, "manuscript_flow": [],
              "doc_url": "https://docs.google.com/document/d/example/edit"}

    class DB:
        def table(self, *_):
            return self

        def select(self, *_):
            return self

        def eq(self, *_):
            return self

        def execute(self):
            return SimpleNamespace(data=[{"analysis_run_id": "run", "user_id": "owner",
                                          "analysis_run_status": "completed", "analysis_run_result_json": result,
                                          "analysis_run_is_unlocked": unlocked["value"]}])

    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", DB)
    response = asyncio.run(main.get_scan_status("run", "owner"))
    preview = asyncio.run(main.get_manuscript_preview("run", authenticated_user_id="owner"))
    assert response.result["manuscript_sections"][1]["text"] is None
    assert "SECRET" not in json.dumps(response.model_dump(mode="json"))
    assert preview == {"available": True, "text": "Visible first."}
    unlocked["value"] = True
    assert asyncio.run(main.get_manuscript_preview("run", authenticated_user_id="owner"))["text"] == "Visible first.\n\nSECRET SECOND."
    result.pop("access")
    result["doc_url"] = "legacy.docx"
    assert asyncio.run(main.get_manuscript_preview("run", authenticated_user_id="owner"))["text"] == "Visible first.\n\nSECRET SECOND."


def test_blocks_are_withheld_in_serialized_locked_view():
    result = {"access": {"unlocked": False}, "manuscript_sections": [
        {"name": "First", "text": "Visible", "blocks": [{"type": "table", "rows": [["visible cell"]]}]},
        {"name": "Second", "text": "secret paragraph", "display_name": "Second",
         "blocks": [{"type": "paragraph", "text": "secret paragraph"},
                    {"type": "table", "rows": [["secret cell"]]}]},
        {"name": "Legacy", "text": "legacy secret"}],
        "recommendations": [], "citations": [], "inconsistencies": [],
        "ai_synthesis": {"summary": None}, "manuscript_flow": []}
    locked = locked_scan_view(result)
    raw = json.dumps(locked)
    assert "visible cell" in raw
    assert all(secret not in raw for secret in ("secret paragraph", "secret cell", "legacy secret"))
    assert "blocks" not in locked["manuscript_sections"][1]
    result["access"]["unlocked"] = True
    assert "secret cell" in json.dumps(locked_scan_view(result))


def test_legacy_google_preview_requires_owner_and_unlock_before_cache(monkeypatch):
    result = {"access": {"unlocked": False}, "doc_url": "https://docs.google.com/document/d/example/edit"}

    class DB:
        def table(self, *_): return self
        def select(self, *_): return self
        def eq(self, *_): return self
        def execute(self): return SimpleNamespace(data=[{"user_id": "owner", "analysis_run_result_json": result, "analysis_run_is_unlocked": result.get("access", {}).get("unlocked", False)}])

    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", DB)
    monkeypatch.setitem(main._manuscript_cache, "legacy-test", {
        "text": "cached secret", "expires_at": main.time.time() + 60, "fetched_at": main.time.time()})
    preview = lambda user: asyncio.run(main.get_manuscript_preview("legacy-test", authenticated_user_id=user))
    assert preview("other") == {"available": False, "reason": "unreachable"}
    assert preview("owner") == {"available": False, "reason": "locked"}
    assert asyncio.run(main.get_manuscript_preview("legacy-test", nocache=True, authenticated_user_id="owner")) == {
        "available": False, "reason": "locked"}
    result.pop("access")
    assert preview("owner") == {"available": False, "reason": "locked"}
    result["access"] = {"unlocked": True}
    assert preview("owner")["text"] == "cached secret"
    assert preview("other") == {"available": False, "reason": "unreachable"}


def test_real_scan_response_serializes_current_and_legacy_locked_sections():
    for current in (False, True):
        sections = [{"name": "First", "text": "visible paragraph"},
                    {"name": "Second", "text": "withheld paragraph"}]
        if current:
            sections[0]["blocks"] = [{"type": "table", "rows": [["visible cell"]]}]
            sections[1]["blocks"] = [{"type": "paragraph", "text": "withheld paragraph"},
                                      {"type": "table", "rows": [["withheld cell"]]}]
            sections[1]["display_name"] = "Second"
        response = main.ScanResponse(status="completed", analysis_run_id="run", user_id="owner", manuscript_id="ms",
                                     doc_url="", overall_coherence_score=1, sections_analyzed=["First", "Second"],
                                     manuscript_sections=sections, access={"unlocked": False}, manuscript_flow=[],
                                     inconsistencies_found=0, inconsistencies=[], recommendations=[],
                                     ai_synthesis={"summary": None}, citations_audited=0, citations=[],
                                     db_save_status="saved", notification_dispatched=False)
        full = response.model_dump(mode="json")
        locked = main.ScanResponse.model_validate(locked_scan_view(full)).model_dump_json()
        assert "visible paragraph" in locked and "withheld paragraph" not in locked and "withheld cell" not in locked
        if current:
            assert "visible cell" in locked
        full["access"]["unlocked"] = True
        unlocked = main.ScanResponse.model_validate(locked_scan_view(full)).model_dump_json()
        assert "withheld paragraph" in unlocked
        assert ("withheld cell" in unlocked) is current


def test_no_scan_starts_while_the_ai_has_no_quota_left(monkeypatch):
    """Mandatory rule: nothing is saved and nothing starts; the person gets the plain message and stays on the confirm step."""
    async def allowed(user):
        return None

    monkeypatch.setattr(main, "_check_scan_rate_limit", allowed)
    monkeypatch.setattr(main, "quota_reached", lambda: True)
    monkeypatch.setattr(main.DatabasePersistenceService, "get_client", lambda: (_ for _ in ()).throw(AssertionError("no row may be created")))
    with pytest.raises(main.HTTPException) as refused:
        asyncio.run(main._provision_analysis_run(main.ScanRequest(user_id="owner")))
    assert refused.value.status_code == 503 and refused.value.detail == main.AI_LIMIT_MESSAGE


def test_a_scan_stopped_by_the_ai_limit_is_reported_with_the_plain_message():
    assert main._failure_message("abcdef123456", main.AIQuotaReached()) == main.AI_LIMIT_MESSAGE
    assert main._safe_refusal(main.AI_LIMIT_MESSAGE)


def test_a_scan_refused_for_the_ai_quota_does_not_use_up_the_rate_limit(monkeypatch):
    """Retrying while scans are blocked must not run into 'Too many scans started recently': refused attempts are not counted."""
    counted = []

    async def count(user):
        counted.append(user)

    monkeypatch.setattr(main, "_check_scan_rate_limit", count)
    monkeypatch.setattr(main, "quota_reached", lambda: True)
    for _ in range(3):
        with pytest.raises(main.HTTPException) as refused:
            asyncio.run(main._provision_analysis_run(main.ScanRequest(user_id="owner")))
        assert refused.value.status_code == 503
    assert counted == []


def test_a_locked_preview_does_not_quote_the_paper_through_the_area_review():
    from services import scan_access
    result = {"access": {"unlocked": False}, "manuscript_sections": [], "manuscript_flow": [], "recommendations": [], "citations": [], "inconsistencies": [],
              "ai_synthesis": {"summary": "s", "review_status": {"area_review": {"claim_support": {
                  "status": "ran", "comparisons": [{"quote_a": "a private sentence", "quote_b": "another"}]}}}}}
    view = scan_access.locked_scan_view(result)
    assert view["ai_synthesis"]["review_status"]["area_review"]["claim_support"] == {"status": "ran", "comparisons": []}
    assert result["ai_synthesis"]["review_status"]["area_review"]["claim_support"]["comparisons"]   # the stored report keeps them
