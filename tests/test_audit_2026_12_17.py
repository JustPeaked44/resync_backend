"""Audit 2026-12-17: advice that deletes what both sections say is dropped, and an unverified source is never shown as a source."""
from services import applicability, pairing_framework
from services.v7_scan import comparable_sections_report, removes_shared_wording

INTRO = "The study aims to offer insights into the ESG priorities of Cebu-based corporate investors."


def advice(original, revision):
    return {"original_sentence": original, "recommended_revision": revision}


def test_deleting_wording_the_other_section_also_states_is_rejected():
    item = advice("The framework ranks the priorities of Cebu-based corporate investors.", "The framework ranks the priorities of investors.")
    assert removes_shared_wording(item, INTRO)


def test_deleting_a_claim_the_other_section_does_not_state_is_kept():
    item = advice("The results apply to investors in Metro-Manila.", "The results apply to investors.")
    assert not removes_shared_wording(item, INTRO)


def test_a_rewording_is_kept():
    item = advice("The results apply to all corporate investors in the Philippines.", "The results apply to Cebu-based corporate investors.")
    assert not removes_shared_wording(item, INTRO)


def test_deleting_ordinary_words_is_kept():
    item = advice("The study will definitely rank the priorities.", "The study will rank the priorities.")
    assert not removes_shared_wording(item, "The study will definitely rank them.")


def test_no_unverified_source_is_shown_for_any_listed_pairing():
    for part, entries in applicability.BACKING.items():
        for pair in entries:
            roles = sorted(pair) * (2 if len(pair) == 1 else 1)
            text = applicability.basis(part, *roles)
            assert not any(name in text for name in pairing_framework.UNVERIFIED), (part, roles, text)


def test_a_chapter_heading_is_listed_as_scanned_through_the_parts_under_it():
    body = "The study reviews earlier work on how manuscripts are checked and what students find difficult. " * 4
    parsed = {"review of related literature and studies": "", "related literature": body, "related studies": body, "research methodology": body}
    roles = {"review of related literature and studies": "literature", "related literature": "literature", "related studies": "literature",
             "research methodology": "methodology"}
    _, excluded = comparable_sections_report(parsed, list(parsed), roles)
    assert excluded == [{"name": "review of related literature and studies",
                         "reason": "Chapter heading: scanned through related literature, related studies."}]
