"""AI Agent — 8 topic cards for the instrument page.

Each topic has its own prompt and the system prompt is shared. (It is far
shorter than the smallest prompt the API will cache, so nothing here is
cached on the model's side: every card is a full-price call. The route keeps
a finished answer for a day.)

Requires ANTHROPIC_API_KEY. Returns a structured response with markdown
body + token usage so the UI can render the message and the caller can
audit cost.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("mse.ai_agent")

# The SDK's own defaults are a 10-minute timeout tried three times: one
# stalled call could hold one of the server's request threads for half an
# hour. A plain shorter timeout would not do either: a request that is not
# streamed sends nothing until the whole answer is written, and a long card
# takes minutes, so it would cut healthy answers. The answer is streamed
# instead (ask), and what is bounded is silence: this long with no byte from
# the API is a stall.
MODEL_SILENCE_SECONDS = 120.0
MODEL_CONNECT_SECONDS = 10.0
MODEL_RETRIES = 1
CUT_OFF_NOTE = "[The answer was cut off at the length limit.]"


def model_client(api_key: str):
    """The Anthropic client every model call here uses."""
    import anthropic
    return anthropic.Anthropic(
        api_key=api_key,
        timeout=anthropic.Timeout(600.0, read=MODEL_SILENCE_SECONDS, connect=MODEL_CONNECT_SECONDS),
        max_retries=MODEL_RETRIES,
    )


def ask(client, **request):
    """Send one request and return the finished message. Streamed, so a long
    answer keeps the connection alive while it is written and only silence
    times out."""
    with client.messages.stream(**request) as stream:
        return stream.get_final_message()


def answer_text(response) -> tuple[str, str | None]:
    """(the answer's text, None), or ("", why there is no answer).

    A response can end with no text at all (the tokens went on thinking), or
    as a refusal. Either used to come back as an empty card with no "error",
    which the routes then kept for a day (a week for a transcript)."""
    reason = getattr(response, "stop_reason", None)
    if reason == "refusal":
        return "", "The model declined to answer this."
    # No stop reason at all: the stream ended before the message did (a proxy
    # or anything else closing the body early), and what arrived is a part.
    # pause_turn and tool_use cannot happen with these requests; neither is
    # ever a finished answer.
    if reason in (None, "pause_turn", "tool_use"):
        return "", "The model did not finish its answer. Try again."
    parts = [block.text for block in (response.content or [])
             if getattr(block, "type", None) == "text" and isinstance(getattr(block, "text", None), str)]
    text = "\n\n".join(parts).strip()
    if not text:
        if reason == "max_tokens":
            return "", "The model ran out of room before it wrote an answer. Try again."
        return "", "The model returned no text. Try again."
    if reason == "max_tokens":
        text = f"{text}\n\n{CUT_OFF_NOTE}"
    return text, None

_SYSTEM_PROMPT = """You are an experienced equity research analyst helping
a retail trader understand a specific US public company. You will answer
focused questions about a single stock. Follow these rules:

1. Be concise. Use short bullet lists or numbered lists wherever possible.
   The reader is glancing at a dashboard card, not reading a long memo.
2. Stick to facts that were true as of your training cutoff, and clearly
   flag anything that may be stale ("as of early 2025").
3. Use plain English. No dense finance jargon without a one-line definition.
4. If a question is unanswerable (e.g. the company is too new or private
   subsidiary details are not public), say so in one sentence and stop.
5. Do NOT give buy / sell recommendations. Describe the business; let the
   reader decide.
6. Output must be Markdown. Use bold for key numbers and bullet lists for
   anything enumerated. No headings above level 3.
7. Keep responses under 250 words unless the topic is "Full Analysis",
   which may go up to 500 words."""

AGENT_TOPICS: dict[str, dict] = {
    "whats_happening": {
        "label": "What's happening?",
        "prompt_template": (
            "Summarize what is driving {symbol} ({name}) right now in 3-5 bullets."
            " Focus on the most recent quarter's earnings, any announcements,"
            " and recent price action context. Be specific with numbers where"
            " relevant."
        ),
    },
    "business_simple": {
        "label": "Business explained simple",
        "prompt_template": (
            "Explain what {symbol} ({name}) does in language a high school"
            " student would understand. Cover: (1) what they sell, (2) who"
            " pays for it, (3) how they make money, (4) what makes them"
            " different from competitors. Keep it to 4 short paragraphs"
            " or an easy bullet list."
        ),
    },
    "competitors": {
        "label": "Competitors",
        "prompt_template": (
            "List the 5-7 most important direct competitors to {symbol} ({name})."
            " For each, one line on how they compete. End with a one-sentence"
            " note on whether {symbol} is gaining or losing share in its main"
            " market."
        ),
    },
    "suppliers_clients": {
        "label": "Suppliers / Clients",
        "prompt_template": (
            "Describe the key supplier and customer relationships for"
            " {symbol} ({name}). Cover: (1) top 3 input / upstream dependencies,"
            " (2) top 3 customer segments or named large customers, (3) any"
            " known concentration risk (e.g., one customer over 20% of revenue)."
        ),
    },
    "future_expectations": {
        "label": "Future Expectations",
        "prompt_template": (
            "What are the forward-looking themes for {symbol} ({name})? Cover:"
            " (1) consensus revenue and EPS growth trajectory over the next"
            " 2 years, (2) 2-3 key catalysts (product launches, contracts,"
            " regulatory), (3) 2 risks the bull case depends on not happening."
            " Flag any of this that is uncertain."
        ),
    },
    "full_analysis": {
        "label": "Full Analysis",
        "prompt_template": (
            "Provide a structured one-page investment brief on {symbol} ({name})."
            " Include these short sections (use level 3 headings):"
            " Business, Moat, Financial Health, Valuation Context, Key Risks,"
            " Bull Case, Bear Case. Keep each section to 2-4 bullets."
        ),
    },
    "qualitative_scorecard": {
        "label": "Qualitative Scorecard",
        "prompt_template": (
            "Score {symbol} ({name}) from 1 (poor) to 5 (excellent) on each"
            " of these qualitative dimensions and give a one-sentence reason"
            " for each: Management, Moat, Growth Runway, Capital Allocation,"
            " Culture, Competitive Position. End with a single composite"
            " rating out of 5."
        ),
    },
    "investor_sentiment": {
        "label": "Investor Sentiment",
        "prompt_template": (
            "Describe current investor sentiment around {symbol} ({name})."
            " Cover: (1) how the stock is broadly perceived (darling / falling"
            " knife / show-me), (2) typical bull and bear narratives, (3)"
            " any notable institutional positioning or famous investor theses."
            " Note if sentiment diverges from fundamentals."
        ),
    },
}


def list_topics() -> list[dict]:
    return [{"key": k, "label": v["label"]} for k, v in AGENT_TOPICS.items()]


def run_agent(symbol: str, topic: str, company_name: str | None = None) -> dict:
    """Run one AI agent topic for a symbol.

    Returns {"markdown", "usage", "model"} on success, or {"error"} when
    the API key is missing or the call fails.
    """
    if topic not in AGENT_TOPICS:
        return {"error": f"unknown topic '{topic}'", "available": list(AGENT_TOPICS.keys())}

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return {
            "error": "ANTHROPIC_API_KEY is not configured on the server.",
            "configure_hint": "Add ANTHROPIC_API_KEY to Render environment to enable AI analysis.",
        }

    try:
        import anthropic
    except ImportError:
        return {"error": "anthropic SDK not installed"}

    prompt = AGENT_TOPICS[topic]["prompt_template"].format(
        symbol=symbol.upper(),
        name=(company_name or symbol.upper()),
    )

    try:
        response = ask(
            model_client(api_key),
            model="claude-opus-4-7",
            max_tokens=16000,
            thinking={"type": "adaptive"},
            output_config={"effort": "medium"},
            system=_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as e:
        logger.warning("AI agent call failed for %s/%s: %s", symbol, topic, e)
        return {"error": f"API call failed: {e}"}

    markdown, problem = answer_text(response)
    if problem:
        logger.warning("AI agent gave no answer for %s/%s: stop_reason=%s", symbol, topic,
                       getattr(response, "stop_reason", None))
        return {"error": problem}

    usage = response.usage
    return {
        "markdown": markdown,
        "model": response.model,
        "usage": {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read": getattr(usage, "cache_read_input_tokens", 0),
            "cache_creation": getattr(usage, "cache_creation_input_tokens", 0),
        },
    }
