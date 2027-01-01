"use client";

import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type PickedParagraph,
  type PreviewBlock,
  type PreviewSpan,
  type RequirementItem,
  type WriterChatMessage,
  getDocUrl,
  getWriterChat,
  getWriterPreview,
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
 * Polls while the writer is busy (writing, answering, editing) and stops when it's idle. Whether a
 * message is a question (answered, file untouched) or a change (rewritten) is the server's call.
 *
 * Beside the chat, the document itself as it is in the bid folder now (read from the file, so
 * edits people made in Word show). Click a paragraph to pick it: the next message is about that
 * paragraph only, and a change rewrites just it, in the file.
 */
/** Opened from a review finding: the words to find in the file, and what to suggest asking. */
export type ChatFocus = { quote: string; ask?: string };

const norm = (t: string) => t.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
const blockText = (b: PreviewBlock) =>
  b.kind === "table" ? b.rows.map((r) => r.map((c) => c.map((sp) => sp.text).join("")).join(" ")).join(" ") : b.text;

/** The block of the file that holds a quoted passage: the paragraph that contains it, else the
 *  table that does, else the block sharing most of its words. None when the file has moved on. */
function findBlock(blocks: PreviewBlock[], quote: string): PreviewBlock | null {
  const q = norm(quote);
  if (q.length < 8) return null;
  const holds = blocks.filter((b) => norm(blockText(b)).includes(q));
  const exact = holds.find((b) => b.kind !== "table") ?? holds[0];
  if (exact) return exact;
  const words = [...new Set(q.split(" ").filter((w) => w.length > 2))];
  if (words.length < 3) return null;
  let best: PreviewBlock | null = null;
  let most = 0;
  for (const b of blocks) {
    const have = new Set(norm(blockText(b)).split(" "));
    const share = words.filter((w) => have.has(w)).length / words.length;
    if (share > most) [best, most] = [b, share];
  }
  return most >= 0.75 ? best : null;
}

export default function WriterChat({
  oppId,
  item,
  focus,
  onClose,
}: {
  oppId: string;
  item: RequirementItem;
  focus?: ChatFocus;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  // Until the person types or picks, the message and the paragraph are the ones the finding gives.
  const [typed, setTyped] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [chosen, setChosen] = useState<PickedParagraph | null | undefined>(undefined);
  const [showDoc, setShowDoc] = useState(true); // narrow screens show one pane at a time
  const endRef = useRef<HTMLDivElement | null>(null);
  const key = ["writer-chat", oppId, item.id];

  const chat = useQuery({
    queryKey: key,
    queryFn: () => getWriterChat(oppId, item.id),
    refetchInterval: (q) => {
      const d = q.state.data;
      const busy = d?.gen_status === "queued" || d?.gen_status === "writing" || !!d?.chat_status;
      return busy ? 1500 : false;
    },
  });
  const data = chat.data;
  const writing = data?.gen_status === "queued" || data?.gen_status === "writing";
  const answering = data?.chat_status === "answering";
  const editing = data?.chat_status === "editing";
  const busy = writing || answering || editing;
  const messages = data?.messages ?? [];

  const previewKey = ["writer-preview", oppId, item.id];
  const preview = useQuery({
    queryKey: previewKey,
    queryFn: () => getWriterPreview(oppId, item.id),
    enabled: !!data?.written,
    staleTime: Infinity, // the file only changes when the writer finishes (refetched below) or a person edits it
  });

  // Where a review finding points: found in the file as it is now, so an edit made since shows.
  const hit = useMemo(
    () => (focus && preview.data ? findBlock(preview.data.blocks, focus.quote) : null),
    [focus, preview.data],
  );
  const canPick = !!hit && hit.kind !== "table" && hit.kind !== "heading" && hit.editable;
  const fromFinding: PickedParagraph | null = canPick && hit ? { block_id: hit.id, text: blockText(hit) } : null;
  const picked = chosen === undefined ? fromFinding : chosen;
  const text = typed ?? (fromFinding && chosen === undefined ? focus?.ask ?? "" : "");
  const setText = (v: string) => setTyped(v);
  const setPicked = (v: PickedParagraph | null) => setChosen(v);
  const spot: "here" | "table" | "lost" | null = !focus || !preview.data ? null : !hit ? "lost" : canPick ? "here" : "table";
  const hitId = hit?.id;
  useEffect(() => {
    if (!hitId) return;
    const el = document.querySelector(`[data-block="${CSS.escape(hitId)}"]`);
    el?.scrollIntoView({ block: "center" });
  }, [hitId]);

  // When the writer goes idle: the checklist row (files, pages, gaps) is stale, and polling has
  // just stopped — so take one more look shortly after, in case a last message landed in between.
  const wasBusy = useRef(busy);
  useEffect(() => {
    if (wasBusy.current && !busy) {
      void qc.invalidateQueries({ queryKey: queryKeys.requirements(oppId) });
      void qc.invalidateQueries({ queryKey: ["writer-preview", oppId, item.id] });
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
    mutationFn: (v: { m: string; target: PickedParagraph | null }) => sendWriterChat(oppId, item.id, v.m, v.target),
    onSuccess: () => {
      setText("");
      setPicked(null);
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
    send.mutate({ m, target: picked });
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
              {writing ? "Writing…" : editing ? "Changing a paragraph…" : answering ? "Thinking…" : written ? "Click a paragraph to change just that part" : "Not written yet"}
            </div>
          </div>
          {written && (
            <button className="mini-btn wc-pane-toggle" onClick={() => setShowDoc((v) => !v)}>
              {showDoc ? "Show chat" : "Show document"}
            </button>
          )}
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

        <div className={`wc-split ${written ? "has-doc" : ""} ${showDoc ? "doc-first" : "chat-first"}`}>
        {written && (
          <DocPreview
            blocks={preview.data?.blocks}
            loading={preview.isPending}
            failed={preview.isError}
            failNote={preview.data?.note}
            busy={busy}
            picked={picked}
            foundId={hitId}
            spot={spot}
            onPick={(b) => {
              setPicked(b);
              setError(null);
              setShowDoc(false);
            }}
            onRetry={() => void preview.refetch()}
          />
        )}
        <div className="wc-chat">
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
              <span className="spin-dot" aria-hidden /> {writing ? "Working on it…" : editing ? "Changing that paragraph…" : "Thinking…"}
            </div>
          )}
          <div ref={endRef} />
        </div>

        <footer className="wc-foot">
          {picked && (
            <div className="wc-picked">
              <span className="wc-picked-label">This paragraph</span>
              <span className="wc-picked-text">{picked.text}</span>
              <button className="wc-picked-x" onClick={() => setPicked(null)} aria-label="Unpick the paragraph" title="Unpick">
                ✕
              </button>
            </div>
          )}
          <textarea
            className="wc-input"
            rows={2}
            maxLength={4000}
            value={text}
            disabled={send.isPending}
            placeholder={
              busy
                ? "The writer is working. You can type, and send when it's done."
                : picked
                  ? "What should change in this paragraph? Or ask why it says this."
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
        </div>
        </div>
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

/** The document as a page, read from the file. Paragraphs and bullets can be picked; headings
 *  and tables are shown only (tables hold facts copied from the company's records). */
function DocPreview({
  blocks,
  loading,
  failed,
  failNote,
  busy,
  picked,
  foundId,
  spot,
  onPick,
  onRetry,
}: {
  blocks?: PreviewBlock[];
  loading: boolean;
  failed: boolean;
  failNote?: string; // the server's sentence for a file that is not shown here (a government PDF form)
  busy: boolean;
  picked: PickedParagraph | null;
  foundId?: string;
  spot?: "here" | "table" | "lost" | null;
  onPick: (p: PickedParagraph) => void;
  onRetry: () => void;
}) {
  return (
    <div className="wc-doc" aria-label="The document">
      {busy && <div className="wc-doc-busy">The writer is changing this document. It will refresh when done.</div>}
      {!busy && spot && (
        <div className={`wc-spot ${spot}`}>
          {spot === "here"
            ? "The highlighted paragraph is the one the review flagged. Say what should change in the chat, or press Open the file to edit it yourself."
            : spot === "table"
              ? "The flagged words are in the highlighted table. Tables are changed in the file itself: press Open the file."
              : "Couldn't find those exact words in the file. It may have been changed since the check. Press Update under What to submit to check again."}
        </div>
      )}
      {loading ? (
        <div className="wc-empty">Opening the file…</div>
      ) : failNote ? (
        <div className="wc-empty">{failNote}</div>
      ) : failed ? (
        <div className="wc-empty">
          Couldn&apos;t open the file in the bid folder.
          <div>
            <button className="mini-btn" onClick={onRetry}>
              Try again
            </button>
          </div>
        </div>
      ) : !blocks?.length ? (
        <div className="wc-empty">The file is empty or not in the bid folder yet.</div>
      ) : (
        <article className="wc-page">
          {blocks.map((b) => {
            if (b.kind === "heading") {
              const H = b.level <= 1 ? "h2" : "h3";
              return (
                <H key={b.id} data-block={b.id} className={`wc-h wc-h${Math.min(b.level, 3)}${foundId === b.id ? " found" : ""}`}>
                  <Spans spans={b.spans} />
                </H>
              );
            }
            if (b.kind === "table") {
              return (
                <table key={b.id} data-block={b.id} className={`wc-table${foundId === b.id ? " found" : ""}`}>
                  <tbody>
                    {b.rows.map((r, i) => (
                      <tr key={i}>
                        {r.map((c, j) => (
                          <td key={j}>
                            <Spans spans={c} />
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              );
            }
            const isPicked = picked?.block_id === b.id;
            const pick = () => b.editable && !busy && onPick({ block_id: b.id, text: b.text });
            return (
              <p
                key={b.id}
                data-block={b.id}
                className={`wc-p ${b.kind === "bullet" ? "bullet" : ""} ${b.editable ? "pickable" : ""} ${isPicked ? "picked" : ""} ${foundId === b.id ? "found" : ""}`}
                role={b.editable ? "button" : undefined}
                tabIndex={b.editable ? 0 : undefined}
                title={b.editable ? "Change this paragraph" : undefined}
                onClick={pick}
                onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), pick())}
              >
                <Spans spans={b.spans} boldLead={b.bold_lead} />
              </p>
            );
          })}
        </article>
      )}
    </div>
  );
}

/** Text with review markers highlighted, and a bold lead ("Nexagen Response:") when there is one. */
function Spans({ spans, boldLead = 0 }: { spans: PreviewSpan[]; boldLead?: number }) {
  let left = boldLead;
  const out: ReactNode[] = [];
  spans.forEach((s, i) => {
    if (s.flag) {
      out.push(
        <mark key={i} className="wc-flag">
          {s.text}
        </mark>,
      );
      return;
    }
    if (left > 0) {
      const head = s.text.slice(0, left);
      const rest = s.text.slice(left);
      left -= head.length;
      out.push(<b key={`${i}b`}>{head}</b>);
      if (rest) out.push(<span key={i}>{rest}</span>);
      return;
    }
    out.push(<span key={i}>{s.text}</span>);
  });
  return <>{out}</>;
}
