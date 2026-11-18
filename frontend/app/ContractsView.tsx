"use client";

import { useMemo, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import RecordLayout, { RailCard, RailRow } from "./RecordLayout";
import { fmtMoney } from "./PipelineBoard";
import { useUiStore } from "@/lib/stores/uiStore";
import { useToastStore } from "@/lib/stores/toastStore";
import {
  type Contract,
  type ContractFields,
  type Deliverable,
  type Frequency,
  type NewDeliverableInput,
  type Submission,
  type SubmissionStatus,
  NEXT_STEP,
  STATUS_LABEL,
  addDeliverable,
  contractKeys,
  contractQuery,
  contractsQuery,
  createContract,
  daysUntil,
  deleteDeliverable,
  deliverableHealth,
  isDone,
  isWaiting,
  nextDue,
  readContract,
  resolveSuggestion,
  recompeteDate,
  roleLabel,
  scheduleText,
  setSubmissionStatus,
  updateContract,
} from "@/lib/contracts";

type Section = "overview" | "deliverables" | "documents";

const fmtDay = (iso?: string | null) => {
  if (!iso) return null;
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
};

function dueText(iso: string): { text: string; tone: "danger" | "warn" | "muted" | undefined } {
  const n = daysUntil(iso);
  if (n < 0) return { text: `${-n} day${n === -1 ? "" : "s"} overdue`, tone: "danger" };
  if (n === 0) return { text: "Due today", tone: "danger" };
  if (n <= 7) return { text: `Due in ${n} day${n === 1 ? "" : "s"}`, tone: "warn" };
  return { text: `Due ${fmtDay(iso)}`, tone: undefined };
}

/** Customer-facing text for a failed request: the server's own sentence on a 4xx, else ours. */
function errText(e: unknown, fallback: string): string {
  const r = (e as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
  const d = r?.data?.detail;
  return r?.status && r.status < 500 && typeof d === "string" ? d : fallback;
}

/**
 * Write a contract the server just returned into the cache: the open contract, the list
 * and the per-bid lookup all show the same record, so every mutation answers with the whole
 * contract and this puts it everywhere at once.
 */
function useContractWrite() {
  const qc = useQueryClient();
  return (c: Contract) => {
    qc.setQueryData(contractKeys.one(c.id), c);
    qc.setQueryData<Contract[]>(contractKeys.list, (list) =>
      list ? (list.some((x) => x.id === c.id) ? list.map((x) => (x.id === c.id ? c : x)) : [c, ...list]) : list,
    );
    if (c.opportunity_id) qc.setQueryData(contractKeys.forOpportunity(c.opportunity_id), c);
  };
}

/** Contracts — the work after a win. The open contract lives in the UI store so a won bid's
 *  page can send you straight to it. */
export default function ContractsView() {
  const openId = useUiStore((s) => s.openContractId);
  const setOpenId = useUiStore((s) => s.setOpenContractId);
  return openId ? (
    <ContractPage id={openId} onBack={() => setOpenId(null)} />
  ) : (
    <ContractList onOpen={setOpenId} />
  );
}

// ---- list ----------------------------------------------------------------------------

function ContractList({ onOpen }: { onOpen: (id: string) => void }) {
  const q = useQuery(contractsQuery());
  const contracts = useMemo(() => q.data ?? [], [q.data]);
  const [adding, setAdding] = useState(false);

  const totals = useMemo(() => {
    const all = contracts.flatMap((c) => c.deliverables);
    return { value: contracts.reduce((s, c) => s + (c.value?.current ?? 0), 0), ...deliverableHealth(all) };
  }, [contracts]);

  return (
    <section className="contracts">
      <div className="ct-list">
        <div className="ct-list-head">
          <h1>Contracts</h1>
          <span className="ct-count">{contracts.length}</span>
          <button className="mini-btn ct-add" onClick={() => setAdding((v) => !v)}>
            {adding ? "Cancel" : "+ Add contract"}
          </button>
        </div>

        {adding && (
          <ContractForm
            mode="create"
            onDone={(c) => {
              setAdding(false);
              if (c) onOpen(c.id);
            }}
          />
        )}

        {q.isPending ? (
          <div className="ct-empty">Loading contracts…</div>
        ) : q.isError ? (
          <div className="ct-empty">
            <div className="ct-empty-t">Couldn&apos;t load contracts</div>
            <p>Check your connection and try again.</p>
          </div>
        ) : contracts.length === 0 ? (
          <div className="ct-empty">
            <div className="ct-empty-t">No contracts yet</div>
            <p>
              Mark a bid <b>Won</b> on its page and its contract appears here, using the bid&apos;s
              SharePoint folder. For a contract you already hold, use <b>+ Add contract</b>.
            </p>
          </div>
        ) : (
          <>
            <div className="ct-stats">
              <Stat label="Current value" value={fmtMoney(totals.value) ?? "—"} />
              <Stat label="Due in 30 days" value={String(totals.due30)} />
              <Stat label="Overdue" value={String(totals.overdue)} tone={totals.overdue ? "danger" : undefined} />
              <Stat label="Waiting on government" value={String(totals.waiting)} />
            </div>
            <table className="opp-table ct-table">
              <thead>
                <tr>
                  <th>Contract</th>
                  <th>Agency</th>
                  <th>Role</th>
                  <th className="num">Value</th>
                  <th>Ends</th>
                  <th>Next deliverable</th>
                </tr>
              </thead>
              <tbody>
                {contracts.map((c) => {
                  const next = c.deliverables
                    .map((d) => ({ d, s: nextDue(d) }))
                    .filter((x): x is { d: Deliverable; s: Submission } => !!x.s)
                    .sort((a, b) => a.s.due.localeCompare(b.s.due))[0];
                  const nd = next ? dueText(next.s.due) : null;
                  const role = roleLabel(c.role);
                  return (
                    <tr
                      key={c.id}
                      className="opp-row"
                      tabIndex={0}
                      onClick={() => onOpen(c.id)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          onOpen(c.id);
                        }
                      }}
                    >
                      <td className="col-title">
                        <div className="ot-title">{c.title}</div>
                        <div className="ot-sub">{c.number || "No contract number yet"}</div>
                      </td>
                      <td className="col-agency">{c.agency || "—"}</td>
                      <td>{role ? <span className={`ct-role ${c.role === "prime" ? "prime" : ""}`}>{role}</span> : "—"}</td>
                      <td className="num">{fmtMoney(c.value?.current) ?? "—"}</td>
                      <td>{fmtDay(c.pop?.end) ?? "—"}</td>
                      <td>
                        {next && nd ? (
                          <div>
                            <div className="ct-next">{next.d.title}</div>
                            <div className={`ct-next-due ${nd.tone ? `tone-${nd.tone}` : ""}`}>{nd.text}</div>
                          </div>
                        ) : (
                          <span className="ct-none">
                            {c.deliverables.length ? "Nothing owed" : "No deliverables yet"}
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </>
        )}
      </div>
    </section>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: "danger" }) {
  return (
    <div className="ct-stat">
      <div className="ct-stat-k">{label}</div>
      <div className={`ct-stat-v ${tone ? `tone-${tone}` : ""}`}>{value}</div>
    </div>
  );
}

// ---- contract page -------------------------------------------------------------------

function ContractPage({ id, onBack }: { id: string; onBack: () => void }) {
  const q = useQuery(contractQuery(id));
  const [section, setSection] = useState<Section>("overview");
  const [editing, setEditing] = useState(false);

  if (q.isPending) {
    return (
      <section className="contracts">
        <div className="ct-list">
          <button className="ct-back" onClick={onBack}>← Contracts</button>
          <div className="ct-empty">Loading…</div>
        </div>
      </section>
    );
  }
  if (q.isError || !q.data) {
    return (
      <section className="contracts">
        <div className="ct-list">
          <button className="ct-back" onClick={onBack}>← Contracts</button>
          <div className="ct-empty">
            <div className="ct-empty-t">This contract isn&apos;t available</div>
            <p>It may have been removed, or it&apos;s assigned to other people.</p>
          </div>
        </div>
      </section>
    );
  }

  const c = q.data;
  const health = deliverableHealth(c.deliverables);
  const owed = health.due30 + health.overdue;
  const daysLeft = c.pop?.end ? daysUntil(c.pop.end) : null;
  const recompete = recompeteDate(c);
  const role = roleLabel(c.role);
  const folderUrl = c.sharepoint_folder?.web_url ?? null;
  // A contract made from a won bid starts with only what the bid knew.
  const missing = [!c.number && "contract number", !c.pop?.end && "end date", !c.role && "prime / sub"].filter(
    Boolean,
  ) as string[];

  return (
    <section className="contracts">
      <div className="ct-page">
        <RecordLayout<Section>
          active={section}
          onSelect={(s) => {
            setSection(s);
            setEditing(false);
          }}
          sections={[
            { key: "overview", label: "Overview" },
            { key: "deliverables", label: "Deliverables", count: owed || undefined },
            { key: "documents", label: "Documents" },
          ]}
          header={
            <div className="detail-head record-head ct-head">
              <button className="ct-back" onClick={onBack}>
                ← Contracts
              </button>
              <div className="dh-top" style={{ paddingRight: 0 }}>
                <div>
                  <h1>{c.title}</h1>
                  <div className="dh-sub">
                    {/* Separators only BETWEEN the parts that exist — a sparse contract (no
                        agency yet) must not open with a stray dot. */}
                    {[
                      c.agency && <span key="a">{c.agency}</span>,
                      c.number && <span key="n" className="sol">{c.number}</span>,
                      role && (
                        <span key="r" className={`ct-role ${c.role === "prime" ? "prime" : ""}`}>
                          {role}
                        </span>
                      ),
                    ]
                      .filter(Boolean)
                      .flatMap((el, i) => (i ? [<span key={`s${i}`} className="sep">·</span>, el] : [el]))}
                  </div>
                </div>
                <div className="verdict-card">
                  <div className="vp">{fmtMoney(c.value?.current) ?? "—"}</div>
                  <div className="vl">Current value</div>
                </div>
              </div>
            </div>
          }
          rail={
            <>
              <RailCard title="Status">
                <RailRow
                  label="Contract"
                  value={daysLeft == null ? "Dates not set" : daysLeft < 0 ? "Ended" : "Active"}
                  tone={daysLeft == null || daysLeft < 0 ? "muted" : undefined}
                />
                <RailRow label="Ends" value={fmtDay(c.pop?.end)} />
                <RailRow label="" value={daysLeft != null && daysLeft >= 0 ? `${daysLeft} days left` : undefined} tone="muted" />
                <RailRow label="Overdue" value={health.overdue ? String(health.overdue) : undefined} tone="danger" />
                <RailRow label="Due in 30 days" value={health.due30 ? String(health.due30) : undefined} tone="warn" />
              </RailCard>
              <RailCard title="Points of contact">
                {(c.contacts ?? []).map((p) => (
                  <RailRow key={`${p.side}-${p.role}`} label={p.role} value={p.name || "Not assigned"} tone={p.name ? undefined : "muted"} />
                ))}
              </RailCard>
              <RailCard title="SharePoint folder">
                {folderUrl ? (
                  <>
                    <a className="rc-link" href={folderUrl} target="_blank" rel="noreferrer">
                      {c.sharepoint_folder?.name ?? "Open folder"} ↗
                    </a>
                    {c.opportunity_id && <div className="rc-note">The same folder the bid used.</div>}
                  </>
                ) : (
                  <div className="rc-note" style={{ marginTop: 0 }}>
                    No folder linked yet. A won bid&apos;s folder appears here once it&apos;s created.
                  </div>
                )}
              </RailCard>
              <RailCard title="Recompete">
                {recompete ? (
                  daysUntil(recompete) <= 0 ? (
                    <>
                      <RailRow label="Window" value="Open now" tone="warn" />
                      <div className="rc-note">
                        It opened around {fmtDay(recompete)}, 16 months before the last possible end date.
                      </div>
                    </>
                  ) : (
                    <>
                      <RailRow label="Opens around" value={fmtDay(recompete)} />
                      <div className="rc-note">16 months before the last possible end date.</div>
                    </>
                  )
                ) : (
                  <div className="rc-note" style={{ marginTop: 0 }}>Add the end date to see this.</div>
                )}
              </RailCard>
            </>
          }
        >
          {section === "overview" &&
            (editing ? (
              <ContractForm mode="edit" contract={c} onDone={() => setEditing(false)} />
            ) : (
              <OverviewSection c={c} missing={missing} onEdit={() => setEditing(true)} />
            ))}
          {section === "deliverables" && <DeliverablesSection c={c} />}
          {section === "documents" && <DocumentsSection c={c} />}
        </RecordLayout>
      </div>
    </section>
  );
}

function OverviewSection({ c, missing, onEdit }: { c: Contract; missing: string[]; onEdit: () => void }) {
  const start = c.pop?.start;
  const end = c.pop?.end;
  let pct: number | null = null;
  if (start && end) {
    const total = daysUntil(end, parseDay(start)) || 1;
    const gone = Math.min(Math.max(-daysUntil(start), 0), total);
    pct = Math.round((gone / total) * 100);
  }
  const values = (
    [
      ["Obligated", c.value?.obligated],
      ["Current", c.value?.current],
      ["Ceiling", c.value?.ceiling],
    ] as [string, number | null | undefined][]
  ).filter(([, v]) => v != null && v > 0) as [string, number][];
  const scale = Math.max(...values.map(([, v]) => v), 1);

  return (
    <>
      {missing.length > 0 && (
        <div className="ct-fill">
          <span>
            Still to fill in: <b>{missing.join(", ")}</b>.
          </span>
          <button className="mini-btn" onClick={onEdit}>
            Fill in
          </button>
        </div>
      )}
      <div className="sec-title first">
        Award details
        <button className="ct-edit" onClick={onEdit}>
          Edit
        </button>
      </div>
      <div className="kv-grid">
        {(
          [
            ["Contract number", c.number, true],
            ["Agency", c.agency],
            ["Prime / sub", roleLabel(c.role)],
            ["Contract type", c.contract_type],
            ["NAICS", c.naics, true],
            ["Came from", c.created_from === "won" ? "A won bid" : "Added by hand"],
          ] as [string, string | null | undefined, boolean?][]
        ).map(([k, v, mono]) => (
          <div className="kv" key={k}>
            <div className="k">{k}</div>
            <div className={`v ${mono && v ? "mono" : ""} ${v ? "" : "unset"}`}>{v || "Not set"}</div>
          </div>
        ))}
      </div>

      <div className="sec-title">Value</div>
      {values.length === 0 ? (
        <div className="ct-unset">No values yet.</div>
      ) : (
        <div className="ct-value">
          {values.map(([k, v]) => (
            <div className="ct-value-row" key={k}>
              <span className="ct-value-k">{k}</span>
              <span className="ct-bar">
                <span style={{ width: `${Math.round((v / scale) * 100)}%` }} />
              </span>
              <span className="ct-value-v">{fmtMoney(v)}</span>
            </div>
          ))}
        </div>
      )}

      <div className="sec-title">Period of performance</div>
      {pct == null ? (
        <div className="ct-unset">
          {start || end
            ? `${start ? `Starts ${fmtDay(start)}` : "Start not set"} · ${end ? `ends ${fmtDay(end)}` : "end not set"}`
            : "No dates yet."}
        </div>
      ) : (
        <div className="ct-pop">
          <div className="ct-pop-bar" aria-label={`${pct}% of the period elapsed`}>
            <span style={{ width: `${pct}%` }} />
          </div>
          <div className="ct-pop-dates">
            <span>{daysUntil(start!) > 0 ? "Starts" : "Started"} {fmtDay(start)}</span>
            <span>{pct}% elapsed</span>
            <span>Ends {fmtDay(end)}</span>
          </div>
          {c.pop?.potential_end && (
            <div className="rc-note">With every option exercised it runs to {fmtDay(c.pop.potential_end)}.</div>
          )}
        </div>
      )}
    </>
  );
}

const parseDay = (iso: string) => {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
};

function DocumentsSection({ c }: { c: Contract }) {
  const url = c.sharepoint_folder?.web_url;
  return (
    <>
      <div className="sec-title first">Documents</div>
      <div className="ct-empty">
        <div className="ct-empty-t">Files stay in SharePoint</div>
        <p>
          The award, PWS, modifications and every delivered report live in the contract&apos;s folder.{" "}
          {url ? (
            <a className="rc-link" href={url} target="_blank" rel="noreferrer">
              Open {c.sharepoint_folder?.name ?? "the folder"} ↗
            </a>
          ) : (
            "No folder is linked yet."
          )}
        </p>
      </div>
    </>
  );
}

// ---- create / edit form --------------------------------------------------------------

const numOrNull = (s: string) => {
  const n = Number(s.replace(/[$,\s]/g, ""));
  return s.trim() && Number.isFinite(n) && n >= 0 ? n : null;
};

function ContractForm({
  mode,
  contract,
  onDone,
}: {
  mode: "create" | "edit";
  contract?: Contract;
  onDone: (c: Contract | null) => void;
}) {
  const write = useContractWrite();
  const push = useToastStore((s) => s.push);
  const c = contract;
  const [f, setF] = useState({
    title: c?.title ?? "",
    number: c?.number ?? "",
    agency: c?.agency ?? "",
    role: (c?.role ?? "") as "" | "prime" | "sub",
    contract_type: c?.contract_type ?? "",
    naics: c?.naics ?? "",
    obligated: c?.value?.obligated?.toString() ?? "",
    current: c?.value?.current?.toString() ?? "",
    ceiling: c?.value?.ceiling?.toString() ?? "",
    start: c?.pop?.start ?? "",
    end: c?.pop?.end ?? "",
    potential_end: c?.pop?.potential_end ?? "",
  });
  const [contacts, setContacts] = useState(c?.contacts ?? []);
  const [error, setError] = useState<string | null>(null);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => {
    setF((p) => ({ ...p, [k]: e.target.value }));
    setError(null);
  };

  const m = useMutation({
    mutationFn: (fields: ContractFields & { title: string }) =>
      mode === "create" ? createContract(fields) : updateContract(c!.id, fields),
    onSuccess: (saved) => {
      write(saved);
      push(mode === "create" ? "Contract added" : "Contract saved");
      onDone(saved);
    },
    onError: (e) => setError(errText(e, "Couldn't save the contract. Please try again.")),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!f.title.trim()) return setError("Enter the contract's name.");
    if (f.start && f.end && f.end < f.start) return setError("The end date is before the start date.");
    m.mutate({
      title: f.title.trim(),
      number: f.number.trim() || null,
      agency: f.agency.trim() || null,
      role: f.role || null,
      contract_type: f.contract_type.trim() || null,
      naics: f.naics.trim() || null,
      value: { obligated: numOrNull(f.obligated), current: numOrNull(f.current), ceiling: numOrNull(f.ceiling) },
      pop: { start: f.start || null, end: f.end || null, potential_end: f.potential_end || null },
      ...(mode === "edit" ? { contacts } : {}),
    });
  };

  return (
    <form className="dl-form ct-form" onSubmit={submit}>
      <label className="span2">
        <span>Name</span>
        <input value={f.title} onChange={set("title")} placeholder="Enterprise Help Desk Support" autoFocus />
      </label>
      <label>
        <span>Contract number</span>
        <input value={f.number} onChange={set("number")} placeholder="36C10B-25-F-0412" />
      </label>
      <label>
        <span>Agency</span>
        <input value={f.agency} onChange={set("agency")} placeholder="Department of Veterans Affairs" />
      </label>
      <label>
        <span>Prime / sub</span>
        <select value={f.role} onChange={set("role")}>
          <option value="">Not set</option>
          <option value="prime">Prime</option>
          <option value="sub">Subcontract</option>
        </select>
      </label>
      <label>
        <span>Contract type</span>
        <input value={f.contract_type} onChange={set("contract_type")} placeholder="Firm-fixed-price" />
      </label>
      <label>
        <span>NAICS</span>
        <input value={f.naics} onChange={set("naics")} placeholder="541513" />
      </label>
      <label>
        <span>Obligated ($)</span>
        <input inputMode="decimal" value={f.obligated} onChange={set("obligated")} placeholder="4150000" />
      </label>
      <label>
        <span>Current value ($)</span>
        <input inputMode="decimal" value={f.current} onChange={set("current")} placeholder="8300000" />
      </label>
      <label>
        <span>Ceiling ($)</span>
        <input inputMode="decimal" value={f.ceiling} onChange={set("ceiling")} placeholder="12400000" />
      </label>
      <label>
        <span>Start date</span>
        <input type="date" value={f.start} onChange={set("start")} />
      </label>
      <label>
        <span>End date</span>
        <input type="date" value={f.end} onChange={set("end")} />
      </label>
      <label>
        <span>Last possible end (all options)</span>
        <input type="date" value={f.potential_end} onChange={set("potential_end")} />
      </label>
      {mode === "edit" &&
        contacts.map((p, i) => (
          <label key={`${p.side}-${p.role}`}>
            <span>
              {p.role} ({p.side === "ours" ? "ours" : "government"})
            </span>
            <input
              value={p.name ?? ""}
              placeholder="Name"
              onChange={(e) =>
                setContacts((cs) => cs.map((x, j) => (j === i ? { ...x, name: e.target.value || null } : x)))
              }
            />
          </label>
        ))}
      <div className="dl-form-foot">
        {error && <span className="dl-err">{error}</span>}
        {mode === "edit" && (
          <button type="button" className="btn ghost" onClick={() => onDone(null)}>
            Cancel
          </button>
        )}
        <button type="submit" className="btn primary" disabled={m.isPending}>
          {m.isPending ? "Saving…" : mode === "create" ? "Add contract" : "Save"}
        </button>
      </div>
    </form>
  );
}

// ---- deliverables --------------------------------------------------------------------

function DeliverablesSection({ c }: { c: Contract }) {
  const qc = useQueryClient();
  const write = useContractWrite();
  const push = useToastStore((s) => s.push);
  const h = deliverableHealth(c.deliverables);
  const [openId, setOpenId] = useState<string | null>(c.deliverables[0]?.id ?? null);
  const [adding, setAdding] = useState(false);

  // OPTIMISTIC, by the user's call (2026-11-15): the database is remote, so a status click took
  // ~2s to show. The new status is painted at once; the server's answer then becomes final.
  // This is a deliberate exception to lib/cache.ts's no-optimistic rule, kept safe two ways:
  //  - while several clicks are in flight, only the LAST answer is written, so an earlier
  //    response can't paint over a later click's optimistic state;
  //  - a failure doesn't hand-roll a rollback (two clicks in flight would undo each other) —
  //    it refetches the contract, so the screen returns to whatever the server actually holds.
  const statusKey = ["contract-status", c.id];
  const status = useMutation({
    mutationKey: statusKey,
    mutationFn: (v: { did: string; sid: string; to: SubmissionStatus }) => setSubmissionStatus(c.id, v.did, v.sid, v.to),
    onMutate: async (v) => {
      await qc.cancelQueries({ queryKey: contractKeys.one(c.id) });
      const now = qc.getQueryData<Contract>(contractKeys.one(c.id));
      if (now) write(withStatus(now, v.did, v.sid, v.to));
    },
    onSuccess: (saved) => {
      if (qc.isMutating({ mutationKey: statusKey }) <= 1) write(saved);
    },
    onError: (e) => {
      push(errText(e, "Couldn't save that change, so it was undone. Please try again."));
      void qc.invalidateQueries({ queryKey: contractKeys.all });
    },
  });
  const remove = useMutation({
    mutationFn: (did: string) => deleteDeliverable(c.id, did),
    onSuccess: (saved) => {
      write(saved);
      push("Deliverable removed");
    },
    onError: (e) => push(errText(e, "Couldn't remove it. Please try again.")),
  });

  return (
    <>
      <div className="dl-top">
        <div className="dl-health">
          <span className={`dl-chip ${h.overdue ? "danger" : ""}`}>{h.overdue} overdue</span>
          <span className={`dl-chip ${h.due30 ? "warn" : ""}`}>{h.due30} due in 30 days</span>
          <span className="dl-chip">{h.waiting} waiting on government</span>
          {h.rejected > 0 && <span className="dl-chip danger">{h.rejected} rejected</span>}
          <span className="dl-chip ok">{h.accepted} accepted</span>
        </div>
        <button className="mini-btn" onClick={() => setAdding((v) => !v)}>
          {adding ? "Cancel" : "+ New deliverable"}
        </button>
      </div>

      <SuggestionsPanel c={c} />

      {adding && (
        <NewDeliverable
          contractId={c.id}
          recipients={(c.contacts ?? []).filter((p) => p.side === "government").map((p) => p.role)}
          onCreated={(saved) => {
            write(saved);
            setAdding(false);
            setOpenId(saved.deliverables[saved.deliverables.length - 1]?.id ?? null);
          }}
        />
      )}

      {c.deliverables.length === 0 && !adding ? (
        <div className="ct-empty">
          <div className="ct-empty-t">No deliverables yet</div>
          <p>Add the reports this contract requires, like a monthly status report (CDRL A001).</p>
        </div>
      ) : (
        <div className="dl-list">
          {c.deliverables.map((d) => (
            <DeliverableCard
              key={d.id}
              d={d}
              open={openId === d.id}
              busy={remove.isPending}
              onToggle={() => setOpenId(openId === d.id ? null : d.id)}
              onStatus={(sid, to) => status.mutate({ did: d.id, sid, to })}
              onDelete={() => {
                if (window.confirm(`Remove "${d.title}" and all its submissions? This can't be undone.`)) remove.mutate(d.id);
              }}
            />
          ))}
        </div>
      )}
    </>
  );
}

/** The same change the server makes for a status update, applied locally (optimistic paint). */
function withStatus(c: Contract, did: string, sid: string, to: SubmissionStatus): Contract {
  // UTC, like the server's stamp — a local date would show "Nov 15" and then jump to the
  // server's "Nov 14" for anyone east of Greenwich once the save lands.
  const today = new Date().toISOString().slice(0, 10);
  return {
    ...c,
    deliverables: c.deliverables.map((d) =>
      d.id !== did
        ? d
        : {
            ...d,
            submissions: d.submissions.map((s) =>
              s.id !== sid
                ? s
                : {
                    ...s,
                    status: to,
                    ai_draft: to === "in_progress" ? s.ai_draft : false,
                    submitted_at: to === "submitted" && !s.submitted_at ? today : s.submitted_at,
                  },
            ),
          },
    ),
  };
}

/**
 * The AI's suggested deliverables, read from the won bid's files. Nothing is added until a
 * person accepts it; a suggestion whose quote code couldn't find in the files is marked
 * "Check this" rather than hidden.
 */
function SuggestionsPanel({ c }: { c: Contract }) {
  const write = useContractWrite();
  const push = useToastStore((s) => s.push);
  const r = c.reading;
  const pending = (r?.items ?? []).filter((i) => i.state === "pending");

  const read = useMutation({
    mutationFn: () => readContract(c.id),
    onSuccess: write,
    onError: (e) => push(errText(e, "Couldn't start reading. Please try again.")),
  });
  const resolve = useMutation({
    mutationFn: (v: { sid: string; decision: "accept" | "dismiss" }) => resolveSuggestion(c.id, v.sid, v.decision),
    onSuccess: (saved, v) => {
      write(saved);
      if (v.decision === "accept") push("Deliverable added");
    },
    onError: (e) => push(errText(e, "Couldn't save that. Please try again.")),
  });

  if (!c.opportunity_id) return null; // added by hand: there are no bid files to read
  const reading = r?.status === "reading" || read.isPending;

  if (reading) {
    return (
      <div className="sg-panel">
        <span className="spin-dot" aria-hidden /> The AI is reading the bid&apos;s files for this
        contract&apos;s deliverables. This takes a minute or two.
      </div>
    );
  }
  if (r?.status === "failed") {
    return (
      <div className="sg-panel">
        <span>{r.message || "Couldn't read the contract's files."}</span>
        <button className="mini-btn" onClick={() => read.mutate()}>
          Try again
        </button>
      </div>
    );
  }
  if (!r) {
    return (
      <div className="sg-panel">
        <span>Let the AI read the bid&apos;s files and suggest this contract&apos;s deliverables.</span>
        <button className="mini-btn" onClick={() => read.mutate()}>
          Find deliverables with AI
        </button>
      </div>
    );
  }
  if (pending.length === 0) {
    return (
      <div className="sg-panel quiet">
        <span>
          {(r.items ?? []).length === 0
            ? r.summary || "The AI found no deliverables in the bid's files."
            : "You've gone through all the AI's suggestions."}
        </span>
        <button className="dl-skip" onClick={() => read.mutate()}>
          Read again
        </button>
      </div>
    );
  }
  return (
    <div className="sg-panel list">
      <div className="sg-head">
        <b>Suggested by AI</b> · {pending.length} from the bid&apos;s files
        {r.from_summary && <span className="sg-warn"> · read from a summary only, so check each one</span>}
      </div>
      {pending.map((i) => (
        <div className="sg-item" key={i.id}>
          <div className="sg-main">
            <div className="sg-title">
              {i.title}
              {i.cdrl && <span className="dl-cdrl">CDRL {i.cdrl}</span>}
              {!i.verified && <span className="sg-check" title="The quote below couldn't be found word for word in the files">Check this</span>}
            </div>
            <div className="sg-meta">
              {scheduleText(i)}
              {i.due_rule ? ` · ${i.due_rule}` : ""}
              {i.recipient ? ` · to ${i.recipient}` : ""}
            </div>
            <blockquote className="sg-quote">“{i.quote}”</blockquote>
          </div>
          <div className="sg-act">
            <button className="dt-btn" disabled={resolve.isPending} onClick={() => resolve.mutate({ sid: i.id, decision: "accept" })}>
              Add
            </button>
            <button className="dl-skip" disabled={resolve.isPending} onClick={() => resolve.mutate({ sid: i.id, decision: "dismiss" })}>
              Dismiss
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}

function DeliverableCard({
  d,
  open,
  busy,
  onToggle,
  onStatus,
  onDelete,
}: {
  d: Deliverable;
  open: boolean;
  busy: boolean;
  onToggle: () => void;
  onStatus: (submissionId: string, s: SubmissionStatus) => void;
  onDelete: () => void;
}) {
  const [showDone, setShowDone] = useState(false);
  const next = nextDue(d);
  const nd = next ? dueText(next.due) : null;
  const sorted = [...d.submissions].sort((a, b) => a.due.localeCompare(b.due));
  const active = sorted.filter((s) => !isDone(s.status));
  const done = sorted.filter((s) => isDone(s.status)).reverse();
  const rows = showDone ? done : active;

  return (
    <article className={`dl-card ${open ? "open" : ""}`}>
      <button className="dl-head" onClick={onToggle} aria-expanded={open}>
        <span className="dl-caret" aria-hidden>
          {open ? "▾" : "▸"}
        </span>
        <span className="dl-title">
          {d.title}
          {d.cdrl && <span className="dl-cdrl">CDRL {d.cdrl}</span>}
        </span>
        <span className="dl-sched">
          {scheduleText(d)} · to {d.recipient}
        </span>
        <span className="dl-next">
          {next && nd ? (
            <>
              <StatusPill s={next.status} />
              <span className={`dl-next-due ${nd.tone ? `tone-${nd.tone}` : ""}`}>{nd.text}</span>
            </>
          ) : d.submissions.some((s) => isWaiting(s.status)) ? (
            <span className="dl-next-due tone-muted">Waiting on government</span>
          ) : (
            <span className="dl-next-due tone-muted">Nothing owed</span>
          )}
        </span>
      </button>

      {open && (
        <div className="dl-body">
          <div className="dl-body-top">
            <div className="dl-toggle seg" role="group" aria-label="Which submissions">
              <button className={`seg-btn ${!showDone ? "on" : ""}`} onClick={() => setShowDone(false)}>
                Active · {active.length}
              </button>
              <button className={`seg-btn ${showDone ? "on" : ""}`} onClick={() => setShowDone(true)}>
                Completed · {done.length}
              </button>
            </div>
            <button className="dl-skip" onClick={onDelete} disabled={busy}>
              Remove deliverable
            </button>
          </div>
          {rows.length === 0 ? (
            <div className="dl-none">
              {showDone
                ? "Nothing completed yet."
                : d.frequency === "as_required" || d.frequency === "once"
                  ? "Nothing owed right now."
                  : "Nothing owed right now. Upcoming months are added automatically."}
            </div>
          ) : (
            <table className="dl-table">
              <thead>
                <tr>
                  <th>Period</th>
                  <th>Due</th>
                  <th>Status</th>
                  <th>Sent</th>
                  <th aria-label="Action" />
                </tr>
              </thead>
              <tbody>
                {rows.map((s) => {
                  const step = NEXT_STEP[s.status];
                  const due = dueText(s.due);
                  return (
                    <tr key={s.id}>
                      <td>{s.period}</td>
                      <td className={!isDone(s.status) && !isWaiting(s.status) && due.tone ? `tone-${due.tone}` : ""}>
                        {fmtDay(s.due)}
                      </td>
                      <td>
                        <StatusPill s={s.status} />
                        {s.ai_draft && (
                          <span className="dl-ai" title="An agent drafted this; review it before sending">
                            Draft ready
                          </span>
                        )}
                      </td>
                      <td className="dl-files">{fmtDay(s.submitted_at) ?? <span className="tone-muted">—</span>}</td>
                      <td className="dl-act">
                        {step && (
                          <button className="dt-btn" disabled={busy} onClick={() => onStatus(s.id, step.to)}>
                            {s.ai_draft && s.status === "in_progress" ? "Review and send" : step.label}
                          </button>
                        )}
                        {isWaiting(s.status) && (
                          <button className="dt-btn" disabled={busy} onClick={() => onStatus(s.id, "rejected")}>
                            Rejected
                          </button>
                        )}
                        {!isDone(s.status) && !isWaiting(s.status) && s.status !== "rejected" && (
                          <button
                            className="dl-skip"
                            disabled={busy}
                            onClick={() => onStatus(s.id, "canceled")}
                            title="Not due this period"
                          >
                            Skip
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      )}
    </article>
  );
}

function StatusPill({ s }: { s: SubmissionStatus }) {
  return <span className={`dl-pill st-${s}`}>{STATUS_LABEL[s]}</span>;
}

function NewDeliverable({
  contractId,
  recipients,
  onCreated,
}: {
  contractId: string;
  recipients: string[];
  onCreated: (c: Contract) => void;
}) {
  const [title, setTitle] = useState("");
  const [cdrl, setCdrl] = useState("");
  const [frequency, setFrequency] = useState<Frequency>("monthly");
  const [dueDay, setDueDay] = useState(10);
  const [due, setDue] = useState("");
  const options = recipients.length ? recipients : ["COR"];
  const [recipient, setRecipient] = useState(options[0]);
  const [error, setError] = useState<string | null>(null);
  const recurring = frequency === "monthly" || frequency === "quarterly";

  const m = useMutation({
    mutationFn: (d: NewDeliverableInput) => addDeliverable(contractId, d),
    onSuccess: onCreated,
    onError: (e) => setError(errText(e, "Couldn't add the deliverable. Please try again.")),
  });

  return (
    <form
      className="dl-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!title.trim()) return setError("Enter a name for the deliverable.");
        if (frequency === "once" && !due) return setError("Pick the date it's due.");
        m.mutate({
          title: title.trim(),
          cdrl: cdrl.trim() || undefined,
          recipient,
          frequency,
          due_day: recurring ? dueDay : undefined,
          due: frequency === "once" ? due : undefined,
        });
      }}
    >
      <label>
        <span>Name</span>
        <input
          value={title}
          onChange={(e) => {
            setTitle(e.target.value);
            setError(null);
          }}
          placeholder="Monthly status report"
          autoFocus
        />
      </label>
      <label>
        <span>CDRL</span>
        <input value={cdrl} onChange={(e) => setCdrl(e.target.value)} placeholder="A001" />
      </label>
      <label>
        <span>How often</span>
        <select
          value={frequency}
          onChange={(e) => {
            setFrequency(e.target.value as Frequency);
            setError(null);
          }}
        >
          <option value="monthly">Monthly</option>
          <option value="quarterly">Quarterly</option>
          <option value="once">Once</option>
          <option value="as_required">As required</option>
        </select>
      </label>
      {recurring && (
        <label>
          <span>Due on day</span>
          <input
            type="number"
            min={1}
            max={28}
            step={1}
            value={dueDay}
            onChange={(e) => setDueDay(Math.min(28, Math.max(1, Math.round(Number(e.target.value) || 1))))}
          />
        </label>
      )}
      {frequency === "once" && (
        <label>
          <span>Due date</span>
          <input
            type="date"
            value={due}
            onChange={(e) => {
              setDue(e.target.value);
              setError(null);
            }}
          />
        </label>
      )}
      <label>
        <span>Goes to</span>
        <select value={recipient} onChange={(e) => setRecipient(e.target.value)}>
          {options.map((r) => (
            <option key={r} value={r}>
              {r}
            </option>
          ))}
        </select>
      </label>
      <div className="dl-form-foot">
        {error && <span className="dl-err">{error}</span>}
        <button type="submit" className="btn primary" disabled={m.isPending}>
          {m.isPending ? "Adding…" : "Add deliverable"}
        </button>
      </div>
    </form>
  );
}
