"""Application configuration from environment variables."""
from pydantic_settings import BaseSettings

# Every text/chat agent runs on one cheap model unless its own *_MODEL env var says otherwise.
# GLM 5.3 Flash (Z.ai, via OpenRouter): $0.15/M in, $0.50/M out (Oct 2026), tool calling,
# JSON mode, 1M context, text+image input. Its thinking is always on but short.
# Note: it is missing from OpenRouter's public /models list yet callable — check
# /api/v1/models/z-ai/glm-5.3-flash/endpoints.
DEFAULT_TEXT_MODEL = "z-ai/glm-5.3-flash"


class Settings(BaseSettings):
    # MongoDB — the CRM / pipeline source of truth
    MONGODB_URL: str = "mongodb://localhost:27017"
    MONGODB_DATABASE: str = "collecct"

    

    # OpenRouter — used for Excel extraction
    OPENROUTER_API_KEY: str = ""
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    EXTRACTION_MODEL: str = DEFAULT_TEXT_MODEL
    # The mail sweep reads signatures with this model (one call per sender per sweep). It was
    # gemma-4-26b-a4b-it (A/B'd equal to gemma-4-31b and nemotron-3-super-120b on real
    # signatures); now the shared cheap default with every other agent. A 5-line signature
    # needs no big model — if titles/phones come back wrong, set SIGNATURE_MODEL back.
    SIGNATURE_MODEL: str = DEFAULT_TEXT_MODEL

    # Embeddings (semantic search over the contact graph, SharePoint structure and library
    # passages) go through OpenRouter, ALWAYS — even when chat is pointed at a self-hosted
    # server, which serves no embeddings. Same model and 1536 dims as the direct OpenAI key
    # used before, so vectors already stored stay comparable. ~$0.02/M tokens.
    EMBEDDING_MODEL: str = "openai/text-embedding-3-small"
    # No longer used (the direct OpenAI key went dead 2026-10); kept so an old .env still loads.
    OPENAI_API_KEY: str = ""

    # Langfuse — LLM observability. When both keys are set, client/langfuse_client.py
    # instruments the openai SDK (which Agno agents and LangChain both use) so every model
    # call is traced. Empty keys => tracing is a silent no-op.
    LANGFUSE_PUBLIC_KEY: str = ""
    LANGFUSE_SECRET_KEY: str = ""
    LANGFUSE_BASE_URL: str = "https://us.cloud.langfuse.com"

    # iDrive e2 — S3-compatible storage for generated documents
    IDRIVE_E2_ENDPOINT: str = ""
    IDRIVE_E2_ACCESS_KEY: str = ""
    IDRIVE_E2_SECRET_KEY: str = ""
    IDRIVE_E2_BUCKET: str = ""

    # Exa — web search tool for agents
    EXA_API_KEY: str = ""


    # SAM.gov Entity API — fetch a company's registration details from its UEI
    # (free key from api.data.gov / sam.gov). Used by the Organisation settings.
    SAM_GOV_API_KEY: str = ""
    SAM_GOV_BASE_URL: str = "https://api.sam.gov"

    # FalkorDB — the CRM knowledge graph (people / companies / relationships)
    GRAPH_DATABASE_URL: str = "localhost"  # host
    GRAPH_DATABASE_PORT: int = 6379
    GRAPH_DATABASE_USERNAME: str = ""
    GRAPH_DATABASE_PASSWORD: str = ""
    GRAPH_DATABASE_SSL: bool = False
    GRAPH_DATABASE_NAME: str = "collecct_network"

    # Redis / Celery (background tasks).
    # Prefer REDIS_URL (a full redis://[:user]:pass@host:port URL — supports auth, as on
    # Railway). HOST/PORT are the local-dev fallback when REDIS_URL is empty.
    REDIS_URL: str = ""
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379

    @property
    def redis_base_url(self) -> str:
        """Base Redis URL with NO db suffix (callers append /0, /1, ...). Uses REDIS_URL
        (incl. auth) when set, else builds from HOST/PORT. Strips a trailing /<db> if given."""
        import re

        url = self.REDIS_URL or f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}"
        return re.sub(r"/\d+$", "", url.rstrip("/"))

    # Composio — managed auth + tools (Outlook mail + calendar for the Relation Agent)
    COMPOSIO_API_KEY: str = ""
    COMPOSIO_OUTLOOK_AUTH_CONFIG_ID: str = "ac_PsLAI3OTqliY"
    # SharePoint uses TWO chained connections (one "Connect Library" click, back-to-back
    # Microsoft consent — see routers/composio.py SHAREPOINT_STAGES):
    #  1. Microsoft GRAPH (sharepoint_graph) — structure, per-item permissions, M365/Entra
    #     group expansion, and the write scopes (Sites.ReadWrite.All / Sites.FullControl.All /
    #     Files.ReadWrite.All) needed to provision Bid folders.
    #  2. SharePoint REST (share_point) — the one thing Graph can't do: list the members of a
    #     native SharePoint site group (Owners/Members/Visitors), for EXACT per-person ACLs.
    COMPOSIO_SHAREPOINT_AUTH_CONFIG_ID: str = "ac_0AMz8kC7i7ML"
    COMPOSIO_SHAREPOINT_REST_AUTH_CONFIG_ID: str = "ac_8-hZJL5A6HFi"
    # A company's files are in SharePoint OR Google Drive. Drive is one connection with the full
    # `drive` scope: the library reads files people already have, not only ones Collecct made.
    COMPOSIO_GOOGLEDRIVE_AUTH_CONFIG_ID: str = "ac_Q8YeegusNAQe"
    # Mail triage: verifies POST /api/webhooks/composio (OUTLOOK_MESSAGE_TRIGGER events).
    # From the Composio dashboard: Project Settings -> Webhook, after pointing the webhook
    # URL there at this backend's /api/webhooks/composio. MUST be set for the webhook to
    # accept anything — an empty secret fails every signature check by design.
    COMPOSIO_WEBHOOK_SECRET: str = ""

    # The daily SAM.gov scan (11:00 UTC): pulls new notices and runs the Analyst on them.
    # Off unless SAM_DAILY_SCAN_ENABLED=true. Off, the scheduler drops the job AND nothing runs
    # the Analyst on SAM.gov notices by itself (a queued scan, its document-then-analyse step,
    # amendments, Watch rechecks). What a person starts still runs: "Run analyst", hand-picked
    # notices from "Pull from SAM.gov", uploads. Beat reads this at start, so restart it.
    SAM_DAILY_SCAN_ENABLED: bool = False

    # SharePoint structure graph (separate FalkorDB graph from the contact network)
    SHAREPOINT_GRAPH_NAME: str = "sharepoint_structure"
    
    
    # ---- Agent models — one per agent, so each can be tuned independently ----
    ANALYST_MODEL: str = DEFAULT_TEXT_MODEL   # bid / no-bid analyst
    CRM_MODEL: str = DEFAULT_TEXT_MODEL      # relation / contact-finding agent
    RESEARCH_MODEL: str = DEFAULT_TEXT_MODEL  # company research (contact companies)
    # The org's OWN company profile, researched once when an admin saves their UEI. Small
    # model on purpose: it runs a handful of times per org, not per contact. Swap via env
    # if the output quality is not good enough — the result is admin-editable either way.
    ORG_PROFILE_MODEL: str = DEFAULT_TEXT_MODEL
    CAPTURE_MODEL: str = DEFAULT_TEXT_MODEL  # capture strategy + deliverables
    MAIL_MODEL: str = DEFAULT_TEXT_MODEL     # outreach drafting
    BRIEF_MODEL: str = DEFAULT_TEXT_MODEL    # call brief (org-level meeting prep)
    UPCOMING_MODEL: str = DEFAULT_TEXT_MODEL  # fit score for contracts about to end

    # Manual opportunity upload — the small/fast model that digests big solicitation
    # packages. If the whole package fits (<= STUFF_MAX) it's kept verbatim with no
    # model call; otherwise each document is summarized in ONE call (natural boundaries),
    # then the per-document digests are merged.
    DOC_DIGEST_MODEL: str = DEFAULT_TEXT_MODEL
    # ~50k tokens @ ~4 chars/token. <= this total => keep verbatim, no LLM call.
    # Sized to FIT A CONTEXT WINDOW, not to the model's advertised maximum: the self-hosted
    # Gemma runs with n_ctx=65536 (even though the weights train to 262k), so the old 2,000,000
    # chars (~500k tokens) would have been stuffed verbatim into a prompt eight times too big
    # for the server — which fails at request time, after the whole document was assembled.
    DOC_DIGEST_STUFF_MAX_CHARS: int = 200000

    # Library analysis — every SharePoint file is read once (and again only when it changes),
    # sorted into a category and its key facts pulled out. Hundreds of files per org, so a
    # small model. GLM 5.3 Flash: $0.15/M in, $0.50/M out (Oct 2026). Its thinking can't be
    # turned off, but it spent only ~30-100 thinking tokens per file in testing: ~5s and
    # ~$0.0002 for a 3k-token capture plan, categorised correctly with nothing invented.
    LIBRARY_MODEL: str = DEFAULT_TEXT_MODEL

    # PriceIQ, the pricing product each organisation connects with its own API key (Organisation
    # settings). These two are the same for everyone on a server: where PriceIQ's API answers,
    # and where its app opens for a person to review a price.
    PRICEIQ_API_URL: str = ""
    PRICEIQ_APP_URL: str = ""
    # How much of each document the model reads. The category and the facts live in the
    # opening pages; ~15k tokens keeps a 100-page past proposal cheap and fits Gemma's 64k.
    LIBRARY_READ_CHARS: int = 60000
    # Files bigger than this are skipped (video exports, scanned archives) — not worth a parse.
    LIBRARY_MAX_FILE_MB: int = 40

    # Reading what a solicitation requires. Runs once per bid and misses are expensive (one
    # missed form can disqualify an offer), so it reads the original files rather than a digest,
    # and now the same whole text the plan and the writers get. It used to be cut to 160,000
    # characters because GLM 5.3 Flash spent its whole output budget thinking on long input and
    # returned nothing; with thinking set to low it reads 750,000 characters (160,000 tokens) in
    # about 25 seconds for two cents (measured on DHS NCCS 2.0, 2026-12-24). The old cap made
    # a 206,000-character package of four files say "very large and wasn't read in full".
    REQUIREMENTS_MODEL: str = DEFAULT_TEXT_MODEL
    REQUIREMENTS_READ_CHARS: int = 750000
    # How much of a solicitation's text is kept for the bid: what the reader of the rounds, the
    # master plan and every writer are given (all on WRITER_MODEL, a 1M-token context). 750,000
    # characters is about 190,000 tokens (the user's call, 2026-12-24; it was 160,000 for
    # everything, which trimmed PEREGRINE's model agreement). Past it, long files are trimmed.
    SOLICITATION_READ_CHARS: int = 750000
    # Writing the bid's documents. Set apart from DEFAULT_TEXT_MODEL because this text goes to
    # the government under the company's name.
    # Sonnet 5.5 (2026-12-09, the user's call): better proposal prose than Haiku 5.5, at $2/$10 per
    # million tokens against $0.10/$0.50. Used by the main writer and what writes with it: its
    # helpers and paragraph edits.
    WRITER_MODEL: str = "anthropic/claude-sonnet-5.6"
    # How hard the writer thinks; "low" made Sonnet 5.5 skip most of its searches.
    WRITER_EFFORT: str = "medium"
    # The most a writer may produce in one reply. A host whose own limit is lower refuses the
    # request outright (Perplexity allows 65,536), so lower this when pinning such a host.
    WRITER_MAX_TOKENS: int = 128000
    # Which writer the Write button runs: "skill" = agent/document_writer.py (researches, lays out
    # in the company's format or fills the government's form, self-checks); "classic" = the older
    # proposal_writer pipeline. Switch back with WRITER_ENGINE=classic if the skill writer misbehaves.
    WRITER_ENGINE: str = "skill"
    # Jev (TypeSafe) via OpenRouter: a cheap decision model (probabilities, no prose) used to match
    # re-read checklist items and to check the Analyst's "blockers" against the company's files.
    JEV_MODEL: str = "typesafe/jev-1.14"
    # First look at a new SAM.gov notice (agent/first_pass.py): Jev sorts it for a fraction of a
    # cent, and only a notice with a real chance of a bid goes on to the Analyst. Off = every
    # notice goes to the Analyst, as before.
    FIRST_PASS_ENABLED: bool = True
    # TOKENS of notice text Jev may read (its window is 262k). Not characters.
    FIRST_PASS_MAX_TOKENS: int = 150_000
    # A notice goes to the Analyst when Jev gives a bid at least this chance. Low on purpose:
    # hiding a real bid costs far more than one extra Analyst run.
    FIRST_PASS_MIN_BID: float = 0.10
    # Grading a drafted submission against its own solicitation (agent/proposal_grader.py). It
    # reads as an evaluator and must quote the document for every finding, so not the cheap model.
    # GPT-6 Luna (2026-12-23, the user's call, to cut cost): $0.10/$0.50 per million tokens against
    # Sonnet 5.6's $2/$10. One run on the PEREGRINE package against Sonnet and GPT-6.1 Terra: same
    # evaluator score and the same contradiction as Sonnet, but it checks forms in less detail
    # (46 required parts in the last round against Sonnet's 67) and missed a second contradiction
    # Terra found. Go back to Sonnet here if reviews start missing things. A stricter model
    # (Terra) flags every figure outside the plan's proven facts; code settles those against the
    # library itself (proposal_grader.library_support).
    GRADER_MODEL: str = "openai/gpt-6-luna"
    # Open models (DeepSeek, Kimi, GLM) are hosted by dozens of companies, and OpenRouter picks
    # the cheapest unless told otherwise. Name one here (its OpenRouter slug, e.g. "perplexity")
    # to send every non-Claude request to that host only: no fallback to another. Empty = any.
    OPENROUTER_PROVIDER: str = ""
    # With a key here, every Claude model ("anthropic/...") is called on Anthropic's own API with
    # its official SDK, not through OpenRouter; other models still go through OpenRouter. Empty =
    # everything through OpenRouter, as before. A value that is not an Anthropic key (a host that
    # insists on some value gets "unused") counts as empty: see has_anthropic_key.
    ANTHROPIC_API_KEY: str = ""
    # Rating the company against a solicitation (agent/capability_agent.py): an agent per area
    # researches the library (searches, reads whole proposals) and picks the proof. DeepSeek
    # V4.1 Flash, the user's call (2026-12-10; $0.045/$0.25 per million tokens, 1M context,
    # tools). The old false gaps came from showing the model only three passages per
    # requirement, not from the model.
    # Market intelligence for one bid (agent/market_agent.py): judgement over award records and
    # the web, once per bid. GLM 5.3, the full model and not Flash (user's call, 2027-01-02: only
    # the proposal writer gets Sonnet). Via OpenRouter: $0.08/M in, $1.55/M out.
    MARKET_MODEL: str = "z-ai/glm-5.3"
    CAPABILITY_MODEL: str = "deepseek/deepseek-v4.1-flash-1017"
    CAPABILITY_EFFORT: str = "medium"  # "low" made Sonnet skip its searches in the writer
    # Learning the company's voice from its proposals (agent/voice_profile.py) stays on Haiku.
    VOICE_MODEL: str = "anthropic/claude-haiku-5.5"
    # The chat beside each drafted document: answers "why did you…" questions and works out
    # whether a message is a question or a change. Cheap by default; it reads the last draft,
    # not the whole solicitation.
    WRITER_CHAT_MODEL: str = DEFAULT_TEXT_MODEL
    # The last read of each drafted document: is everything it names the current industry
    # standard (agent/standards_reviewer.py). It needs to KNOW what is current, so not the cheap one.
    STANDARDS_MODEL: str = "anthropic/claude-haiku-5.5"
    # The writer's prose is reworded by a second model before it is rendered, so the writer's own
    # text watermark doesn't reach the government (utils/rewrite_pass.py). The host is pinned,
    # with no fallback to anyone else.
    # Mistral 5 Flash since 2026-12-28 (the user's choice after a side-by-side test): on the same
    # passages it kept who does the work and every commitment word, where Inkling changed both
    # and Gemma 4 flattened the prose ("basic writing", Parth). The trade: Mistral is its only
    # host on OpenRouter, so the model's maker picks the words. Whether Mistral marks its text is
    # not known. For a model run by a neutral host instead: thinkingmachines/inkling with
    # REWRITE_PROVIDERS=modal, REWRITE_QUANTIZATIONS=nvfp4,unknown, REWRITE_REASONING=off.
    # OpenRouter by default; it does NOT follow LLM_BASE_URL. To run it on the lab box instead
    # (the only setup where nobody else runs the model), set REWRITE_BASE_URL to the tunnel and
    # REWRITE_MODEL to the id it serves (gemma4-31b). Empty REWRITE_MODEL = off.
    REWRITE_MODEL: str = "mistralai/mistral-5-flash"
    REWRITE_PROVIDERS: str = "mistral"
    # Which weights the host may serve ("unknown" is what Mistral and Modal report).
    REWRITE_QUANTIZATIONS: str = "unknown"
    # Mistral 5 Flash refuses to run with thinking off (HTTP 400), so it thinks at the lowest
    # effort. "off" turns thinking off, for a model that allows it (Inkling, Gemma 4).
    REWRITE_REASONING: str = "low"
    REWRITE_BASE_URL: str = ""
    # /api/health/threads (who holds the container's threads) is off until this is set; callers
    # send it as the X-Diagnostics-Token header. Staff-only: it shows server internals.
    DIAGNOSTICS_TOKEN: str = ""

    # Capture agent — text-to-image generation via OpenRouter's Image API (POST /images).
    # NOTE: image generation always stays on OpenRouter — a self-hosted text model (Gemma)
    # cannot serve it — so this one deliberately does NOT follow LLM_BASE_URL below.
    IMAGE_GEN_MODEL: str = "openai/gpt-image-2"
    IMAGE_GEN_SIZE: str = "1024x1024"

    # ---- Text-model provider (optional self-hosted override) -------------------------
    # Every TEXT/chat call — agents, signature + personal extraction, Excel ingest, the
    # REPL tool — resolves its endpoint through the three properties below. They default
    # to OpenRouter, so leaving these unset changes nothing.
    #
    # To run the whole system against a self-hosted OpenAI-compatible server (e.g. Gemma
    # behind vLLM / llama.cpp / Ollama on the lab box):
    #
    #   LLM_BASE_URL=http://localhost:8020/v1     # the SSM port-forward, from a laptop
    #   LLM_API_KEY=local                         # most local servers ignore it
    #   LLM_MODEL=google/gemma-3-27b-it           # whatever GET /v1/models reports
    #
    # IMPORTANT — "localhost" is relative to whatever runs THIS process. It is correct when
    # the backend runs on the same machine as the port-forward. If the backend runs on the
    # NJ server (Orionhub) or in a container, localhost is that box's own loopback and will
    # not reach the tunnel: use the address that box can actually reach the model on (e.g.
    # its Tailscale IP, http://100.x.y.z:8020/v1, or the container-host address).
    #
    # `scripts/check_llm.py` verifies whatever is configured before you run the agents.
    LLM_BASE_URL: str = ""
    LLM_API_KEY: str = ""
    # When set, this model id REPLACES every per-agent model below. A single self-hosted
    # server typically serves one model, and without this you would have to override
    # ANALYST_MODEL, CRM_MODEL, MAIL_MODEL, SIGNATURE_MODEL … individually and keep them
    # in sync. Leave empty to keep the per-agent models above.
    LLM_MODEL: str = ""

    # Reasoning ("thinking") models emit a chain of thought BEFORE the answer, and it is
    # charged against the same token budget. Measured on the lab box's gemma-4-31B, one
    # one-sentence answer cost 272 completion tokens with thinking vs 24 without — 11x the
    # tokens and 3.8x the wall-clock, for the same answer. Worse, when the budget runs out
    # mid-thought the reply comes back HTTP 200 with an EMPTY content field, which reads
    # downstream as "the model returned nothing" rather than as an error.
    #
    # Off by default: almost every call this system makes is extraction or short drafting,
    # where thinking buys nothing. Set LLM_ENABLE_THINKING=true for judgement-heavy work.
    #
    # Only `chat_template_kwargs.enable_thinking` actually works on llama.cpp — the
    # `reasoning_budget` and top-level `thinking` parameters are accepted and SILENTLY
    # IGNORED (both verified against the live server).
    LLM_ENABLE_THINKING: bool = False

    @property
    def llm_extra_body(self) -> dict:
        """Non-standard JSON body fields for the chat API.

        Returns {} for a hosted provider: `chat_template_kwargs` is a llama.cpp extension,
        and sending it to OpenRouter is at best ignored and at worst a 400. It is applied
        ONLY when we are pointed at a self-hosted server.
        """
        if not self.llm_is_self_hosted:
            return {}
        return {"chat_template_kwargs": {"enable_thinking": bool(self.LLM_ENABLE_THINKING)}}

    @property
    def llm_base_url(self) -> str:
        """The endpoint every text/chat call uses."""
        return (self.LLM_BASE_URL or self.OPENROUTER_BASE_URL).rstrip("/")

    @property
    def llm_api_key(self) -> str:
        """The key for that endpoint. Self-hosted servers usually ignore auth, but the
        OpenAI SDK refuses an empty key outright — so a placeholder stands in."""
        if self.LLM_BASE_URL:
            return self.LLM_API_KEY or "local"
        return self.OPENROUTER_API_KEY

    @property
    def llm_ready(self) -> bool:
        """Is a text model reachable at all? Self-hosting needs no API key, so the old
        `if not OPENROUTER_API_KEY: give up` guard would wrongly disable everything."""
        return bool(self.LLM_BASE_URL or self.OPENROUTER_API_KEY)

    def llm_model(self, configured: str) -> str:
        """`configured` unless a single self-hosted model overrides everything."""
        return self.LLM_MODEL or configured

    @property
    def has_anthropic_key(self) -> bool:
        """Only a real Anthropic key sends Claude models to Anthropic's own API. Anything else
        (empty, or a placeholder a host demanded) keeps them on OpenRouter."""
        return self.ANTHROPIC_API_KEY.strip().startswith("sk-ant-")

    @property
    def llm_is_self_hosted(self) -> bool:
        return bool(self.LLM_BASE_URL)

    @property
    def embeddings_enabled(self) -> bool:
        """Semantic search is on whenever we can reach OpenRouter."""
        return bool(self.OPENROUTER_API_KEY)


    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"


settings = Settings()
