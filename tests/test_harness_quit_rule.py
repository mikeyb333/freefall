"""Harness fork: quitting does not ask when ask_before_quit is off, and a button that throws away unsaved work always asks."""

from freefall.safety.gate import DATA_LOSS, SafetyGate


def test_dont_save_discard_and_revert_count_as_losing_work():
    for name in ["Don't Save", "Don’t Save", "Discard Changes", "Discard", "Revert", "Delete Draft"]:
        assert DATA_LOSS.search(name), name


def test_ordinary_save_dialog_buttons_do_not():
    for name in ["Save", "Cancel", "Don't Allow", "Keep Editing", "Quit"]:
        assert not DATA_LOSS.search(name), name


def test_a_pixel_target_named_dont_save_asks():
    from freefall.commands import parse_line

    cmd = parse_line("click 10 10")
    assert SafetyGate.floor(cmd, under="button \"Don't Save\"") or SafetyGate.floor(cmd, under="Don't Save")


def test_return_runs_in_a_browser_calculator_or_finder():
    from freefall.harness_approvals import return_free_in, return_reason

    assert return_reason("the focused element is unknown")
    assert return_reason("multiline text presses Return")
    for app in ["com.apple.Safari", "com.apple.calculator", "com.apple.finder", "com.google.Chrome"]:
        assert return_free_in(app), app


def test_return_still_asks_in_messages_mail_and_terminals_or_an_unknown_app():
    from freefall.harness_approvals import return_free_in

    for app in ["com.apple.MobileSMS", "com.apple.mail", "com.apple.Terminal", "com.googlecode.iterm2",
                "com.tinyspeck.slackmacgap", None, ""]:
        assert not return_free_in(app), app


def test_a_risk_score_or_a_risky_word_is_not_a_return_reason():
    from freefall.harness_approvals import return_reason

    assert not return_reason("risk 0.80 >= 0.5")
    assert not return_reason('target is button "Send"')
    assert not return_reason("quits or closes: cmd+q")
