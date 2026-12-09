from services import pairing


def test_every_pair_rule_has_a_basis():
    assert set(pairing.CROSS_BASIS) == set(pairing.CROSS_RELATIONSHIPS)          # none missing, none extra
    for entry in list(pairing.CROSS_BASIS.values()):
        assert entry["basis"] in ("literature", "design-decision") and entry["note"]
        if entry["basis"] == "literature":
            assert entry["sources"] and entry["strength"] in ("direct", "indirect")
        else:
            assert entry["sources"] == [] and entry["strength"] is None


def test_every_citation_key_names_a_listed_source_with_a_check_date():
    for entry in pairing.CROSS_BASIS.values():
        for key in entry["sources"]:
            assert key in pairing.SOURCES
    for source in pairing.SOURCES.values():
        assert source["citation"] and source["url"].startswith("http") and source["checked"].startswith("2026-")


def test_the_basis_is_in_the_pairing_object_and_changes_no_existing_field():
    summary = pairing.pairing_summary([], [], {}, [], {})
    rules = summary["cross_section_pairs"]
    assert len(rules) == 14 and all({"roles", "checks", "basis", "sources"} <= set(rule) for rule in rules)
    assert summary["rules_version"] == pairing.RULES_VERSION
    report = summary["provenance"]
    assert len(report["cross_section"]) == 14
    assert "validation" in report["validation_note"]


def test_basis_for_a_pair():
    assert pairing.basis_for("methodology", "objectives")["basis"] == "literature"
    assert pairing.basis_for("abstract", "results")["basis"] == "design-decision"
