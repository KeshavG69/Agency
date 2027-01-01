"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { isPlacing, type ProposalRequirements, type RequirementItem } from "@/lib/data";
import { fetchPriceQuote, placePrice, priceiqQuery, priceWithPriceIQ, type PriceIQQuote } from "@/lib/priceiq";
import { useToastStore } from "@/lib/stores/toastStore";

/**
 * A pricing line's own action: price this bid in the organisation's connected PriceIQ account.
 * Its own click, never part of building the package, because PriceIQ may charge for it: the
 * person sees what it will cost and confirms. What comes back is a draft to review in PriceIQ.
 */
const usd = (n: number | null | undefined) =>
  n == null ? "–" : n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });

function errText(e: unknown, fallback: string): string {
  const r = (e as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
  const d = r?.data?.detail;
  return r?.status && r.status < 500 && typeof d === "string" ? d : fallback;
}

export default function PriceWithPriceIQ({
  oppId,
  item,
  onRow,
}: {
  oppId: string;
  item: RequirementItem;
  onRow: (r: ProposalRequirements) => void;
}) {
  const toast = useToastStore((s) => s.push);
  const conn = useQuery(priceiqQuery()).data;
  const [quote, setQuote] = useState<PriceIQQuote | null>(null);
  const ask = useMutation({
    mutationFn: () => fetchPriceQuote(oppId),
    onSuccess: setQuote,
    onError: (e) => toast(errText(e, "Couldn't reach PriceIQ. Try again in a minute.")),
  });
  const start = useMutation({
    mutationFn: () => priceWithPriceIQ(oppId, item.id),
    onSuccess: (r) => {
      setQuote(null);
      onRow(r);
    },
    onError: (e) => {
      setQuote(null);
      toast(errText(e, "Couldn't start pricing. Try again in a minute."));
    },
  });

  const place = useMutation({
    mutationFn: () => placePrice(oppId, item.id),
    onSuccess: onRow,
    onError: (e) => toast(errText(e, "Couldn't start that. Try again in a minute.")),
  });

  const p = item.pricing;
  const placing = isPlacing(p);
  const running = p?.status === "queued" || p?.status === "pricing";
  if (item.pricing_hidden) {
    return (
      <div className="req-package">
        <span>
          {p?.status === "priced" ? <b>Draft price: {usd(p.total)}. </b> : running ? "This bid is being priced. " : ""}
          The price breakdown and the price files are limited to the people your admin has named.
        </span>
      </div>
    );
  }
  if (!conn?.available) return null;

  return (
    <div className="req-package">
      <span>
        {running ? (
          <>
            <span className="spin" /> PriceIQ is pricing this bid{p?.stage ? `: ${p.stage}` : "…"} This usually takes a
            few minutes. You can leave this page.
          </>
        ) : p?.status === "priced" ? (
          <>
            <b>Draft price from PriceIQ: {usd(p.total)}</b>
            {p.periods?.length ? ` (${p.periods.map((y) => `${y.label} ${usd(y.total)}`).join(", ")})` : ""}.{" "}
            {p.positions ? `${p.positions} positions. ` : ""}
            {p.estimated_staffing
              ? `PriceIQ estimated ${p.estimated_staffing} of them, because the solicitation did not name them. `
              : ""}
            Review the staffing and rates in PriceIQ before you use it.
            {p.file_note ? ` ${p.file_note}` : " The workbook is in this bid's Response folder."}
            {placing ? (
              <>
                {" "}
                <span className="spin" /> Putting the price where the government asked for it…
              </>
            ) : p.placed?.files?.length ? (
              ` The price is also in the government's own file (${p.placed.files.join(", ")}), which is what gets sent. ${p.placed.how ?? ""}`
            ) : p.placed?.error ? (
              ` ${p.placed.error}`
            ) : p.placed ? (
              ` The government supplied no file of its own for the price, so PriceIQ's workbook is the price file. ${p.placed.how ?? ""}`
            ) : (
              ""
            )}
            {p.subcontractors?.length
              ? ` Each subcontractor has its own sheet (${p.subcontractors.join(", ")}): the price is still all yours until you move their share of the work to them in PriceIQ.`
              : p.subcontractors_missed
                ? " This bid's subcontractors are not in the price yet: add them in PriceIQ."
                : ""}
          </>
        ) : p?.status === "failed" ? (
          p.error ?? "Couldn't price this bid."
        ) : conn.connected ? (
          "Price this bid in your PriceIQ account. PriceIQ works out the staffing and the price from the solicitation."
        ) : (
          conn.reconnect
            ? "PriceIQ needs connecting again in Organisation settings before this bid can be priced there."
            : "Connect PriceIQ in Organisation settings to price this bid there."
        )}
        {p?.status === "priced" && (p.placed?.gaps?.length ?? 0) > 0 && (
          <ul className="req-gaps">
            {p.placed!.gaps!.map((g, i) => (
              <li key={i}>{g}</li>
            ))}
          </ul>
        )}
      </span>
      {!running && conn.connected && (
        <div className="req-row-actions">
          {p?.status === "priced" && p.review_url && (
            <a className="mini-btn" href={p.review_url} target="_blank" rel="noreferrer">
              Review in PriceIQ ↗
            </a>
          )}
          {p?.status === "priced" && (
            <button className="mini-btn" disabled={placing || place.isPending} onClick={() => place.mutate()}
                    title="Puts this price in the file the government wants it in. Nothing is priced again and PriceIQ charges nothing.">
              {placing || place.isPending ? "Filling…" : p.placed?.files?.length ? "Fill their file again" : "Fill the government's file"}
            </button>
          )}
          <button className={p?.status === "priced" ? "mini-btn" : "btn primary"} disabled={ask.isPending} onClick={() => ask.mutate()}>
            {ask.isPending ? "Checking…" : p?.status === "priced" ? "Price again" : p?.status === "failed" ? "Try again" : "Price with PriceIQ"}
          </button>
        </div>
      )}

      {quote && (
        <div className="preview-overlay" onClick={() => setQuote(null)}>
          <div className="assign-modal" role="dialog" aria-modal="true" aria-label="Price with PriceIQ" onClick={(e) => e.stopPropagation()}>
            <div className="am-head">
              <div style={{ minWidth: 0 }}>
                <div className="am-title">Price with PriceIQ</div>
                <div className="am-sub">{conn.organization_name || "Your PriceIQ organisation"}</div>
              </div>
              <button className="preview-btn" onClick={() => setQuote(null)} aria-label="Close">
                ✕
              </button>
            </div>
            <div className="am-body">
              <div className="am-hint">
                {!quote.can_price
                  ? "This PriceIQ organisation has used its free proposal and has no payment method. Add a card in PriceIQ's billing settings, then try again."
                  : quote.free
                    ? "This one is free: it uses your PriceIQ organisation's free proposal."
                    : quote.price_usd != null
                      ? `PriceIQ will charge your organisation's saved card ${usd(quote.price_usd)} for this proposal${
                          quote.advanced_usd && quote.basic_usd != null
                            ? `: ${usd(quote.basic_usd)} for the price and ${usd(quote.advanced_usd)} for the advanced analysis that includes the Excel workbook`
                            : ""
                        }.`
                      : "PriceIQ will charge your organisation's saved card its standard fee for this proposal."}{" "}
                {quote.can_price &&
                  (quote.files_chosen && quote.files?.length
                    ? `Collecct will send PriceIQ the ${quote.files.length === 1 ? "file that defines" : `${quote.files.length} files that define`} the work to price: ${quote.files.join(", ")}. It chose ${quote.files.length === 1 ? "it" : "them"} when the package was built. The price that comes back is a draft to review.`
                    : "Collecct sends the solicitation text it has read for this bid to PriceIQ. The price that comes back is a draft to review.")}
                {quote.can_price && p?.status === "priced" && " Pricing again creates a new proposal in PriceIQ."}
              </div>
            </div>
            <div className="am-foot">
              <button className="btn" onClick={() => setQuote(null)}>
                Not now
              </button>
              {quote.can_price && (
                <button className="btn primary" disabled={start.isPending} onClick={() => start.mutate()}>
                  {start.isPending ? "Starting…" : quote.free ? "Price it" : "Confirm and price"}
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
