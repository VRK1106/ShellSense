from shellsense.services.did_you_mean import suggest_command


def test_corrects_first_word_and_keeps_rest():
    assert suggest_command("timr 5 min tea") == "timer 5 min tea"
    assert suggest_command("opn notepad") == "open notepad"


def test_known_or_unrelated_words_give_none():
    assert suggest_command("timer 5 min") is None
    assert suggest_command("xyzzy foo") is None
    assert suggest_command("   ") is None
