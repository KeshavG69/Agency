"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type RequirementItem,
  type WriterChatMessage,
  getDocUrl,
  getWriterChat,
  sendWriterChat,
  writeRequirementItem,
} from "@/lib/data";
import { queryKeys } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";

/**
 * The chat beside one document the Proposal Writer drafts (Parth's ask, 2026-11-19): watch it
 * work, see why it chose what it did, ask it questions, and ask for changes — in one thread.
 *
 *   step      a thing it did ("Searched your past performance for …: 3 contracts")
 *   thinking  why it made its main choices
 *   ai        what it said: the summary after a draft, or an answer
 *   user      what the person typed
 *
 * Polls while the writer is busy (writing, or answering) and stops when it's idle. Whether a
 * message is a question (answered, file untouched) or a change (rewritten) is the server's call.
 */
export default function WriterChat({
  oppId,
  item,
  onClose,
}: {
  oppId: string;
  item: RequirementItem;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  const key = ["writer-chat", oppId, item.id];

  const chat = useQuery({
    queryKey: key,
    queryFn: () => getWriterChat(oppId, item.id),
    refetchInterval: (q) => {
      const d = q.state.data;
      const busy = d?.gen_status === "queued" || d?.gen_status === "writing" || d?.chat_status === "answering";
      return busy ? 1500 : false;
    },
  });
  const data = chat.data;
  const writing = data?.gen_status === "queued" || data?.gen_status === "writing";
  const answering = data?.chat_status === "answering";
  const busy = writing || answering;
  const messages = data?.messages ?? [];

  // When the writer goes idle: the checklist row (files, pages, gaps) is stale, and polling has
  // just stopped — so take one more look shortly after, in case a last message landed in between.
  const wasBusy = useRef(busy);
  useEffect(() => {
    if (wasBusy.current && !busy) {
      void qc.invalidateQueries({ queryKey: queryKeys.requirements(oppId) });
      const t = setTimeout(() => void qc.invalidateQueries({ queryKey: ["writer-chat", oppId, item.id] }), 1500);
      wasBusy.current = busy;
      return () => clearTimeout(t);
    }
    wasBusy.current = busy;
  }, [busy, qc, oppId, item.id]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length, busy]);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: key });
    void qc.invalidateQueries({ queryKey: queryKeys.requirements(oppId) });
  };

  const send = useMutation({
    mutationFn: (m: string) => sendWriterChat(oppId, item.id, m),
    onSuccess: () => {
      setText("");
      refresh();
    },
    onError: (e: unknown) => {
      const r = (e as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
      const d = r?.data?.detail;
      setError(r?.status && r.status < 500 && typeof d === "string" ? d : "Couldn't send that. Please try again.");
    },
  });
  const firstDraft = useMutation({
    mutationFn: () => writeRequirementItem(oppId, item.id),
    onSuccess: refresh,
    onError: () => toast("Couldn't start writing. Please try again."),
  });

  const submit = () => {
    const m = text.trim();
    if (!m) return setError("Type a message first.");
    if (busy) return setError("The writer is still working. Send this when it's done.");
    setError(null);
    send.mutate(m);
  };

  const file = item.files.find((f) => f.generated);
  const written = data?.written ?? !!file;
  const lastStepIndex = messages.reduce((acc, m, i) => (m.role === "step" ? i : acc), -1);

  return (
    <div className="wc-scrim" onClick={onClose}>
      <aside
        className="wc-panel"
        role="dialog"
        aria-modal="true"
        aria-label={`Chat about ${item.title}`}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => e.key === "Escape" && onClose()}
      >
        <header className="wc-head">
          <div className="min-w-0">
            <div className="wc-title">{item.title}</div>
            <div className="wc-sub">
              {writing ? "Writing…" : answering ? "Thinking…" : written ? "Chat with the writer" : "Not written yet"}
            </div>
          </div>
          {file && (
            <button
              className="mini-btn"
              onClick={async () => {
                try {
                  window.open(file.edit_url ?? (await getDocUrl(file.id)), "_blank", "noopener");
                } catch {
                  toast("Couldn't open that file.");
                }
              }}
            >
              Open the file
            </button>
          )}
          <button className="sheet-btn" onClick={onClose} aria-label="Close" title="Close">
            ✕
          </button>
        </header>

        <div className="wc-body" aria-live="polite">
          {chat.isPending ? (
            <div className="wc-empty">Loading…</div>
          ) : chat.isError ? (
            <div className="wc-empty">Couldn&apos;t load the chat. Close it and try again.</div>
          ) : messages.length === 0 && !busy ? (
            <div className="wc-empty">
              {written ? (
                <>
                  <b>This document was written before the chat existed.</b>
                  <p>Ask why it says something, or tell the writer what to change.</p>
                </>
              ) : (
                <>
                  <b>Nothing written yet.</b>
                  <p>Tell the writer anything it should know first (an answer from the contracting officer, a fact about your company), or just start.</p>
                  <button className="act-btn" disabled={firstDraft.isPending} onClick={() => firstDraft.mutate()}>
                    {firstDraft.isPending ? "Starting…" : "Write the first draft"}
                  </button>
                </>
              )}
            </div>
          ) : (
            messages.map((m, i) => <Message key={m.id} m={m} live={busy && i === lastStepIndex && writing} />)
          )}
          {busy && (
            <div className="wc-working">
              <span className="spin-dot" aria-hidden /> {writing ? "Working on it…" : "Thinking…"}
            </div>
          )}
          <div ref={endRef} />
        </div>

        <footer className="wc-foot">
          <textarea
            className="wc-input"
            rows={2}
            maxLength={4000}
            value={text}
            disabled={send.isPending}
            placeholder={
              busy
                ? "The writer is working. You can type, and send when it's done."
                : written
                  ? "Ask why it wrote something, or say what to change…"
                  : "Anything the writer should know? Sending this starts the draft."
            }
            onChange={(e) => {
              setText(e.target.value);
              setError(null);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
          />
          <div className="wc-foot-row">
            {error ? <span className="dl-err">{error}</span> : <span className="wc-hint">Enter to send · Shift+Enter for a new line</span>}
            <button className="act-btn" disabled={send.isPending || busy} onClick={submit}>
              {send.isPending ? "Sending…" : "Send"}
            </button>
          </div>
        </footer>
      </aside>
    </div>
  );
}

function Message({ m, live }: { m: WriterChatMessage; live: boolean }) {
  if (m.role === "step") {
    return (
      <div className={`wc-step ${live ? "live" : ""}`}>
        <span className="wc-step-mark" aria-hidden>
          {live ? <span className="spin-dot" /> : "✓"}
        </span>
        {m.text}
      </div>
    );
  }
  if (m.role === "thinking") {
    return (
      <div className="wc-thinking">
        <div className="wc-label">Why I wrote it this way</div>
        {m.text}
      </div>
    );
  }
  return <div className={m.role === "user" ? "wc-me" : "wc-ai"}>{m.role === "ai" ? <Inline text={m.text} /> : m.text}</div>;
}

/** The writer is told not to use markdown, but models slip: show **bold** as bold and drop a
 *  stray heading "#", rather than printing the symbols. Text only — never raw HTML. */
function Inline({ text }: { text: string }) {
  const clean = text.replace(/^#{1,6}\s+/gm, "");
  return (
    <>
      {clean.split(/(\*\*[^*\n]+\*\*)/g).map((part, i) =>
        part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
          <b key={i} style={{ fontWeight: 600 }}>{part.slice(2, -2)}</b>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  );
}
