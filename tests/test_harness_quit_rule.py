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
