"""Every point lost has a card in "To fix" (scoring-2026-12-01.1).

A report once lost 4 x 5 points to four Minor problems but showed one recommendation: the advice for the other three quoted supporting
text (a diagram or screen description, a label) and was filtered out, while the grade still cost points. Now a graded problem whose
advice is all filtered costs nothing and is not listed, and one whose sentence is already shown for another pair counts once."""
from services.v7_scan import assemble_flow, enforce_severity, flatten_explanations, manuscript_score

PROSE = ("The researchers surveyed the students about how they write their research papers and what makes revising them difficult. "
         "Their answers show which parts of a manuscript most often disagree with one another. ")
KEYS = ("objectives_alignment", "methodology_fit", "numeric_consistency", "claim_support")
DIAGRAM = "Figure 12 presents the Network Design of the system used by the researchers."
REAL = "Resync is designed to benefit anyone involved in the academic research process."


def flow_of(sections):
    raw = [{"index_a": a, "index_b": a + 1, "scores": {"pair_weight": 1, "overall_coherence": 0.8, **{k: 0.8 for k in KEYS}}}
           for a in range(len(sections) - 1)]
    return assemble_flow(sections, raw)


def minor(pair, quote_b, quote_a=None):
    quote_a = quote_a or PROSE.split(". ")[0] + "."
    explanation = {"severity": "Minor", "failed_dimension": "claim_support", "also_failed": {}, "coherence_scores": {},
                   "highlighted_inconsistencies": [{"section": pair["section_a"], "quote": quote_a, "what": "Broad claim", "why": "w"},
                                                   {"section": pair["section_b"], "quote": quote_b, "what": "Broad claim", "why": "w"}],
                   "recommendations": [{"section": pair["section_b"], "original_sentence": quote_b, "recommended_revision": "Fix it.",
                                        "issue": "The claim is broader than the study."}],
                   "reference_list": [], "bridges": []}
    enforce_severity(explanation, (pair["section_a"], pair["section_b"]))
    pair.update(explanation=explanation, severity=explanation["severity"], failed_dimension=explanation["failed_dimension"])


def test_every_point_lost_has_a_recommendation():
    sections = [{"name": "Related Studies", "text": PROSE},
                {"name": "Research Methodology", "text": REAL + " " + PROSE},
                {"name": "Network Design", "text": DIAGRAM + " " + PROSE}]
    flow = flow_of(sections)
    minor(flow[0], REAL)        # a real broad claim: shown and charged
    minor(flow[1], DIAGRAM)     # the AI quoted a diagram description: filtered, so not charged
    findings, recommendations = flatten_explanations(flow, sections)
    _, breakdown = manuscript_score(flow)
    deductions = [d for entry in breakdown.values() for d in entry["deductions"]]
    assert len(recommendations) == 1 and len(deductions) == 1
    assert (deductions[0]["section_a"], deductions[0]["section_b"]) == (recommendations[0]["section_a"], recommendations[0]["section_b"])
    assert breakdown["logical_support"]["score"] == 75.0   # (0.5 + 1) / 2 checks
    assert flow[1]["severity"] == "None" and flow[1]["advice_filtered"] == "Minor"
    assert flow[1]["score_trace"]["checks"]["logical_support"]["rule"] == "advice_filtered"
    assert all(f["pair_order"] == flow[0]["order"] for f in findings)   # the filtered problem is not listed as a finding either


def test_a_sentence_already_shown_for_another_pair_is_charged_once():
    sections = [{"name": "Related Literature", "text": PROSE}, {"name": "Related Studies", "text": REAL + " " + PROSE},
                {"name": "Research Methodology", "text": PROSE}]
    flow = flow_of(sections)
    minor(flow[0], REAL)
    minor(flow[1], PROSE.split(". ")[1].strip(), quote_a=REAL)   # the next pair quotes another sentence, but its advice repeats REAL
    flow[1]["explanation"]["recommendations"] = [dict(flow[0]["explanation"]["recommendations"][0])]
    _, recommendations = flatten_explanations(flow, sections)
    _, breakdown = manuscript_score(flow)
    assert len(recommendations) == 1
    assert sum(len(entry["deductions"]) for entry in breakdown.values()) == 1
    assert flow[1]["score_trace"]["checks"]["logical_support"]["status"] == "same_issue"


def test_a_shown_problem_still_costs_its_points():
    sections = [{"name": "Objectives", "text": PROSE}, {"name": "Results", "text": REAL + " " + PROSE}]
    flow = flow_of(sections)
    minor(flow[0], REAL)
    _, recommendations = flatten_explanations(flow, sections)
    _, breakdown = manuscript_score(flow)
    assert len(recommendations) == 1 and breakdown["logical_support"]["score"] == 50.0   # one check at 0.5


def test_advice_that_quotes_only_a_table_row_is_dropped_and_costs_nothing():
    """Audit 2026-12-02: the report hides advice on a sentence that exists only inside a table, so the backend drops it too and
    the problem is withdrawn instead of costing points with no card. A prose sentence that merely uses a word that is also a
    table cell ("manuscript") is kept and charged."""
    from services.v7_scan import quoted_only_in_table
    table = "Field | Type | Description\nmanuscript | VARCHAR(100) | The manuscript title entered by the researcher"
    assert quoted_only_in_table("The manuscript title entered by the researcher", table)
    assert not quoted_only_in_table("The manuscript title entered by the researcher", table + "\nThe manuscript title entered by the researcher.")
    cell = "The manuscript title entered by the researcher"
    sections = [{"name": "Related Studies", "text": PROSE + "\n" + table},
                {"name": "Research Methodology", "text": REAL + " " + PROSE}]
    flow = flow_of(sections)
    minor(flow[0], cell, quote_a=PROSE.split(". ")[0] + ".")
    flow[0]["explanation"]["recommendations"][0]["section"] = "Related Studies"
    _, recommendations = flatten_explanations(flow, sections)
    _, breakdown = manuscript_score(flow)
    assert recommendations == [] and flow[0]["advice_filtered"] == "Minor"
    assert all(entry["score"] in (100.0, "N/A") for entry in breakdown.values())


def test_a_google_docs_link_is_read_from_its_word_export(monkeypatch):
    """Audit 2026-12-02: a link sent by the mobile app used Google's text, while the web app sent the Word export: the same
    document could be split into different sections. Both now read the Word export."""
    import asyncio
    import main

    async def word_export(doc_id):
        return bytearray(b"PK-docx-bytes"), "Thesis.docx"

    monkeypatch.setenv("GDOC_AS_DOCX", "on")   # the test settings switch the Word route off
    monkeypatch.setattr(main, "download_google_docx", word_export)
    data, name = asyncio.run(main.google_doc_payload("https://docs.google.com/document/d/abcdefghijklmnop/edit", None))
    assert (data, name) == (b"PK-docx-bytes", "Thesis.docx")

    async def unavailable(doc_id):
        raise RuntimeError("export blocked")

    monkeypatch.setattr(main, "download_google_docx", unavailable)
    assert asyncio.run(main.google_doc_payload("https://docs.google.com/document/d/abcdefghijklmnop/edit", "x")) == (None, "x")


def test_a_whole_paper_conflict_with_no_rewrite_still_gets_a_card_and_costs_points():
    """Audit 2026-12-02: a confirmed whole-paper conflict with no suggested rewrite had no recommendation, so section 31 withdrew
    it. It now gets a note card and is counted."""
    from services import full_check
    sections = [{"name": "Methodology", "text": "We surveyed 120 nurses in two hospitals. " + PROSE},
                {"name": "Results", "text": REAL + " Data from 96 nurses in one hospital were analysed. " + PROSE}]
    pair = flow_of(sections)[0]
    a = {"section": "Methodology", "quote": "We surveyed 120 nurses in two hospitals.", "statement": "120 nurses, two hospitals"}
    b = {"section": "Results", "quote": "Data from 96 nurses in one hospital were analysed.", "statement": "96 nurses, one hospital"}
    conflict = {"a": a, "b": b, "fix": b, "what": "Different sample", "why": "120 nurses in two hospitals against 96 in one.",
                "category": "methodology"}
    full_check._add_finding(pair, sections, conflict, "Moderate", None)
    pair["severity"], pair["failed_dimension"] = pair["explanation"]["severity"], pair["explanation"]["failed_dimension"]
    _, recommendations = flatten_explanations([pair], sections)
    _, breakdown = manuscript_score([pair])
    assert len(recommendations) == 1 and recommendations[0]["kind"] == "note"
    assert pair["severity"] == "Moderate" and breakdown["operational_alignment"]["score"] == 25.0


def test_a_scan_reads_the_google_doc_as_it_is_now_not_the_preview_copy(monkeypatch):
    """A paper corrected after its preview was opened must be scanned as corrected (found 2026-12-18: the score did not change)."""
    import asyncio
    import main
    versions = iter([b"PK-before", b"PK-after"])

    async def fresh_download(doc_id):
        cached = main._gdoc_docx_cache.get(doc_id)
        return (cached[1], "x.docx") if cached else (next(versions), "x.docx")

    monkeypatch.setenv("GDOC_AS_DOCX", "on")
    monkeypatch.setattr(main, "download_google_docx", fresh_download)
    url = "https://docs.google.com/document/d/abcdefghijklmnop/edit"
    main._gdoc_docx_cache["abcdefghijklmnop"] = (__import__("time").time(), b"PK-preview", "x.docx")
    data, _ = asyncio.run(main.google_doc_payload(url, None))
    assert data == b"PK-before"   # the saved preview copy was not used
    main._gdoc_docx_cache.pop("abcdefghijklmnop", None)
