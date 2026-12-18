"""The Harness approval mirror: a question appears as a file, the answer file resolves it, both go."""

import asyncio
import json

from freefall import harness_approvals


class FakeSession:
    def __init__(self):
        self.got = None
        self.future = None

    def resolve(self, key, value):
        self.got = (key, value)
        if self.future and not self.future.done():
            self.future.set_result(value)


def test_an_answer_file_resolves_the_question_and_both_files_go(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_approvals.Path, "home", lambda: tmp_path)

    async def run():
        s = FakeSession()
        s.future = asyncio.get_running_loop().create_future()
        d = harness_approvals.approvals_dir()
        async with harness_approvals.mirror(s, "abc", "send message to Ant", 60):
            ask = json.loads((d / "abc.json").read_text())
            assert ask["summary"] == "send message to Ant"
            (d / "abc.answer.json").write_text(json.dumps({"approved": True}))
            assert await asyncio.wait_for(s.future, 2) is True
        assert not list(d.iterdir())
        return s.got

    assert asyncio.run(run()) == ("abc", True)


def test_a_question_nobody_answers_leaves_nothing_behind(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_approvals.Path, "home", lambda: tmp_path)

    async def run():
        s = FakeSession()
        d = harness_approvals.approvals_dir()
        async with harness_approvals.mirror(s, "q", "delete file", 1):
            await asyncio.sleep(0.6)
        assert s.got is None
        assert not list(d.iterdir())

    asyncio.run(run())


def test_a_malformed_answer_is_not_an_approval(tmp_path):
    p = tmp_path / "x.answer.json"
    p.write_text('{"approved": "yes"}')
    assert harness_approvals.read_answer(p) is None
