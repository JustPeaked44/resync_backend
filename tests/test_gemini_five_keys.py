from services import gemini


def test_the_fourth_and_fifth_keys_are_read_in_order(monkeypatch):
    names = ("GEMINI_API_KEY",) + gemini.FALLBACK_KEY_NAMES
    for number, name in enumerate(names):
        monkeypatch.setenv(name, f"test-key-{number}")

    assert gemini._configured_keys() == [f"test-key-{number}" for number in range(5)]
    assert len(gemini.KEY_ORDINALS) == len(names)
