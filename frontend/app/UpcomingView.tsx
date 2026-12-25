"use client";

import { useMemo, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { fmtMoney } from "./PipelineBoard";
import PursuitView from "./PursuitView";
import { useToastStore } from "@/lib/stores/toastStore";
import { useUiStore } from "@/lib/stores/uiStore";
import {
  type PursuitSummary,
  type UpcomingContract,
  type UpcomingData,
  dismissUpcoming,
  pursueContract,
  pursuitKeys,
  pursuitsQuery,
  saveUpcomingSettings,
  startUpcomingScan,
  upcomingKey,
  upcomingQuery,
} from "@/lib/upcoming";

type Show = "all" | "fit" | "recompete";
type Tab = "found" | "pursuing";

const fmtDay = (iso?: string | null) => {
  if (!iso) return null;
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
};

/** A moment, on the reader's own calendar day. A bare date-and-time from the server is UTC. */
function fmtStamp(iso: string): string | null {
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime())
    ? null
    : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

function monthsAway(iso?: string | null): string | null {
  if (!iso) return null;
  const days = Math.round((new Date(iso.slice(0, 10)).getTime() - Date.now()) / 86_400_000);
  if (days < 45) return `in ${Math.max(days, 0)} days`;
  return `in ${Math.round(days / 30.4)} months`;
}

function errText(e: unknown, fallback: string): string {
  const r = (e as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
  const d = r?.data?.detail;
  return r?.status && r.status < 500 && typeof d === "string" ? d : fallback;
}

/**
 * Upcoming: contracts held by other firms that end in the next two years, at the agencies this
 * company already sells to. A way to see a bid coming before its notice is posted.
 */
export default function UpcomingView({ isAdmin }: { isAdmin: boolean }) {
  // A pursuit opens over the lists, the same way a contract opens over the Contracts list.
  const openKey = useUiStore((s) => s.openPursuitKey);
  const setOpenKey = useUiStore((s) => s.setOpenPursuitKey);
  const [tab, setTab] = useState<Tab>("found");
  if (openKey) {
    return (
      <PursuitView
        pursuitKey={openKey}
        onBack={() => {
          setOpenKey(null);
          setTab("pursuing");
        }}
      />
    );
  }
  return <Lists isAdmin={isAdmin} tab={tab} setTab={setTab} onOpen={setOpenKey} />;
}

function Lists({
  isAdmin,
  tab,
  setTab,
  onOpen,
}: {
  isAdmin: boolean;
  tab: Tab;
  setTab: (t: Tab) => void;
  onOpen: (key: string) => void;
}) {
  const qc = useQueryClient();
  const push = useToastStore((s) => s.push);
  const q = useQuery(upcomingQuery());
  const [show, setShow] = useState<Show>("all");
  const [editing, setEditing] = useState(false);

  const scan = useMutation({
    mutationFn: startUpcomingScan,
    onSuccess: () => void qc.invalidateQueries({ queryKey: upcomingKey }),
    onError: (e) => push(errText(e, "The scan could not start. Please try again."), "error"),
  });
  // Pursue opens the new pursuit's page straight away: the answer to "can we bid" is there.
  const pursue = useMutation({
    mutationFn: pursueContract,
    onSuccess: (p) => {
      qc.setQueryData(pursuitKeys.one(p.key), p);
      void qc.invalidateQueries({ queryKey: upcomingKey });
      void qc.invalidateQueries({ queryKey: ["actions"] });
      onOpen(p.key);
    },
    onError: (e) => push(errText(e, "Couldn't start that pursuit. Please try again."), "error"),
  });
  const hide = useMutation({
    mutationFn: dismissUpcoming,
    onMutate: (key) => {
      qc.setQueryData<UpcomingData>(upcomingKey, (d) =>
        d ? { ...d, contracts: d.contracts.filter((c) => c.key !== key) } : d,
      );
    },
    onError: () => {
      push("Couldn't hide that contract. Please try again.", "error");
      void qc.invalidateQueries({ queryKey: upcomingKey });
    },
  });

  const data = q.data;
  const running = data?.scan.status === "running" || scan.isPending;
  const rows = useMemo(() => {
    const all = data?.contracts ?? [];
    if (show === "fit") return all.filter((c) => (c.score ?? 0) >= 4);
    if (show === "recompete") return all.filter((c) => c.likely_recompete);
    return all;
  }, [data, show]);
  const strong = (data?.contracts ?? []).filter((c) => (c.score ?? 0) >= 4).length;
  const recompetes = (data?.contracts ?? []).filter((c) => c.likely_recompete).length;

  return (
    <section className="contracts">
      <div className="ct-list">
        <div className="ct-list-head">
          <h1>Upcoming</h1>
          <button className="mini-btn ct-add" disabled={running} onClick={() => scan.mutate()}>
            {running ? "Scanning…" : "Scan now"}
          </button>
        </div>
        <p className="up-lead">
          Contracts held by other companies that end in the next 24 months. Each one is likely to be
          bid again, so you can prepare before the notice is posted.
        </p>

        <div className="up-toptabs" role="tablist">
          <button role="tab" aria-selected={tab === "found"} className={tab === "found" ? "on" : ""} onClick={() => setTab("found")}>
            Found{data ? <span>{data.contracts.length}</span> : null}
          </button>
          <button role="tab" aria-selected={tab === "pursuing"} className={tab === "pursuing" ? "on" : ""} onClick={() => setTab("pursuing")}>
            Pursuing{data?.pursuing ? <span>{data.pursuing}</span> : null}
          </button>
        </div>

        {tab === "pursuing" ? (
          <Pursuing onOpen={onOpen} onFound={() => setTab("found")} />
        ) : q.isPending ? (
          <div className="ct-empty">Loading…</div>
        ) : q.isError || !data ? (
          <div className="ct-empty">
            <div className="ct-empty-t">Couldn&apos;t load this list</div>
            <p>Check your connection and try again.</p>
          </div>
        ) : (
          <>
            <Looking data={data} isAdmin={isAdmin} editing={editing} onEdit={() => setEditing((v) => !v)} />
            {editing && <SettingsForm data={data} onDone={() => setEditing(false)} />}

            {running && (
              <div className="up-banner">
                <b>Scanning.</b> {data.scan.step || "Starting"}. This takes several minutes; you can leave this
                page.
              </div>
            )}
            {!running && data.scan.status === "failed" && data.scan.message && (
              <div className="up-banner warn">{data.scan.message}</div>
            )}
            {!running && data.scan.status === "done" && data.scan.message && (
              <div className="up-banner">{data.scan.message}</div>
            )}

            {data.scan.status === "never" && !running ? (
              <div className="ct-empty">
                <div className="ct-empty-t">Nothing scanned yet</div>
                <p>
                  Press <b>Scan now</b>. Collecct reads your past awards from USAspending, finds contracts
                  ending at the same agencies, and scores each one for fit. It then runs every Monday.
                </p>
              </div>
            ) : (
              <>
                <div className="ct-stats">
                  <Stat label="Contracts ending" value={(data.scan.counts?.found ?? 0).toLocaleString()} />
                  <Stat label="Fit 4 or 5" value={String(strong)} />
                  <Stat label="Likely recompete" value={String(recompetes)} />
                  <Stat label="You hold" value={String(data.ours.length)} />
                </div>

                {data.ours.length > 0 && (
                  <>
                    <h2 className="up-h">Contracts you hold that are ending</h2>
                    <Table rows={data.ours} mine />
                  </>
                )}

                <div className="up-tabs">
                  <h2 className="up-h">Held by others</h2>
                  {(["all", "fit", "recompete"] as Show[]).map((k) => (
                    <button key={k} className={`lib-chip ${show === k ? "on" : ""}`} onClick={() => setShow(k)}>
                      {k === "all" ? "All" : k === "fit" ? "Fit 4 or 5" : "Likely recompete"}
                    </button>
                  ))}
                </div>
                {rows.length === 0 ? (
                  <div className="ct-empty">
                    <div className="ct-empty-t">{running ? "Still scanning" : "Nothing here"}</div>
                    <p>{running ? "Results appear when the scan finishes." : "No contracts match this filter."}</p>
                  </div>
                ) : (
                  <Table
                    rows={rows}
                    onHide={(key) => hide.mutate(key)}
                    onPursue={(key) => pursue.mutate(key)}
                    pursuing={pursue.isPending ? pursue.variables : undefined}
                  />
                )}
              </>
            )}
          </>
        )}
      </div>
    </section>
  );
}

function Looking({
  data,
  isAdmin,
  editing,
  onEdit,
}: {
  data: UpcomingData;
  isAdmin: boolean;
  editing: boolean;
  onEdit: () => void;
}) {
  const p = data.profile;
  if (!p.agencies.length) return null;
  const size = p.size ? `${fmtMoney(p.size.min) ?? "$0"} to ${fmtMoney(p.size.max) ?? "any size"}` : null;
  return (
    <p className="up-looking">
      Looking at <b>{p.agencies.join(", ")}</b>
      {size && (
        <>
          , contracts of <b>{size}</b>
        </>
      )}
      , in your {p.naics.length} NAICS codes. Compared with your {p.past_awards} past awards
      {data.scan.finished_at && <>. Last scan {fmtStamp(data.scan.finished_at)}</>}.
      {isAdmin && (
        <button className="up-edit" onClick={onEdit}>
          {editing ? "Cancel" : "Change"}
        </button>
      )}
    </p>
  );
}

function SettingsForm({ data, onDone }: { data: UpcomingData; onDone: () => void }) {
  const qc = useQueryClient();
  const push = useToastStore((s) => s.push);
  const [agencies, setAgencies] = useState(data.profile.agencies.join(", "));
  const [min, setMin] = useState(String(Math.round(data.profile.size?.min ?? 250000)));
  const [max, setMax] = useState(String(Math.round(data.profile.size?.max ?? 0) || ""));
  const save = useMutation({
    mutationFn: saveUpcomingSettings,
    onSuccess: () => {
      push("Saved. Scan now to use the new settings.", "success");
      void qc.invalidateQueries({ queryKey: upcomingKey });
      onDone();
    },
    onError: (e) => push(errText(e, "Couldn't save. Please try again."), "error"),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate({
      agencies: agencies.split(",").map((a) => a.trim()).filter(Boolean),
      min_value: Number(min) || null,
      max_value: Number(max) || null,
    });
  };
  return (
    <form className="up-form" onSubmit={submit}>
      <label>
        <span>Agencies to watch</span>
        <input value={agencies} onChange={(e) => setAgencies(e.target.value)} />
        <small>
          As USAspending names them, separated by commas, for example Department of the Army. Leave empty to
          use the agencies in your past awards.
        </small>
      </label>
      <div className="up-form-row">
        <label>
          <span>Smallest contract ($)</span>
          <input inputMode="numeric" value={min} onChange={(e) => setMin(e.target.value)} />
        </label>
        <label>
          <span>Largest you can run as prime ($)</span>
          <input inputMode="numeric" value={max} onChange={(e) => setMax(e.target.value)} />
        </label>
      </div>
      <button className="mini-btn" type="submit" disabled={save.isPending}>
        {save.isPending ? "Saving…" : "Save"}
      </button>
    </form>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="ct-stat">
      <div className="ct-stat-k">{label}</div>
      <div className="ct-stat-v">{value}</div>
    </div>
  );
}

/** One line on the vehicle, only when the contract is an order under one. */
function vehicleLine(c: UpcomingContract): { text: string; tone: "ok" | "warn" | "" } | null {
  const v = c.vehicle_info;
  if (!v) return null;
  if (v.held) return { text: "Under a vehicle you hold", tone: "ok" };
  if (v.held === false) return { text: "Under a vehicle you don't hold", tone: "warn" };
  return { text: "Under a vehicle", tone: "" };
}

function Pursuing({ onOpen, onFound }: { onOpen: (key: string) => void; onFound: () => void }) {
  const q = useQuery(pursuitsQuery());
  if (q.isPending) return <div className="ct-empty">Loading…</div>;
  if (q.isError || !q.data) {
    return (
      <div className="ct-empty">
        <div className="ct-empty-t">Couldn&apos;t load your pursuits</div>
        <p>Check your connection and try again.</p>
      </div>
    );
  }
  const { pursuing, stopped } = q.data;
  if (pursuing.length === 0 && stopped.length === 0) {
    return (
      <div className="ct-empty">
        <div className="ct-empty-t">You aren&apos;t pursuing anything yet</div>
        <p>
          Press <b>Pursue</b> on a contract under{" "}
          <button className="up-edit" style={{ marginLeft: 0 }} onClick={onFound}>Found</button>. Collecct then
          checks whether you can bid, lists who to talk to, and puts each step on Today.
        </p>
      </div>
    );
  }
  return (
    <>
      {pursuing.length > 0 && <PursuitTable rows={pursuing} onOpen={onOpen} />}
      {stopped.length > 0 && (
        <details className="up-stopped">
          <summary>Stopped ({stopped.length})</summary>
          <PursuitTable rows={stopped} onOpen={onOpen} stopped />
        </details>
      )}
    </>
  );
}

function PursuitTable({
  rows,
  onOpen,
  stopped,
}: {
  rows: PursuitSummary[];
  onOpen: (key: string) => void;
  stopped?: boolean;
}) {
  const today = new Date().toISOString().slice(0, 10);
  return (
    <table className="opp-table ct-table up-table up-pursuits">
      <thead>
        <tr>
          <th className="c-title">Contract</th>
          <th className="c-office">Office</th>
          <th className="c-held">Held by</th>
          <th className="c-ends">Ends</th>
          <th>{stopped ? "Status" : "Next step"}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr
            key={r.key}
            className="opp-row up-row"
            tabIndex={0}
            onClick={() => onOpen(r.key)}
            onKeyDown={(e) => {
              if (e.key === "Enter") onOpen(r.key);
            }}
          >
            <td className="col-title">
              <div className="ot-title">{r.title}</div>
              <div className="ot-sub">
                {r.award_id}
                {r.role && <> · bidding as {r.role === "prime" ? "prime" : "a subcontractor"}</>}
              </div>
            </td>
            <td className="col-agency">
              <div>{r.office || "Office not on record"}</div>
              <div className="ot-sub">{r.sub_agency}</div>
            </td>
            <td>{r.recipient || "Not on record"}</td>
            <td>
              <div>{fmtDay(r.end_date) ?? "Not on record"}</div>
              {/* The server's count, so the list and the pursuit's own page never differ by a day. */}
              <div className="ot-sub">
                {r.days_left == null
                  ? null
                  : r.days_left < 0
                    ? "ended"
                    : r.days_left < 45
                      ? `in ${r.days_left} days`
                      : `in ${Math.round(r.days_left / 30.4)} months`}
              </div>
            </td>
            <td className="up-why">
              {stopped ? (
                <span className="ot-sub">Stopped. Open it to pursue again.</span>
              ) : r.linked_opportunity_id ? (
                <div className="up-flag">The re-bid is in your Pipeline.</div>
              ) : (
                <>
                  {r.notices > 0 && (
                    <div className="up-flag">
                      {r.notices} {r.notices === 1 ? "notice" : "notices"} from this office to check.
                    </div>
                  )}
                  {r.next ? (
                    <>
                      <div>{r.next.title}</div>
                      <div className="ot-sub">
                        {r.next.due_on <= today ? "Now" : `From ${fmtDay(r.next.due_on)}`}
                      </div>
                    </>
                  ) : (
                    <span className="ot-sub">Every step is done.</span>
                  )}
                </>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Table({
  rows,
  mine,
  onHide,
  onPursue,
  pursuing,
}: {
  rows: UpcomingContract[];
  mine?: boolean;
  onHide?: (key: string) => void;
  onPursue?: (key: string) => void;
  /** The contract whose pursuit is being created right now. */
  pursuing?: string;
}) {
  return (
    <table className="opp-table ct-table up-table">
      <thead>
        <tr>
          <th className="c-title">Contract</th>
          <th className="c-office">Office</th>
          {!mine && <th className="c-held">Held by</th>}
          <th className="num">Paid so far</th>
          <th className="c-ends">Ends</th>
          {!mine && <th className="c-fit">Fit</th>}
          <th>{mine ? "Note" : "Why"}</th>
          {onHide && <th className="c-hide" aria-label="Hide" />}
        </tr>
      </thead>
      <tbody>
        {rows.map((c) => (
          <tr key={c.key} className="opp-row up-row">
            <td className="col-title">
              <div className="ot-title">{c.title || c.description || "No description on record"}</div>
              <div className="ot-sub">
                {c.url ? (
                  <a href={c.url} target="_blank" rel="noreferrer">
                    {c.award_id}
                  </a>
                ) : (
                  c.award_id
                )}
                {c.naics && <> · NAICS {c.naics}</>}
                {c.set_aside && <> · {c.set_aside}</>}
              </div>
              {!mine && vehicleLine(c) && (
                <div className={`up-vehicle ${vehicleLine(c)!.tone}`}>{vehicleLine(c)!.text}</div>
              )}
            </td>
            <td className="col-agency">
              <div>{c.office || "Office not on record"}</div>
              <div className="ot-sub">{c.sub_agency}</div>
            </td>
            {!mine && <td>{c.recipient_name || c.recipient || "Not on record"}</td>}
            <td className="num">{fmtMoney(c.obligated) ?? "—"}</td>
            <td>
              <div>{fmtDay(c.end_date) ?? "Not on record"}</div>
              <div className="ot-sub">{monthsAway(c.end_date)}</div>
            </td>
            {!mine && (
              <td>
                {c.score ? (
                  <span className={`up-fit f${c.score}`}>{c.score}/5</span>
                ) : (
                  <span className="ot-sub">Not scored</span>
                )}
              </td>
            )}
            <td className="up-why">
              {c.likely_recompete && (
                <div className="up-flag">
                  Likely recompete: this office also has an open {c.signals?.[0]?.type?.toLowerCase() ?? "notice"}
                  {c.signals && c.signals.length > 1 ? ` and ${c.signals.length - 1} more` : ""}.
                </div>
              )}
              <div>{c.why}</div>
              {c.missing && <div className="ot-sub">To check: {c.missing}</div>}
            </td>
            {onHide && (
              <td className="up-acts">
                {onPursue && (
                  <button className="act-btn" disabled={!!pursuing} onClick={() => onPursue(c.key)}>
                    {pursuing === c.key ? "Starting…" : "Pursue"}
                  </button>
                )}
                <button className="up-hide" title="Hide this contract" onClick={() => onHide(c.key)}>
                  Hide
                </button>
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
