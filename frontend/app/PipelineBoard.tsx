"use client";

import { priorityName } from "@/lib/priority";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { BidDecision, Opportunity, PipelineParams } from "@/lib/data";
import { opportunityListQuery } from "@/lib/queries";
import { dueLabel } from "@/lib/format";

type ColKey = "new" | "Watch" | "Bid" | "No-Bid";

// Left to right is the journey: not looked at yet → keep an eye on → pursue. No-bid sits last
// so the eye lands on the live work first.
const COLUMNS: { key: ColKey; label: string; hint: string }[] = [
  { key: "new", label: "Not analysed", hint: "No decision yet" },
  { key: "Watch", label: "Watch", hint: "Revisit later" },
  { key: "Bid", label: "Bid", hint: "Pursue" },
  { key: "No-Bid", label: "No-bid", hint: "Passed" },
];
const COL_PAGE = 25;

const colOf = (o: Opportunity): ColKey => o.bid_decision ?? "new";

/** $1.2M / $850K / $4,000 — board cards are glanced at, not audited. */
export function fmtMoney(v?: number | null): string | null {
  if (v == null || !Number.isFinite(v) || v <= 0) return null;
  if (v >= 1e9) return `$${(v / 1e9).toFixed(1).replace(/\.0$/, "")}B`;
  if (v >= 1e6) return `$${(v / 1e6).toFixed(1).replace(/\.0$/, "")}M`;
  if (v >= 1e4) return `$${Math.round(v / 1e3)}K`;
  return `$${Math.round(v).toLocaleString()}`;
}

type CardProps = {
  selectedId: string | null;
  decidingId: string | null;
  busyLabel: (o: Opportunity) => string | null;
  priColor: (p?: number) => string;
  onOpen: (id: string) => void;
  onHover: (id: string) => void;
};

/**
 * The Pipeline as a board: one column per verdict, one card per opportunity.
 *
 * Each column runs ITS OWN paged query (same endpoint and filters as the list, with the
 * verdict as the status). Grouping the list's single priority-sorted page instead left
 * whole columns empty — the top 50 by priority were all Watch/Bid, so 1,684 No-bids showed
 * "Nothing here". Dragging a card to another column is the same human override as the list's
 * Bid / Watch / No-bid buttons (same handler, recorded the same way); the move shows at once
 * and the columns settle when the refetch that every verdict change triggers lands.
 */
export default function PipelineBoard({
  params,
  statusFilter,
  counts,
  onDecide,
  ...card
}: CardProps & {
  /** The list's filters/search/date — everything except the status, which the column sets. */
  params: PipelineParams;
  /** The status pill in force. A verdict pill narrows the board to that one column. */
  statusFilter: string;
  counts: Record<string, number>;
  /** Saves the verdict; resolves when the save (or its revert) is done. */
  onDecide: (id: string, d: BidDecision) => Promise<void>;
}) {
  const qc = useQueryClient();
  const [drag, setDrag] = useState<{ id: string; from: ColKey } | null>(null);
  const [overCol, setOverCol] = useState<ColKey | null>(null);
  // A dropped card, shown in its new column ONLY while its save and the refetch after it are
  // in flight. Cleared in `finally`, so a failed save reverts and a later change made
  // anywhere else (the detail sheet, the list) is never masked by a stale override.
  const [moved, setMoved] = useState<Record<string, { to: ColKey; card: Opportunity }>>({});

  const cols = COLUMNS.some((c) => c.key === statusFilter)
    ? COLUMNS.filter((c) => c.key === statusFilter)
    : COLUMNS;

  const canDrop = (k: ColKey) => !!drag && k !== "new" && k !== drag.from;

  return (
    <div className="board-wrap">
      <div className="board" style={{ gridTemplateColumns: `repeat(${cols.length}, minmax(240px, 1fr))` }}>
        {cols.map((c) => (
          <BoardColumn
            key={c.key}
            col={c}
            params={params}
            count={counts[c.key]}
            moved={moved}
            dropState={overCol === c.key && canDrop(c.key) ? "drop" : drag && !canDrop(c.key) && drag.from !== c.key ? "nodrop" : ""}
            dragId={drag?.id ?? null}
            onDragStartCard={(o) => setDrag({ id: o.id, from: colOf(o) })}
            onDragEndCard={() => {
              setDrag(null);
              setOverCol(null);
            }}
            onDragOverCol={(e) => {
              if (!canDrop(c.key)) return;
              e.preventDefault();
              e.dataTransfer.dropEffect = "move";
              if (overCol !== c.key) setOverCol(c.key);
            }}
            onDragLeaveCol={() => setOverCol(null)}
            onDropCol={(o) => {
              setOverCol(null);
              setDrag(null);
              if (!o || !canDrop(c.key)) return;
              setMoved((m) => ({ ...m, [o.id]: { to: c.key, card: { ...o, bid_decision: c.key as BidDecision, decision_overridden: true } } }));
              void (async () => {
                try {
                  await onDecide(o.id, c.key as BidDecision);
                  // Wait for the columns to re-read the server before dropping the override,
                  // or the card would flash back to its old column for a moment.
                  await qc.refetchQueries({ queryKey: ["opportunities", "page"], type: "active" });
                } finally {
                  setMoved((m) => {
                    const next = { ...m };
                    delete next[o.id];
                    return next;
                  });
                }
              })();
            }}
            {...card}
          />
        ))}
      </div>
    </div>
  );
}

function BoardColumn({
  col,
  params,
  count,
  moved,
  dropState,
  dragId,
  onDragStartCard,
  onDragEndCard,
  onDragOverCol,
  onDragLeaveCol,
  onDropCol,
  selectedId,
  decidingId,
  busyLabel,
  priColor,
  onOpen,
  onHover,
}: CardProps & {
  col: { key: ColKey; label: string; hint: string };
  params: PipelineParams;
  count?: number;
  moved: Record<string, { to: ColKey; card: Opportunity }>;
  dropState: string;
  dragId: string | null;
  onDragStartCard: (o: Opportunity) => void;
  onDragEndCard: () => void;
  onDragOverCol: (e: React.DragEvent) => void;
  onDragLeaveCol: () => void;
  onDropCol: (o: Opportunity | null) => void;
}) {
  // The window is stored with the params it was opened for, so a filter change resets it
  // by derivation (same pattern as the list's "load more").
  const [win, setWin] = useState({ params, limit: COL_PAGE });
  const limit = win.params === params ? win.limit : COL_PAGE;

  const q = useQuery(
    opportunityListQuery({ ...params, status: col.key, offset: 0, limit, withCounts: false }),
  );
  const fetched = q.data?.items ?? [];
  const total = q.data?.total ?? count ?? 0;

  // Hide cards that were just moved OUT; show cards just moved IN (newest first).
  const incoming = Object.values(moved)
    .filter((m) => m.to === col.key && !fetched.some((o) => o.id === m.card.id))
    .map((m) => m.card);
  const cards = [...incoming, ...fetched.filter((o) => !moved[o.id] || moved[o.id].to === col.key)];

  const money = fmtMoney(cards.reduce((s, o) => s + (o.estimated_value ?? 0), 0));
  const partial = total > cards.length;
  const byId = (id: string) => cards.find((o) => o.id === id) ?? null;

  return (
    <section
      className={`board-col col-${col.key} ${dropState}`}
      onDragOver={onDragOverCol}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) onDragLeaveCol();
      }}
      onDrop={(e) => {
        e.preventDefault();
        const raw = e.dataTransfer.getData("application/json");
        let o: Opportunity | null = null;
        try {
          o = raw ? (JSON.parse(raw) as Opportunity) : null;
        } catch {
          o = null;
        }
        onDropCol(o);
      }}
      aria-label={`${col.label} column`}
    >
      <header className="board-col-head">
        <div className="bch-top">
          <span className="bch-dot" aria-hidden />
          <span className="bch-label">{col.label}</span>
          <span className="bch-count">{count ?? total}</span>
        </div>
        <div className="bch-sub">
          {money ? (
            <span title={partial ? `Value of the ${cards.length} shown so far` : undefined}>
              {money}
              {partial ? " in view" : ""}
            </span>
          ) : (
            <span>{col.hint}</span>
          )}
        </div>
      </header>
      <div className="board-cards">
        {q.isPending ? (
          <div className="board-empty">Loading…</div>
        ) : q.isError ? (
          <div className="board-empty">Couldn&apos;t load this column.</div>
        ) : cards.length === 0 ? (
          <div className="board-empty">{dropState === "drop" ? "Drop here" : "Nothing here"}</div>
        ) : (
          cards.map((o) => {
            const busy = busyLabel(o);
            const due = dueLabel(o.response_deadline);
            const value = fmtMoney(o.estimated_value);
            const movable = !busy && !decidingId && !moved[o.id];
            return (
              <article
                key={o.id}
                className={`board-card ${o.id === selectedId ? "sel" : ""} ${dragId === o.id ? "dragging" : ""} ${
                  decidingId === o.id ? "saving" : ""
                }`}
                draggable={movable}
                tabIndex={0}
                onDragStart={(e) => {
                  e.dataTransfer.setData("application/json", JSON.stringify(byId(o.id)));
                  e.dataTransfer.effectAllowed = "move";
                  onDragStartCard(o);
                }}
                onDragEnd={onDragEndCard}
                onMouseEnter={() => onHover(o.id)}
                onFocus={() => onHover(o.id)}
                onClick={() => onOpen(o.id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onOpen(o.id);
                  }
                }}
              >
                <div className="bc-title">{o.title}</div>
                <div className="bc-agency">{o.agency || "—"}</div>
                <div className="bc-meta">
                  {value && <span className="bc-value">{value}</span>}
                  <span className={`bc-due ${due.tone}`}>{due.text}</span>
                  <span className="bc-pri" title="Priority score">
                    <span className="pri-dot" style={{ background: priColor(o.priority_score) }} />
                    {priorityName(o.priority_score) ?? "—"}
                  </span>
                </div>
                {(busy || o.decision_overridden) && (
                  <div className="bc-foot">
                    {busy ? (
                      <span className="bc-busy">{busy}</span>
                    ) : (
                      <span className="bc-manual" title="A person set this verdict">
                        Set by hand
                      </span>
                    )}
                  </div>
                )}
              </article>
            );
          })
        )}
        {!q.isPending && fetched.length < total && (
          <button
            className="board-more"
            disabled={q.isFetching}
            onClick={() => setWin({ params, limit: limit + COL_PAGE })}
          >
            {q.isFetching ? "Loading…" : `Show more (${total - fetched.length} left)`}
          </button>
        )}
      </div>
    </section>
  );
}
