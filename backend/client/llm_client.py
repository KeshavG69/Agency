"""Unified LLM client with thread-safe caching.

Mirrors the PriceIQ llm_client: a single place that builds and caches LLM
instances so agents/tools reuse them instead of re-instantiating per call.
Defaults point at OpenRouter, but every text call resolves its endpoint through
`settings.llm_base_url` / `llm_api_key` / `llm_model`, so setting LLM_BASE_URL +
LLM_MODEL points the entire agent fleet at a self-hosted OpenAI-compatible server
(e.g. Gemma on the lab box) without touching any agent code. See app/settings.py.

- get_chat_llm      -> LangChain ChatOpenAI  (used by tools, e.g. the python REPL)
- get_chat_llm_agno -> Agno OpenAIChat        (used by the agents)
- get_embeddings    -> embeddings via OpenRouter (semantic search everywhere)
"""
import threading
from typing import Dict, Optional

from agno.models.openai import OpenAIChat
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from app.settings import settings

# Turn on LLM tracing as a side effect of importing the LLM client. Agno agents and LangChain
# both build their models through here and both call the openai SDK underneath, so this single
# import instruments that SDK once and every model call downstream lands in Langfuse. No-op
# when Langfuse keys aren't set. See client/langfuse_client.py.
from client.langfuse_client import init_langfuse  # noqa: E402

init_langfuse()

from app.settings import DEFAULT_TEXT_MODEL as _DEFAULT_MODEL  # noqa: E402

# Put this in a system prompt after the part every request of a job shares (for a bid's writers:
# the solicitation and the master plan). Claude then saves that part as its own cache entry, and
# the next writer reads it at a tenth of the price. Measured without it: a second writer with the
# same 25,000-token prompt and a different brief read 0 tokens from the cache; with it, 25,227.
# The end-of-request cache point alone never helps a second writer, since it is saved after the
# first writer's own brief. For every other model the marker is simply removed.
CACHE_BREAK = "\n[[shared-above]]\n"


# ---- what a piece of work cost ---------------------------------------------------------------
# OpenRouter returns the exact charge with every reply. A meter adds up the replies made on its
# thread while it is open, so one document's cost (the writer and anything it called) is known
# as dollars, not estimated from token counts. Work handed to another thread is not counted.

_meters = threading.local()


class cost_meter:
    """`with cost_meter() as m:` then m.usage = {"cost", "calls", "input", "cache_read", "output"}."""

    def __enter__(self) -> "cost_meter":
        self.usage = {"cost": 0.0, "calls": 0, "input": 0, "cache_read": 0, "output": 0}
        if not hasattr(_meters, "open"):
            _meters.open = []
        _meters.open.append(self.usage)
        return self

    def __exit__(self, *exc) -> None:
        _meters.open.remove(self.usage)
        self.usage["cost"] = round(self.usage["cost"], 4)


def _count(metrics, input_tokens: int | None = None, cache_read: int | None = None) -> None:
    for usage in getattr(_meters, "open", None) or []:
        usage["cost"] += float(getattr(metrics, "cost", None) or 0)
        usage["calls"] += 1
        usage["input"] += int(getattr(metrics, "input_tokens", 0) or 0) if input_tokens is None else input_tokens
        usage["cache_read"] += int(getattr(metrics, "cache_read_tokens", 0) or 0) if cache_read is None else cache_read
        usage["output"] += int(getattr(metrics, "output_tokens", 0) or 0)


# Claude Sonnet 5.6 on Anthropic's own API, dollars per million tokens. Anthropic's replies carry
# token counts but no charge, so a direct call's cost is worked out from these.
_CLAUDE_PRICES = {"claude-sonnet-5-6": (2.0, 10.0, 0.10), "claude-sonnet-5-5": (2.0, 10.0, 0.10),
                  "claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-opus-5-6": (4.0, 20.0, 0.20)}


def _claude(model: str, max_tokens: int, effort: Optional[str], timeout: Optional[float]):
    """A Claude model on Anthropic's own API (agno's client over the official SDK)."""
    from agno.models.anthropic import Claude

    class _Claude(Claude):
        def _build_system(self, system_message: str):
            # The part every request of a job shares becomes its own cache entry (see CACHE_BREAK).
            if system_message and CACHE_BREAK in system_message:
                shared, rest = system_message.split(CACHE_BREAK, 1)
                return [{"type": "text", "text": shared, "cache_control": {"type": "ephemeral"}},
                        {"type": "text", "text": rest.replace(CACHE_BREAK, "\n")}]
            return [{"type": "text", "text": system_message}] if system_message else []

        def get_client(self):
            """The SDK client, with every request sent as a STREAM and put back together.

            A whole proposal volume is one long answer. Asked for in one piece, the connection
            carries nothing for many minutes while the model writes, and a connection that idle
            gets dropped on the way (a home router, a proxy, a network change): the writer then
            sat out the 15-minute timeout and asked again, for ever. On 2027-01-01 four volumes
            of one bid never finished while its short forms all did. A stream keeps data moving
            the whole time, which is also what Anthropic asks for on long requests. The caller
            still gets one complete message, so nothing else changes."""
            client = super().get_client()
            if not getattr(client, "_streams_everything", False):
                for api in (client.messages, client.beta.messages):
                    def create(*, _stream=api.stream, **kwargs):
                        kwargs.pop("stream", None)
                        with _stream(**kwargs) as stream:
                            return stream.get_final_message()
                    api.create = create
                client._streams_everything = True
            return client

        def _get_metrics(self, response_usage, *args, **kwargs):
            metrics = super()._get_metrics(response_usage, *args, **kwargs)
            try:
                price_in, price_out, price_read = _CLAUDE_PRICES.get(self.id, (0, 0, 0))
                read = int(getattr(response_usage, "cache_read_input_tokens", 0) or 0)
                write = int(getattr(response_usage, "cache_creation_input_tokens", 0) or 0)
                fresh = int(getattr(response_usage, "input_tokens", 0) or 0)
                out = int(getattr(response_usage, "output_tokens", 0) or 0)
                metrics.cost = (fresh * price_in + write * price_in * 1.25 + read * price_read + out * price_out) / 1e6
                _count(metrics, input_tokens=fresh + write + read, cache_read=read)
            except Exception:  # noqa: BLE001 — counting must never break a model call
                pass
            return metrics

    name = model.split("/", 1)[1].replace(".", "-")  # "anthropic/claude-sonnet-5.6" -> "claude-sonnet-5-6"
    return _Claude(
        id=name, api_key=settings.ANTHROPIC_API_KEY, max_tokens=max_tokens, timeout=timeout or 900,
        # Claude ties each thinking block to the exact conversation before it and refuses a request
        # where one has gone missing. The agent library keeps only one thinking block per reply, so
        # a reply that held two made the next request fail ("the thinking block that preceded this
        # one ... is missing": 2 of 28 documents). "drop_block" has the API drop the orphaned block
        # and carry on; the model only loses that one note to itself.
        thinking={"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
        betas=["thinking-binding-controls-2026-08-01"],
        output_config={"effort": effort} if effort else None,
        # Each request also saves a cache point at its end, so a document's later steps re-read
        # its earlier ones at a tenth of the price.
        request_params={"cache_control": {"type": "ephemeral"}},
    )


class _Chat(OpenAIChat):
    """OpenAIChat that turns CACHE_BREAK in a system prompt into a cache point (Claude only)."""

    cache_prefix: bool = False

    def _get_metrics(self, response_usage, *args, **kwargs):
        metrics = super()._get_metrics(response_usage, *args, **kwargs)
        try:
            _count(metrics)
        except Exception:  # noqa: BLE001 — counting must never break a model call
            pass
        return metrics

    def _format_message(self, message, *args, **kwargs):
        out = super()._format_message(message, *args, **kwargs)
        content = out.get("content")
        if out.get("role") in ("system", "developer") and isinstance(content, str) and CACHE_BREAK in content:
            shared, rest = content.split(CACHE_BREAK, 1)
            rest = rest.replace(CACHE_BREAK, "\n")
            if self.cache_prefix:
                out["content"] = [{"type": "text", "text": shared, "cache_control": {"type": "ephemeral"}},
                                  {"type": "text", "text": "\n" + rest}]
            else:
                out["content"] = f"{shared}\n{rest}"
        return out


class LLMClient:
    """Thread-safe, cached LLM/embeddings client."""

    def __init__(self):
        self._lock = threading.RLock()
        self._chat_cache: Dict[str, ChatOpenAI] = {}
        self._agno_cache: Dict[str, OpenAIChat] = {}
        self._emb_cache: Dict[str, OpenAIEmbeddings] = {}

    def get_chat_llm(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> ChatOpenAI:
        # settings.llm_* resolve the provider: OpenRouter by default, or a self-hosted
        # OpenAI-compatible server when LLM_BASE_URL is set. `llm_model` lets one
        # self-hosted model stand in for every per-agent model id.
        model = settings.llm_model(model or _DEFAULT_MODEL)
        api_key = api_key or settings.llm_api_key
        base_url = base_url or settings.llm_base_url
        extra_body = settings.llm_extra_body
        # The thinking flag is part of the cache identity: without it, flipping
        # LLM_ENABLE_THINKING would keep handing back a client built the old way.
        key = f"{model}:{base_url}:{max_tokens}:{extra_body}"
        with self._lock:
            if key not in self._chat_cache:
                kwargs = {
                    "model": model,
                    "openai_api_key": api_key,
                    "openai_api_base": base_url,
                }
                if max_tokens is not None:
                    kwargs["max_tokens"] = max_tokens
                if extra_body:
                    kwargs["extra_body"] = extra_body
                self._chat_cache[key] = ChatOpenAI(**kwargs)
            return self._chat_cache[key]

    def get_chat_llm_agno(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = 0.1,
        reasoning_effort: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> OpenAIChat:
        model = settings.llm_model(model or _DEFAULT_MODEL)
        api_key = api_key or settings.llm_api_key
        base_url = base_url or settings.llm_base_url
        max_tokens = max_tokens or 10000
        temperature = 0.1 if temperature is None else temperature
        if settings.has_anthropic_key and model.startswith("anthropic/") and not settings.llm_is_self_hosted:
            # A new client object for every agent, so no state is shared between writers.
            return _claude(model, max_tokens, reasoning_effort, timeout)
        extra_body = dict(settings.llm_extra_body)
        # OpenRouter's cap on a reasoning model. Only for a hosted provider: a self-hosted server
        # has its own thinking switch (see settings.llm_extra_body).
        if reasoning_effort and not settings.llm_is_self_hosted:
            extra_body["reasoning"] = {"effort": reasoning_effort}
        # Prompt caching. An agent resends everything so far on every step (for a writer: the
        # whole solicitation and plan, dozens of times per document), and that repeated input was
        # most of a document's cost. Claude caches only when asked: this one field has OpenRouter
        # mark the end of each request as a cache point, so the next step re-reads the earlier
        # text at a tenth of the price. Other providers cache on their own or ignore it, and a
        # self-hosted server would reject an unknown field, so it is sent for Claude only.
        claude = model.startswith("anthropic/") and not settings.llm_is_self_hosted
        if claude:
            extra_body["cache_control"] = {"type": "ephemeral"}
        elif settings.OPENROUTER_PROVIDER and not settings.llm_is_self_hosted:
            # One named host, and a refusal rather than a quiet switch to another if it is down.
            extra_body["provider"] = {"order": [settings.OPENROUTER_PROVIDER], "allow_fallbacks": False}
        key = f"{model}:{base_url}:{max_tokens}:{temperature}:{extra_body}:{timeout}"
        with self._lock:
            if key not in self._agno_cache:
                self._agno_cache[key] = _Chat(
                    id=model, api_key=api_key, base_url=base_url,
                    max_tokens=max_tokens, temperature=temperature, timeout=timeout,
                    # Carries chat_template_kwargs.enable_thinking to a self-hosted server;
                    # empty (and therefore absent) for a hosted provider.
                    extra_body=extra_body or None,
                )
                self._agno_cache[key].cache_prefix = claude
            return self._agno_cache[key]

    def get_embeddings(self) -> OpenAIEmbeddings:
        key = settings.EMBEDDING_MODEL
        with self._lock:
            if key not in self._emb_cache:
                self._emb_cache[key] = OpenAIEmbeddings(
                    openai_api_key=settings.OPENROUTER_API_KEY,
                    openai_api_base=settings.OPENROUTER_BASE_URL,
                    model=key,
                    dimensions=1536,
                    # Send plain strings: by default LangChain pre-tokenizes with tiktoken and
                    # posts token-id arrays, which only OpenAI's own endpoint accepts.
                    check_embedding_ctx_length=False,
                    request_timeout=60,
                    max_retries=3,
                )
            return self._emb_cache[key]

    def clear_cache(self) -> None:
        with self._lock:
            self._chat_cache.clear()
            self._agno_cache.clear()
            self._emb_cache.clear()


_llm_client: Optional[LLMClient] = None
_client_lock = threading.RLock()


def get_llm_client() -> LLMClient:
    global _llm_client
    with _client_lock:
        if _llm_client is None:
            _llm_client = LLMClient()
        return _llm_client


def get_chat_llm(
    model: Optional[str] = None, api_key: Optional[str] = None,
    base_url: Optional[str] = None, max_tokens: Optional[int] = None,
) -> ChatOpenAI:
    return get_llm_client().get_chat_llm(model=model, api_key=api_key, base_url=base_url, max_tokens=max_tokens)


def get_chat_llm_agno(
    model: Optional[str] = None, api_key: Optional[str] = None,
    base_url: Optional[str] = None, max_tokens: Optional[int] = None,
    temperature: Optional[float] = 0.1, reasoning_effort: Optional[str] = None,
    timeout: Optional[float] = None,
) -> OpenAIChat:
    return get_llm_client().get_chat_llm_agno(
        model=model, api_key=api_key, base_url=base_url, max_tokens=max_tokens,
        temperature=temperature, reasoning_effort=reasoning_effort, timeout=timeout,
    )


def get_embeddings() -> OpenAIEmbeddings:
    return get_llm_client().get_embeddings()
