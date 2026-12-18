"""Harness fork: the Return rule inside the real approval path (WireGate.ask)."""

import asyncio
from types import SimpleNamespace

from freefall.safety.gate import Verdict
from freefall.server.dispatch import WireGate


def gate(bundle, serial=6, after="c_000000000006"):
    import freefall.server.dispatch as d

    d._front_bundle_now = lambda: bundle
    g = WireGate.__new__(WireGate)
    asked = []

    async def label(_):
        pass

    async def request(*a, **k):
        asked.append(k.get("summary"))
        return False

    g.s = SimpleNamespace(
        cfg=SimpleNamespace(ask_on_return_everywhere=False),
        state={"frontmost_bundle": bundle, "ax_focus": {"after_cmd": after}},
        serial=serial,
        label=label,
        request=request,
        cmd_id="c_000000000006",
    )
    g.held = set()
    return g, asked


def test_return_in_safari_runs_without_asking():
    g, asked = gate("com.apple.Safari")
    assert asyncio.run(g._return_is_free(Verdict("confirm", "multiline text presses Return"))) is True


def test_return_in_messages_or_an_unknown_app_asks():
    g, _ = gate("com.apple.MobileSMS")
    assert asyncio.run(g._return_is_free(Verdict("confirm", "multiline text presses Return"))) is False
    g, _ = gate(None)
    assert asyncio.run(g._return_is_free(Verdict("confirm", "the focused element is unknown"))) is False


def test_a_send_button_is_never_freed_by_the_return_rule():
    g, _ = gate("com.apple.Safari")
    assert asyncio.run(g._return_is_free(Verdict("confirm", 'target is button "Send"'))) is False
