"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { buildMarket, type MarketAward, type MarketPoint, type Opportunity } from "@/lib/data";
import { marketQuery, queryKeys } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";

/**
 * Who the company is up against on this bid, and how it wins. The Summary says whether to bid;
 * this says who holds the work now, who else will bid, what the agency paid before, what the
 * customer cares about and what to stress. Every company, amount and date comes from a public
 * contract record (USAspending) the server read; what has no record behind it says so.
 */
const usd = (n?: number | null) =>
  n == null ? "–" : n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const day = (iso?: string | null) => {
  const d = iso ? new Date(`${iso.slice(0, 10)}T00:00:00`) : null;
  return d && !Number.isNaN(d.getTime())
    ? d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })
    : "–";
};

function Award({ a }: { a: MarketAward }) {
  const bits = [
    a.offers != null ? `${a.offers} ${a.offers === 1 ? "offer" : "offers"} received` : null,
    a.set_aside && !/^no set aside/i.test(a.set_aside) ? a.set_aside.toLowerCase() : null,
    a.ceiling && a.ceiling > (a.obligated ?? 0) ? `up to ${usd(a.ceiling)} with options` : null,
  ].filter(Boolean);
  return (
    <li className="mkt-award">
      <span className="mkt-award-id">
        {a.url ? <a href={a.url} target="_blank" rel="noreferrer">{a.award_id ?? "Contract"} ↗</a> : a.award_id}
      </span>
      <span className="mkt-money">{usd(a.obligated)}</span>
      <span className="req-muted">
        {day(a.start_date)} to {day(a.end_date)}
        {a.description ? ` · ${a.description}` : ""}
        {bits.length ? ` · ${bits.join(" · ")}` : ""}
      </span>
    </li>
  );
}

function Points({ rows }: { rows: MarketPoint[] }) {
  return (
    <ul className="mkt-points">
      {rows.map((p, i) => (
        <li key={i}>
          {p.text}{" "}
          {p.url ? (
            <a className="mkt-src" href={p.url} target="_blank" rel="noreferrer">Source ↗</a>
          ) : !p.verified ? (
            <span className="req-flag req-flag-inline">Not confirmed</span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export default function MarketTab({ opp }: { opp: Opportunity }) {
  const toast = useToastStore((s) => s.push);
  const qc = useQueryClient();
  const q = useQuery(marketQuery(opp.id));
  const build = useMutation({
    mutationFn: () => buildMarket(opp.id),
    onSuccess: (m) => qc.setQueryData(queryKeys.market(opp.id), m),
    onError: (e: unknown) => {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? "Couldn't start the research. Try again.");
    },
  });

  if (q.isLoading) return <p className="req-muted">Loading…</p>;
  const m = q.data;
  const building = m?.status === "building" || build.isPending;

  if (!m?.summary) {
    return (
      <div className="req-empty">
        {building ? (
          <p className="req-muted">
            <span className="spin" /> Looking up who holds this work, who else bids for it and what the agency paid.
            This takes a minute or two…
          </p>
        ) : (
          <>
            <p className="req-muted">
              {m?.status === "failed" && m.error
                ? m.error
                : "See who holds this work now, who else is likely to bid, what the agency paid before and how to win."}
            </p>
            <button className="mini-btn" onClick={() => build.mutate()}>
              {m?.status === "failed" ? "Try again" : "Research the market"}
            </button>
          </>
        )}
      </div>
    );
  }

  const h = m.holder;
  const a = h?.award;
  const held =
    h?.status === "found" ? "Held now by" : h?.status === "likely" ? "Probably held now by" : null;
  return (
    <div className="mkt">
      <div className="req-head">
        <p className="mkt-summary">{m.summary}</p>
        <div className="req-head-actions">
          {building ? (
            <span className="req-muted"><span className="spin" /> Researching again…</span>
          ) : (
            <button className="mini-btn" onClick={() => build.mutate()}
              title="Looks the contract records and the web up again. Your documents are not rewritten.">
              Research again
            </button>
          )}
        </div>
      </div>
      {m.status === "failed" && m.error && <p className="req-warn">{m.error} This is the last result.</p>}

      <section className="cap-area">
        <h3 className="cap-area-name">Who has this work now</h3>
        {a && held ? (
          <>
            <p className="mkt-line">
              {held} <b>{a.recipient}</b>
              {h?.ours ? " (your company)" : ""}
              {a.end_date ? `, until ${day(a.end_date)}` : ""}.
            </p>
            <ul className="mkt-awards"><Award a={a} /></ul>
          </>
        ) : (
          <p className="mkt-line">
            <b>{h?.status === "none" ? "Nobody: this is new work." : "No earlier contract was found."}</b>
          </p>
        )}
        {h?.why && <p className="req-muted">{h.why}</p>}
      </section>

      <section className="cap-area">
        <h3 className="cap-area-name">Who else is likely to bid</h3>
        {(m.competitors ?? []).length === 0 ? (
          <p className="req-muted">No likely bidders were found in the contract records.</p>
        ) : (
          <ul className="mkt-rivals">
            {m.competitors!.map((c) => (
              <li key={c.name}>
                <div className="mkt-rival-head">
                  <b>{c.name}</b>
                  {c.holder && <span className="mkt-tag">Has the work now</span>}
                  {!c.verified && <span className="req-flag">Not confirmed</span>}
                  {c.verified && !c.awards.length && c.url && (
                    <a className="mkt-src" href={c.url} target="_blank" rel="noreferrer">From the web ↗</a>
                  )}
                </div>
                {c.why && <p className="mkt-line">{c.why}</p>}
                {(c.strength || c.weakness) && (
                  <dl className="mkt-sw">
                    {c.strength && (<><dt>Leans on</dt><dd>{c.strength}</dd></>)}
                    {c.weakness && (<><dt>Can be beaten on</dt><dd>{c.weakness}</dd></>)}
                  </dl>
                )}
                {c.awards.length > 0 && (
                  <ul className="mkt-awards">{c.awards.map((x) => <Award key={x.key} a={x} />)}</ul>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="cap-area">
        <h3 className="cap-area-name">What the agency paid for work like this</h3>
        {m.price ? (
          <>
            <div className="mkt-range">
              <div><span>Lowest</span><b>{usd(m.price.low)}</b></div>
              <div><span>Typical</span><b>{usd(m.price.median)}</b></div>
              <div><span>Highest</span><b>{usd(m.price.high)}</b></div>
            </div>
            <p className="req-muted">
              From {m.price.count} comparable contracts{m.agency ? ` at ${m.agency}` : ""}: what has been paid on
              each so far, not its ceiling. This is not your price.
            </p>
          </>
        ) : (
          <p className="req-muted">
            {(m.comparable ?? []).length
              ? "Too few comparable contracts to give a range."
              : "No comparable contracts were found, so there is no range to show."}
          </p>
        )}
        {(m.comparable ?? []).length > 0 && !m.price && (
          <ul className="mkt-awards">{m.comparable!.map((x) => <Award key={x.key} a={x} />)}</ul>
        )}
      </section>

      {(m.customer ?? []).length > 0 && (
        <section className="cap-area">
          <h3 className="cap-area-name">What this customer cares about</h3>
          <Points rows={m.customer!} />
        </section>
      )}

      {(m.win ?? []).length > 0 && (
        <section className="cap-area">
          <h3 className="cap-area-name">How to win</h3>
          <Points rows={m.win!} />
        </section>
      )}

      <p className="req-muted mkt-foot">
        Companies, amounts and dates are read from public contract records
        {m.awards_looked_at ? ` (${m.awards_looked_at} looked at)` : ""}. {m.note ? `${m.note} ` : ""}
        The plan for this bid uses this to decide what to stress. Your documents never name another company.
        {m.built_at ? ` Researched ${day(m.built_at)}.` : ""}
      </p>
    </div>
  );
}
