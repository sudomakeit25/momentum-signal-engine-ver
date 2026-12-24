"""The AI cards (src/ai/agent.py, src/ai/transcript.py): an answer with no
text, or a refusal, is an error and is not kept; the model call has a bounded
wait. No network: the Anthropic SDK is replaced by a fake module.

* A response whose content holds no text block (the tokens went on thinking),
  or whose stop_reason is "refusal", came back as {"markdown": ""} with no
  "error", so the route kept the empty card for 24 hours (a week for a
  transcript).
* The client used the SDK's defaults, a 10-minute timeout tried three times:
  one stalled call could hold a request thread for half an hour. The call is
  now streamed and silence is what times out (a plain short timeout would cut
  long healthy answers: nothing arrives until a non-streamed answer is done).

The last class runs the real installed SDK against a local stand-in for the
API on 127.0.0.1: the request it really sends, a streamed answer, a stall.
"""

import json
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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

    class Stream:
        def __init__(self, kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            world["requests"].append(self.kwargs)
            if isinstance(world["response"], Exception):
                raise world["response"]
            return self

        def __exit__(self, *exc):
            world["closed"] = world.get("closed", 0) + 1
            return False

        def get_final_message(self):
            return world["response"]

    class Messages:                     # no create(): a call that is not streamed fails these tests
        def stream(self, **kwargs):
            return Stream(kwargs)

    class Anthropic:
        def __init__(self, **kwargs):
            world["clients"].append(kwargs)
            self.messages = Messages()

    fake = types.ModuleType("anthropic")
    fake.Anthropic = Anthropic
    fake.Timeout = lambda total, read=None, connect=None: {"total": total, "read": read, "connect": connect}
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

    @pytest.mark.parametrize("reason", [None, "pause_turn", "tool_use"])
    def test_a_turn_that_did_not_finish_is_not_an_answer(self, reason):
        """None is a stream that ended before the message did: a part, not an answer."""
        text, problem = agent.answer_text(Response([Block("text", "half")], stop_reason=reason))
        assert text == "" and "did not finish" in problem

    def test_a_text_block_whose_text_is_not_text_is_skipped(self):
        r = Response([Block("text", 12345), Block("text", "The answer.")])
        assert agent.answer_text(r) == ("The answer.", None)

    @pytest.mark.parametrize("reason", ["end_turn", "stop_sequence"])
    def test_a_finished_answer_is_returned_as_it_is(self, reason):
        assert agent.answer_text(Response([Block("text", "Done.")], stop_reason=reason)) == ("Done.", None)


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

    def test_silence_is_what_times_out(self, model):
        """Two minutes with no byte is a stall; the answer itself may take longer."""
        agent.run_agent("AAPL", TOPIC)
        assert model["clients"] == [{"api_key": "test-key", "max_retries": 1,
                                     "timeout": {"total": 600.0, "read": 120.0, "connect": 10.0}}]

    def test_the_answer_is_streamed_and_the_stream_is_closed(self, model):
        agent.run_agent("AAPL", TOPIC)
        assert len(model["requests"]) == 1 and model["closed"] == 1
        sent = model["requests"][0]
        assert sent["max_tokens"] == 16000 and sent["thinking"] == {"type": "adaptive"}
        assert sent["output_config"] == {"effort": "medium"} and sent["messages"][0]["role"] == "user"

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
        client = with_transcript["clients"][0]
        assert client["timeout"]["read"] == 120.0 and client["max_retries"] == 1
        assert "cache_control" not in with_transcript["requests"][0] and with_transcript["closed"] == 1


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


# ---------------------------------------------------------------- the real SDK, a local stand-in for the API

def sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


def answer_events(text_parts, stop_reason="end_turn"):
    start = {"type": "message_start", "message": {
        "id": "msg_local", "type": "message", "role": "assistant", "model": "claude-opus-4-7", "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 12, "output_tokens": 1}}}
    out = [sse("message_start", start)]
    if text_parts:
        out.append(sse("content_block_start", {"type": "content_block_start", "index": 0,
                                               "content_block": {"type": "text", "text": ""}}))
        for part in text_parts:
            out.append(sse("content_block_delta", {"type": "content_block_delta", "index": 0,
                                                   "delta": {"type": "text_delta", "text": part}}))
        out.append(sse("content_block_stop", {"type": "content_block_stop", "index": 0}))
    out.append(sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                                     "usage": {"output_tokens": 7}}))
    out.append(sse("message_stop", {"type": "message_stop"}))
    return out


@pytest.fixture
def local_api(monkeypatch):
    """A stand-in for the Messages API on 127.0.0.1. world["events"] is what
    it streams back; world["stall"] makes it go silent after the first event."""
    world = {"events": answer_events(["Hello ", "world."]), "stall": False, "bodies": [], "headers": []}
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("content-length", 0)))
            world["bodies"].append(json.loads(body))
            world["headers"].append(dict(self.headers))
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            try:
                for i, event in enumerate(world["events"]):
                    self.wfile.write(event)
                    self.wfile.flush()
                    if world["stall"] and i == 0:
                        release.wait(20)            # silence, until the test is over
                        return
            except OSError:
                pass                                # the client hung up

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def server_bind(self):
            # http.server's own bind looks the host's name up, which can take half a minute
            import socketserver
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address[:2]

    server = Server(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    try:
        yield world
    finally:
        release.set()
        server.shutdown()
        server.server_close()


class TestTheRealSdkAgainstALocalServer:
    def test_a_streamed_answer_comes_back_whole(self, local_api):
        got = agent.run_agent("AAPL", TOPIC, company_name="Apple")
        assert got.get("markdown") == "Hello world.", got
        assert got["usage"]["input_tokens"] == 12 and got["usage"]["output_tokens"] == 7

    def test_the_request_the_sdk_really_sends(self, local_api):
        agent.run_agent("AAPL", TOPIC, company_name="Apple")
        (body,) = local_api["bodies"]
        assert body["stream"] is True and body["model"] == "claude-opus-4-7" and body["max_tokens"] == 16000
        assert body["thinking"] == {"type": "adaptive"} and body["output_config"] == {"effort": "medium"}
        assert "cache_control" not in body and isinstance(body["system"], str)
        assert "AAPL" in body["messages"][0]["content"]

    def test_a_streamed_answer_with_no_text_is_an_error(self, local_api):
        local_api["events"] = answer_events([])
        assert "no text" in agent.run_agent("AAPL", TOPIC)["error"]

    def test_a_streamed_refusal_is_an_error(self, local_api):
        local_api["events"] = answer_events(["I can"], stop_reason="refusal")
        assert "declined" in agent.run_agent("AAPL", TOPIC)["error"]

    def test_a_stream_that_ends_before_the_message_does_is_not_an_answer(self, local_api):
        """The body closes cleanly after half the text: the SDK hands back
        what arrived, with no stop reason. It was kept as the answer for a day."""
        whole = answer_events(["First half of the ans"])
        local_api["events"] = whole[:3]                    # message_start, block start, one delta; then the body ends
        got = agent.run_agent("AAPL", TOPIC)
        assert "did not finish" in got.get("error", ""), got
        assert len(local_api["bodies"]) == 1

    def test_an_api_that_goes_silent_is_given_up_on(self, local_api, monkeypatch):
        """With the SDK's defaults this waited ten minutes, three times."""
        monkeypatch.setattr(agent, "MODEL_SILENCE_SECONDS", 0.5)
        local_api["stall"] = True
        began = time.monotonic()
        got = agent.run_agent("AAPL", TOPIC)
        took = time.monotonic() - began
        assert got.get("error", "").startswith("API call failed"), got
        assert took < 10, took
        assert len(local_api["bodies"]) == 1                # a stream that began is not sent again

    def test_the_transcript_summary_goes_the_same_way(self, local_api, monkeypatch):
        monkeypatch.setattr(transcript.fmp_client, "get_earnings_transcript",
                            lambda s, q, y: {"content": "Good afternoon. " * 50, "date": "2026-10-29 17:00:00"})
        got = transcript.summarize_transcript("AAPL", 4, 2026)
        assert got.get("markdown") == "Hello world.", got
        assert local_api["bodies"][0]["stream"] is True and "cache_control" not in local_api["bodies"][0]
