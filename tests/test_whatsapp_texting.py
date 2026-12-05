"""3 Dec, on WhatsApp: "What u can do for me" got made-up features from the chat model instead of the real list,
and "How are u" / "Whats ur name" got a different answer every time."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from jarvis import app as app_mod  # noqa: E402
from jarvis.brain.intents import normalize, parse  # noqa: E402


@pytest.mark.parametrize("typed, read", [
    ("What u can do for me", "what you can do"),
    ("How are u", "how are you"),
    ("Whats ur name", "whats your name"),
    ("r u there", "are you there"),
    ("can u send an email", "send an email"),
    ("open youtube plz", "open youtube"),
])
def test_texting_shorthand_is_read_as_words(typed, read):
    assert normalize(typed) == read


@pytest.mark.parametrize("typed", ["open u.s. news", "play u2 on spotify", "open vs code"])
def test_shorthand_leaves_names_alone(typed):
    t = normalize(typed)
    assert "you" not in t


def test_what_u_can_do_is_the_real_list():
    assert parse("What u can do for me").tool == "help"


@pytest.mark.parametrize("typed, kind", [
    ("How are u", "how"), ("How are you?", "how"), ("how are you doing today", "how"), ("Hey, how's it going?", "how"),
    ("Whats ur name", "name"), ("What's your name?", "name"), ("Who are you?", "name"),
])
def test_small_talk_has_one_answer(typed, kind):
    i = parse(typed)
    assert i.tool == "smalltalk" and i.args["kind"] == kind


@pytest.mark.parametrize("typed", ["how are you able to open apps", "who are you sending it to",
                                   "how are the markets today"])
def test_real_questions_still_reach_the_model(typed):
    i = parse(typed)
    assert i is None or i.tool != "smalltalk"


class _UI:
    def send(self, m):
        pass


def test_small_talk_reply_is_the_same_every_time():
    j = app_mod.Jarvis({"address_as": "sir", "music": {"default_service": "youtube"}, "apps": {"aliases": {}},
                        "websites": {}, "llm": {"use_tools": False}, "listening": {}}, _UI())
    j.state, j._speech_q = "idle", asyncio.Queue()

    class NoModel:
        async def chat(self, *a, **k):
            raise AssertionError("small talk must not go to the chat model")
            yield
    said = []

    async def say(text, then_idle=True, follow=False):
        said.append(text)

    async def nothing():
        pass

    class Player:
        busy = False

        def play(self, *a):
            pass

        def stop(self):
            pass
    j.llm, j.say, j._wait_speech, j._go_idle, j.player = NoModel(), say, nothing, lambda: None, Player()
    asyncio.run(j.handle_text("How are u", typed=True))
    asyncio.run(j.handle_text("Whats ur name", typed=True))
    asyncio.run(j.handle_text("How are you?", typed=True))
    assert said[0] == said[2] == "All systems running smoothly, sir, thank you. How can I help?"
    assert said[1].startswith("I'm Jarvis, sir")
