"""The AI cards (src/ai/agent.py, src/ai/transcript.py): an answer with no
text, or a refusal, is an error and is not kept; the model call has a bounded
wait. No network: the Anthropic SDK is replaced by a fake module.

* A response whose content holds no text block (the tokens went on thinking),
  or whose stop_reason is "refusal", came back as {"markdown": ""} with no
  "error", so the route kept the empty card for 24 hours (a week for a
  transcript).
* The client used the SDK's defaults, a 10-minute timeout tried three times:
  one stalled call could hold the app's one request thread for half an hour.
"""

import sys
import types

import pytest

from src.ai import agent, transcript
from src.api import routes


class Block:
    def __init__(self, type_, text=None):
        self.type = type_
        if text is not None:
            self.text = text


class Usage:
    input_tokens = 300
    output_tokens = 900
    cache_read_input_tokens = 0
    cache_creation_input_tokens = 0


class Response:
    model = "claude-opus-4-7"
    usage = Usage()

    def __init__(self, blocks, stop_reason="end_turn"):
        self.content = blocks
        self.stop_reason = stop_reason


@pytest.fixture
def model(monkeypatch):
    """A fake `anthropic` module that records how the client was built and
    what was sent, and answers with world['response'] (or raises it)."""
    world = {"clients": [], "requests": [], "response": Response([Block("text", "A fine answer.")])}

    class Messages:
        def create(self, **kwargs):
            world["requests"].append(kwargs)
            if isinstance(world["response"], Exception):
                raise world["response"]
            return world["response"]

    class Anthropic:
        def __init__(self, **kwargs):
            world["clients"].append(kwargs)
            self.messages = Messages()

    fake = types.ModuleType("anthropic")
    fake.Anthropic = Anthropic
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    return world


TOPIC = next(iter(agent.AGENT_TOPICS))


class TestAnswerText:
    def test_the_text_blocks_are_joined(self):
        r = Response([Block("thinking"), Block("text", "One."), Block("text", "Two.")])
        assert agent.answer_text(r) == ("One.\n\nTwo.", None)

    def test_only_text_blocks_count(self):
        """A block of another kind that happens to carry text is not the answer."""
        r = Response([Block("server_note", "not for the reader"), Block("text", "The answer.")])
        assert agent.answer_text(r) == ("The answer.", None)
        assert agent.answer_text(Response([Block("server_note", "not for the reader")]))[1] is not None

    @pytest.mark.parametrize("blocks", [[], [Block("thinking")], [Block("text", "")], [Block("text", "   \n ")]])
    def test_no_text_is_a_problem_not_an_empty_answer(self, blocks):
        text, problem = agent.answer_text(Response(blocks))
        assert text == "" and "no text" in problem

    def test_a_refusal_is_a_problem_even_with_some_text(self):
        text, problem = agent.answer_text(Response([Block("text", "I can")], stop_reason="refusal"))
        assert text == "" and "declined" in problem

    def test_running_out_of_room_before_any_text_says_so(self):
        text, problem = agent.answer_text(Response([Block("thinking")], stop_reason="max_tokens"))
        assert text == "" and "ran out of room" in problem

    def test_an_answer_cut_off_at_the_limit_is_kept_and_marked(self):
        text, problem = agent.answer_text(Response([Block("text", "Most of an answer")], stop_reason="max_tokens"))
        assert problem is None and text == f"Most of an answer\n\n{agent.CUT_OFF_NOTE}"

    def test_a_response_with_no_content_at_all(self):
        r = Response(None)
        assert agent.answer_text(r)[1] is not None


class TestAgent:
    def test_a_good_answer(self, model):
        got = agent.run_agent("AAPL", TOPIC, company_name="Apple")
        assert got["markdown"] == "A fine answer." and "error" not in got
        assert got["usage"]["output_tokens"] == 900

    @pytest.mark.parametrize("response", [
        Response([Block("thinking")]),
        Response([], stop_reason="refusal"),
        Response([Block("thinking")], stop_reason="max_tokens"),
    ])
    def test_no_answer_is_an_error(self, model, response):
        model["response"] = response
        got = agent.run_agent("AAPL", TOPIC)
        assert "error" in got and "markdown" not in got

    def test_the_wait_is_bounded(self, model):
        agent.run_agent("AAPL", TOPIC)
        assert model["clients"] == [{"api_key": "test-key", "timeout": 60.0, "max_retries": 1}]

    def test_nothing_is_written_to_the_models_prompt_cache(self, model):
        agent.run_agent("AAPL", TOPIC)
        assert "cache_control" not in model["requests"][0]

    def test_a_failed_call_is_an_error(self, model):
        model["response"] = TimeoutError("timed out")
        got = agent.run_agent("AAPL", TOPIC)
        assert got["error"].startswith("API call failed")


class TestTranscript:
    @pytest.fixture
    def with_transcript(self, model, monkeypatch):
        monkeypatch.setattr(transcript.fmp_client, "get_earnings_transcript",
                            lambda s, q, y: {"content": "Good afternoon. " * 50, "date": "2026-10-29 17:00:00"})
        return model

    def test_a_good_summary(self, with_transcript):
        got = transcript.summarize_transcript("aapl", 4, 2026)
        assert got["markdown"] == "A fine answer." and got["call_date"] == "2026-10-29" and "error" not in got

    @pytest.mark.parametrize("response", [Response([Block("thinking")]), Response([], stop_reason="refusal")])
    def test_no_summary_is_an_error(self, with_transcript, response):
        with_transcript["response"] = response
        got = transcript.summarize_transcript("AAPL", 4, 2026)
        assert "error" in got and "markdown" not in got

    def test_the_wait_is_bounded_and_the_transcript_is_not_cached_on_the_models_side(self, with_transcript):
        transcript.summarize_transcript("AAPL", 4, 2026)
        assert with_transcript["clients"][0]["timeout"] == 60.0 and with_transcript["clients"][0]["max_retries"] == 1
        assert "cache_control" not in with_transcript["requests"][0]


class TestTheRouteKeepsOnlyRealAnswers:
    @pytest.fixture
    def api(self, model, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        monkeypatch.setattr(routes, "_scan_cache", {})
        from src.scanner import instrument_fundamentals
        monkeypatch.setattr(instrument_fundamentals, "get_fundamentals", lambda s: {"header": {"name": "Apple"}})
        app = FastAPI()
        app.include_router(routes.router)
        return TestClient(app), model

    def test_an_empty_answer_is_asked_again_and_a_real_one_is_kept(self, api):
        client, model = api
        model["response"] = Response([Block("thinking")])
        first = client.get(f"/instrument/AAPL/agent/{TOPIC}").json()
        assert "error" in first and len(model["requests"]) == 1
        model["response"] = Response([Block("text", "A fine answer.")])
        second = client.get(f"/instrument/AAPL/agent/{TOPIC}").json()
        assert second["markdown"] == "A fine answer." and len(model["requests"]) == 2      # the empty one was not kept
        third = client.get(f"/instrument/AAPL/agent/{TOPIC}").json()
        assert third == second and len(model["requests"]) == 2                              # the real one is
