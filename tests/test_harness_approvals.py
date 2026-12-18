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
    monkeypatch.setenv("FREEFALL_HARNESS_FILES", "1")

    async def run():
        s = FakeSession()
        s.future = asyncio.get_running_loop().create_future()
        (tmp_path / ".freefall" / "approvals").mkdir(parents=True)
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
    monkeypatch.setenv("FREEFALL_HARNESS_FILES", "1")

    async def run():
        s = FakeSession()
        (tmp_path / ".freefall" / "approvals").mkdir(parents=True)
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


def test_nothing_is_written_when_the_harness_is_not_listening(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_approvals.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("FREEFALL_HARNESS_FILES", "1")

    async def run():
        async with harness_approvals.mirror(FakeSession(), "q", "delete file", 1):
            pass

    asyncio.run(run())
    assert harness_approvals.approvals_dir() is None
    assert not (tmp_path / ".freefall").exists()


def test_a_task_end_is_written_with_its_outcome(tmp_path, monkeypatch):
    monkeypatch.setattr(harness_approvals.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("FREEFALL_HARNESS_FILES", "1")
    (tmp_path / ".freefall" / "ended").mkdir(parents=True)

    class T:
        title = "open a new tab"

    class S:
        class tasks:
            @staticmethod
            def get(i):
                return T()

        @staticmethod
        def describe_mcp(t):
            return {"state": "done", "outcome": "completed", "notes": ["opened it"]}

    harness_approvals.task_ended(S, 7)
    got = json.loads((tmp_path / ".freefall" / "ended" / "7.json").read_text())
    assert got["outcome"] == "completed" and got["title"] == "open a new tab"
