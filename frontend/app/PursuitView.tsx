"use client";

import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import RecordLayout, { RailCard, RailRow } from "./RecordLayout";
import { fmtMoney } from "./PipelineBoard";
import { useUiStore } from "@/lib/stores/uiStore";
import { useToastStore } from "@/lib/stores/toastStore";
import {
  type BidFact,
  type KnownBy,
  type Pursuit,
  type PursuitNotice,
  type PursuitPatch,
  type PursuitRole,
  type PursuitStep,
  addNoticeToPipeline,
  addPursuitNote,
  checkPursuitNow,
  deletePursuitNote,
  dismissPursuitNotice,
  linkPursuitBid,
  pursueContract,
  pursuitKeys,
  pursuitQuery,
  searchPipelineBids,
  setPursuitRole,
  setPursuitStep,
  stopPursuit,
  upcomingKey,
} from "@/lib/upcoming";

type Section = "plan" | "bid" | "people" | "notices" | "notes";

const fmtDay = (iso?: string | null) => {
  if (!iso) return null;
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
};

/** A moment (when a note was written, a step ticked), on the reader's own calendar day. The
 *  server sends UTC, sometimes without saying so; a bare date-and-time is read as UTC. */
const fmtStamp = (iso?: string | null) => {
  if (!iso) return null;
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime())
    ? null
    : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
};

/** "18 days", "7 months": how long until the contract ends, in the unit a person would say. */
function untilEnd(days: number | null): { big: string; label: string } {
  if (days == null) return { big: "—", label: "End date not on record" };
  if (days < 0) return { big: "Ended", label: `${-days} days ago` };
  if (days < 60) return { big: `${days} ${days === 1 ? "day" : "days"}`, label: "until it ends" };
  return { big: `${Math.round(days / 30.4)} months`, label: "until it ends" };
}

function errText(e: unknown, fallback: string): string {
  const r = (e as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
  const d = r?.data?.detail;
  return r?.status && r.status < 500 && typeof d === "string" ? d : fallback;
}

function knownText(k: KnownBy): string {
  const bits = [`Known by ${k.owner || "a colleague"}`];
  if (k.messages) bits.push(`${k.messages} ${k.messages === 1 ? "message" : "messages"}`);
  if (k.last_contact) bits.push(`last ${fmtDay(k.last_contact)}`);
  return bits.join(" · ");
}

/**
 * One contract the company is going after before its RFP exists: can we bid, who to talk to,
 * and the steps, each dated back from the day the contract ends.
 */
export default function PursuitView({ pursuitKey, onBack }: { pursuitKey: string; onBack: () => void }) {
  const qc = useQueryClient();
  const push = useToastStore((s) => s.push);
  const q = useQuery(pursuitQuery(pursuitKey));
  const [section, setSection] = useState<Section>("plan");

  // A change returns only what it can alter (steps, notes, sometimes notices); the contract's
  // facts and the people stay as loaded, so a click doesn't wait for them to be read again.
  const change = useMutation({
    mutationFn: (run: () => Promise<PursuitPatch>) => run(),
    onSuccess: (patch) => {
      qc.setQueryData<Pursuit>(pursuitKeys.one(pursuitKey), (old) => (old ? { ...old, ...patch } : old));
      void qc.invalidateQueries({ queryKey: pursuitKeys.list });
      void qc.invalidateQueries({ queryKey: ["actions"] });
    },
    onError: (e) => push(errText(e, "That didn't save. Please try again."), "error"),
  });
  const stop = useMutation({
    mutationFn: () => stopPursuit(pursuitKey),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: upcomingKey });
      void qc.invalidateQueries({ queryKey: ["actions"] });
      push("Stopped. It is kept under Pursuing, in the stopped list.", "success");
      onBack();
    },
    onError: (e) => push(errText(e, "Couldn't stop it. Please try again."), "error"),
  });

  // Picking a stopped pursuit up again: the same call that starts one, which returns the page.
  const resume = useMutation({
    mutationFn: () => pursueContract(pursuitKey),
    onSuccess: (p) => {
      qc.setQueryData(pursuitKeys.one(pursuitKey), p);
      void qc.invalidateQueries({ queryKey: upcomingKey });
      void qc.invalidateQueries({ queryKey: ["actions"] });
    },
    onError: (e) => push(errText(e, "Couldn't pick it up again. Please try again."), "error"),
  });

  if (q.isPending || q.isError || !q.data) {
    return (
      <section className="contracts">
        <div className="ct-list">
          <button className="ct-back" onClick={onBack}>← Upcoming</button>
          <div className="ct-empty">
            {q.isPending ? "Loading…" : (
              <>
                <div className="ct-empty-t">This pursuit isn&apos;t available</div>
                <p>It may have been removed. Go back to Upcoming.</p>
              </>
            )}
          </div>
        </div>
      </section>
    );
  }

  const p = q.data;
  const c = p.contract;
  const busy = change.isPending;
  const left = untilEnd(p.days_left);
  const open = p.steps.filter((s) => !s.done).length;
  const openBid = (id: string) => {
    const ui = useUiStore.getState();
    ui.setSelectedId(id);
    ui.setTab("info");
    ui.setView("pipeline");
  };
  const role = (r: PursuitRole | null) => change.mutate(() => setPursuitRole(pursuitKey, r));

  return (
    <section className="contracts">
      <div className="ct-page">
        <RecordLayout<Section>
          active={section}
          onSelect={setSection}
          sections={[
            { key: "plan", label: "Plan", count: open || undefined },
            { key: "bid", label: "Can we bid" },
            { key: "people", label: "People", count: p.people.office.length + p.people.incumbent.length || undefined },
            { key: "notices", label: "Re-bid check", count: lookAlikes(p) || undefined },
            { key: "notes", label: "Notes", count: p.notes.length || undefined },
          ]}
          header={
            <div className="detail-head record-head ct-head">
              <button className="ct-back" onClick={onBack}>← Upcoming</button>
              <div className="dh-top" style={{ paddingRight: 0 }}>
                <div>
                  <h1 className="pu-title">{c.title}</h1>
                  <div className="dh-sub">
                    <span>{c.office || c.sub_agency || "Office not on record"}</span>
                    <span className="sep">·</span>
                    <span>Held by {c.recipient_name || "a company not on record"}</span>
                    <span className="sep">·</span>
                    {c.url ? (
                      <a className="sol" href={c.url} target="_blank" rel="noreferrer">{c.award_id} ↗</a>
                    ) : (
                      <span className="sol">{c.award_id}</span>
                    )}
                  </div>
                </div>
                <div className="verdict-card">
                  <div className="vp">{left.big}</div>
                  <div className="vl">{left.label}</div>
                </div>
              </div>
            </div>
          }
          rail={
            <>
              <RailCard title="The contract">
                <RailRow label="Ends" value={fmtDay(c.end_date) ?? "Not on record"} />
                <RailRow
                  label="With options"
                  value={c.potential_end_date && c.potential_end_date !== c.end_date ? fmtDay(c.potential_end_date) : undefined}
                />
                <RailRow label="Paid so far" value={fmtMoney(c.obligated)} mono />
                <RailRow label="Ceiling" value={fmtMoney(c.ceiling)} mono />
                <RailRow label="Offers last time" value={c.offers != null ? String(c.offers) : undefined} />
                <RailRow label="Price type" value={c.pricing_type ? sentence(c.pricing_type) : undefined} />
                <RailRow label="NAICS" value={c.naics} mono />
                {c.score ? <RailRow label="Fit" value={`${c.score} of 5`} /> : null}
                {c.why && <div className="rc-note">{c.why}</div>}
              </RailCard>
              <RailCard title="Your closest contracts">
                {p.past.length === 0 ? (
                  <div className="rc-note" style={{ marginTop: 0 }}>
                    None of your past awards share this contract&apos;s office or codes.
                  </div>
                ) : (
                  p.past.map((a) => (
                    <div className="pu-past" key={a.award_id}>
                      {a.url ? (
                        <a className="rc-link" href={a.url} target="_blank" rel="noreferrer">{a.award_id} ↗</a>
                      ) : (
                        <span className="rc-link">{a.award_id}</span>
                      )}
                      <div className="rc-note">
                        {[fmtMoney(a.obligated), a.same_office ? "same office" : a.office].filter(Boolean).join(" · ")}
                      </div>
                    </div>
                  ))
                )}
              </RailCard>
              <RailCard title="This pursuit">
                <RailRow
                  label="Bidding as"
                  value={p.role === "prime" ? "Prime" : p.role === "sub" ? "Subcontractor" : "Not decided"}
                  tone={p.role ? undefined : "muted"}
                />
                <RailRow label="Started by" value={p.owner_email || undefined} />
                {p.status !== "dropped" && (
                  <button className="pu-stop" disabled={stop.isPending} onClick={() => stop.mutate()}>
                    Stop pursuing
                  </button>
                )}
              </RailCard>
            </>
          }
        >
          {p.status === "dropped" && (
            <div className="pu-linked stopped">
              <div>
                <b>You stopped pursuing this.</b> Its steps are off Today. Your notes and choices are kept.
              </div>
              <button className="mini-btn" disabled={resume.isPending} onClick={() => resume.mutate()}>
                {resume.isPending ? "Starting…" : "Pursue again"}
              </button>
            </div>
          )}
          {p.linked && (
            <div className="pu-linked">
              <div>
                <b>The re-bid is in your Pipeline.</b> {p.linked.title}
                {p.linked.response_deadline && <> · due {fmtDay(p.linked.response_deadline)}</>}
              </div>
              <button className="mini-btn" onClick={() => openBid(p.linked!.id)}>Open the bid</button>
            </div>
          )}

          {busy && <div className="pu-saving" role="status">Saving…</div>}

          {section === "plan" && (
            <Plan
              steps={p.steps}
              busy={busy}
              onDone={(s, done) => change.mutate(() => setPursuitStep(pursuitKey, s.id, done))}
              onGo={setSection}
            />
          )}

          {section === "bid" && (
            <>
              <div className="sec-title first">What the record says</div>
              <div className="pu-facts">
                {p.facts.map((f) => <Fact key={f.label} fact={f} />)}
              </div>
              <div className="sec-title">How will you bid?</div>
              <p className="pu-hint">
                Your call, from the facts above. Choosing ticks off &ldquo;Confirm you can bid&rdquo;.
              </p>
              <div className="pu-roles">
                <button className={`pu-role ${p.role === "prime" ? "on" : ""}`} disabled={busy} onClick={() => role("prime")}>
                  <b>As prime</b>
                  <span>You hold the contract and lead the bid.</span>
                </button>
                <button className={`pu-role ${p.role === "sub" ? "on" : ""}`} disabled={busy} onClick={() => role("sub")}>
                  <b>As a subcontractor</b>
                  <span>You join a company that can bid it.</span>
                </button>
                <button className="pu-role" disabled={stop.isPending} onClick={() => stop.mutate()}>
                  <b>Not for us</b>
                  <span>Stop pursuing this contract.</span>
                </button>
              </div>
              {p.role && (
                <button className="pu-clear" disabled={busy} onClick={() => role(null)}>Clear my choice</button>
              )}
            </>
          )}

          {section === "people" && <People p={p} />}

          {section === "notices" && (
            <Rebid
              p={p}
              busy={busy}
              onCheck={() => change.mutate(() => checkPursuitNow(pursuitKey))}
              onLink={(id) => change.mutate(() => linkPursuitBid(pursuitKey, id))}
              onAddAndLink={(link) =>
                change.mutate(async () => linkPursuitBid(pursuitKey, await addNoticeToPipeline(link)))
              }
              onDismiss={(id) => change.mutate(() => dismissPursuitNotice(pursuitKey, id))}
            />
          )}

          {section === "notes" && (
            <Notes
              p={p}
              busy={busy}
              onAdd={(text) => change.mutateAsync(() => addPursuitNote(pursuitKey, text))}
              onDelete={(id) => change.mutate(() => deletePursuitNote(pursuitKey, id))}
            />
          )}
        </RecordLayout>
      </div>
    </section>
  );
}

const sentence = (s: string) => (s === s.toUpperCase() ? s.charAt(0) + s.slice(1).toLowerCase() : s);

function Plan({
  steps,
  busy,
  onDone,
  onGo,
}: {
  steps: PursuitStep[];
  busy: boolean;
  onDone: (s: PursuitStep, done: boolean) => void;
  onGo: (s: Section) => void;
}) {
  const today = new Date().toISOString().slice(0, 10);
  return (
    <>
      <div className="sec-title first">The steps, counted back from the day the contract ends</div>
      <ol className="pu-steps">
        {steps.map((s, i) => (
          <li key={s.id} className={`pu-step ${s.done ? "done" : s.next ? "next" : ""}`}>
            <button
              className="pu-check"
              aria-label={s.done ? `Mark “${s.title}” not done` : `Mark “${s.title}” done`}
              aria-pressed={s.done}
              disabled={busy}
              onClick={() => onDone(s, !s.done)}
            >
              {s.done ? "✓" : i + 1}
            </button>
            <div className="pu-step-body">
              <div className="pu-step-title">{s.title}</div>
              <div className="pu-step-why">{s.why}</div>
              <div className="pu-step-when">
                {s.done
                  ? `Done ${fmtStamp(s.done_at) ?? ""}`
                  : s.due_on <= today
                    ? s.next ? "Do this now" : "Next, after the step above"
                    : `From ${fmtDay(s.due_on)}`}
              </div>
              {s.next && (
                <div className="pu-step-acts">
                  {s.id === "qualify" && (
                    <button className="act-btn" onClick={() => onGo("bid")}>Review the facts and decide</button>
                  )}
                  {s.id === "meet_office" && (
                    <button className="act-btn" onClick={() => onGo("people")}>See who to contact</button>
                  )}
                  {s.id === "find_rfp" && (
                    <button className="act-btn" onClick={() => onGo("notices")}>See what Collecct found</button>
                  )}
                  {s.id !== "qualify" && (
                    <button className="act-btn ghost" disabled={busy} onClick={() => onDone(s, true)}>Mark done</button>
                  )}
                </div>
              )}
            </div>
          </li>
        ))}
      </ol>
    </>
  );
}

function Fact({ fact }: { fact: BidFact }) {
  const word = fact.tone === "ok" ? "Clear" : fact.tone === "warn" ? "Obstacle" : "Check";
  return (
    <div className={`pu-fact t-${fact.tone}`}>
      <div className="pu-fact-head">
        <span className="pu-fact-label">{fact.label}</span>
        <span className="pu-tone">{word}</span>
      </div>
      <div className="pu-fact-text">{fact.text}</div>
      {fact.evidence && <div className="pu-fact-ev">{fact.evidence}</div>}
    </div>
  );
}

function People({ p }: { p: Pursuit }) {
  const c = p.contract;
  return (
    <>
      <div className="sec-title first">At {c.office || "the contracting office"}</div>
      <p className="pu-hint">
        Named as the contact on this office&apos;s SAM.gov notices. They are not people you know, unless
        marked.
      </p>
      {p.people.office.length === 0 ? (
        <div className="ct-unset">No notice from this office in your Pipeline names a contact.</div>
      ) : (
        <ul className="pu-people">
          {p.people.office.map((x) => (
            <li key={x.email} className="pu-person">
              <div className="pu-person-top">
                <span className="pu-person-name">{x.name || x.email}</span>
                <a href={`mailto:${x.email}`}>{x.email}</a>
              </div>
              <div className="pu-person-sub">
                On {x.notices} {x.notices === 1 ? "notice" : "notices"}
                {x.latest_notice && <>, latest: {x.latest_notice}</>}
                {x.latest_on && <> ({fmtDay(x.latest_on)})</>}
              </div>
              {x.known_by.map((k) => (
                <div className="pu-known" key={k.owner_email}>{knownText(k)}</div>
              ))}
            </li>
          ))}
        </ul>
      )}

      <div className="sec-title">At {c.recipient_name || "the current holder"}</div>
      {!p.people.checked ? (
        <div className="ct-unset">Your team&apos;s contacts could not be checked just now. Reload to try again.</div>
      ) : p.people.incumbent.length === 0 ? (
        <div className="ct-unset">Nobody in your team&apos;s contacts works there.</div>
      ) : (
        <ul className="pu-people">
          {p.people.incumbent.map((x) => (
            <li key={x.email} className="pu-person">
              <div className="pu-person-top">
                <span className="pu-person-name">{x.name || x.email}</span>
                <a href={`mailto:${x.email}`}>{x.email}</a>
              </div>
              {(x.title || x.company) && (
                <div className="pu-person-sub">{[x.title, x.company].filter(Boolean).join(", ")}</div>
              )}
              {x.known_by.map((k) => (
                <div className="pu-known" key={k.owner_email}>{knownText(k)}</div>
              ))}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/** Findings that resemble this contract: the number shown beside "Re-bid check". */
function lookAlikes(p: Pursuit): number {
  const c = p.check;
  return (
    c.notices.filter((n) => n.similar).length +
    c.incumbent.filter((a) => a.likely).length +
    c.others.filter((a) => a.similar).length
  );
}

const KIND_WORD: Record<PursuitNotice["kind"], string> = {
  award: "Awarded",
  rebid: "Solicitation",
  sole_source: "Sole-source justification",
  early: "Before the RFP",
};

/**
 * Has the re-bid already happened? Collecct looks for itself: the office's notices on SAM.gov
 * for the last year (open, closed and awarded), and contracts the office has started since.
 */
function Rebid({
  p,
  busy,
  onCheck,
  onLink,
  onAddAndLink,
  onDismiss,
}: {
  p: Pursuit;
  busy: boolean;
  onCheck: () => void;
  onLink: (id: string | null) => void;
  onAddAndLink: (link: string) => void;
  onDismiss: (id: string) => void;
}) {
  const [term, setTerm] = useState("");
  const [showAll, setShowAll] = useState(false);
  const hits = useQuery({
    queryKey: ["upcoming", "bid-search", p.key, term],
    queryFn: () => searchPipelineBids(p.key, term),
    enabled: term.trim().length >= 3,
  });
  const c = p.check;
  const running = c.status === "running";
  const alike = c.notices.filter((n) => n.similar);
  const rest = c.notices.filter((n) => !n.similar);
  const awards = [...c.incumbent.map((a) => ({ a, holder: true })), ...c.others.map((a) => ({ a, holder: false }))];

  return (
    <>
      <div className="sec-title first sec-row">
        <span>Has the re-bid already happened?</span>
        <button className="mini-btn" disabled={running || busy} onClick={onCheck}>
          {running ? "Checking…" : "Check now"}
        </button>
      </div>
      <p className="pu-hint">
        Collecct searches SAM.gov for every notice this office published in the last year for this kind
        of work, and USAspending for an extension or a new contract for the same work. It checks again
        every day.
      </p>

      {running ? (
        <div className="up-banner"><b>Checking SAM.gov and USAspending.</b> This takes about ten seconds.</div>
      ) : c.status === "never" ? (
        <div className="ct-unset">Not checked yet. Press Check now.</div>
      ) : (
        <div className="pu-verdict">
          <div className="pu-verdict-text">{c.summary}</div>
          {c.at && <div className="pu-person-sub">Checked {fmtStamp(c.at)}</div>}
        </div>
      )}
      {c.errors.map((e) => (
        <div className="up-banner warn" key={e}>{e}</div>
      ))}

      {p.linked && (
        <div className="ct-unset" style={{ marginTop: 14 }}>
          Linked to “{p.linked.title}”.{" "}
          <button className="pu-clear" disabled={busy} onClick={() => onLink(null)}>Remove the link</button>
        </div>
      )}

      {c.extended && (
        <>
          <div className="sec-title">The contract was extended</div>
          <div className="ct-unset">
            Its end date moved from {fmtDay(c.extended.from)} to {fmtDay(c.extended.to)}. The steps are now
            dated from the new end.
          </div>
        </>
      )}

      {awards.length > 0 && (
        <>
          <div className="sec-title">New contracts from this office</div>
          <ul className="pu-notices">
            {awards.map(({ a, holder }) => (
              <li key={a.id} className="pu-notice">
                <div className="pu-notice-title">
                  {a.url ? <a href={a.url} target="_blank" rel="noreferrer">{a.title || a.award_id} ↗</a> : a.title || a.award_id}
                </div>
                <div className="pu-person-sub">
                  {[
                    a.award_id,
                    holder ? "to the current holder" : a.recipient ? `to ${a.recipient}` : null,
                    fmtMoney(a.obligated),
                    a.start_date && `started ${fmtDay(a.start_date)}`,
                    a.end_date && `ends ${fmtDay(a.end_date)}`,
                  ].filter(Boolean).join(" · ")}
                </div>
                <div className="pu-tags">
                  {a.similar && <span className="pu-tag on">Similar name</span>}
                  {a.likely && !a.similar && <span className="pu-tag">Similar size</span>}
                  {!a.likely && <span className="pu-tag">Much smaller</span>}
                </div>
                <div className="pu-step-acts">
                  <button className="act-btn ghost" disabled={busy} onClick={() => onDismiss(a.id)}>Not related</button>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}

      {c.status === "done" && (
        <>
          <div className="sec-title">Notices from this office that look like it</div>
          {alike.length === 0 ? (
            <div className="ct-unset">None with a name like this contract&apos;s.</div>
          ) : (
            <NoticeList rows={alike} busy={busy} linked={!!p.linked} onLink={onLink} onAddAndLink={onAddAndLink} onDismiss={onDismiss} />
          )}
          {rest.length > 0 && (
            <>
              <button className="pu-more" onClick={() => setShowAll((v) => !v)}>
                {showAll ? "Hide" : "Show"} the other {rest.length} {rest.length === 1 ? "notice" : "notices"} from this
                office for this kind of work
              </button>
              {showAll && (
                <NoticeList rows={rest} busy={busy} linked={!!p.linked} onLink={onLink} onAddAndLink={onAddAndLink} onDismiss={onDismiss} />
              )}
            </>
          )}
        </>
      )}

      {!p.linked && (
        <>
          <div className="sec-title">Already have it in your Pipeline?</div>
          <p className="pu-hint">
            Search by title or solicitation number, then link it. Use this for a request that came to you
            directly and was never on SAM.gov.
          </p>
          <input
            className="pu-search"
            placeholder="Search your Pipeline"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
          />
          {term.trim().length >= 3 && (
            <ul className="pu-notices">
              {hits.isPending ? (
                <li className="ct-unset">Searching…</li>
              ) : (hits.data ?? []).length === 0 ? (
                <li className="ct-unset">Nothing in your Pipeline matches.</li>
              ) : (
                (hits.data ?? []).map((b) => (
                  <li key={b.id} className="pu-notice">
                    <div className="pu-notice-title">{b.title}</div>
                    <div className="pu-person-sub">
                      {[b.solicitation_number, b.agency, b.type, b.response_deadline && `due ${fmtDay(b.response_deadline)}`]
                        .filter(Boolean).join(" · ")}
                    </div>
                    <div className="pu-step-acts">
                      <button className="act-btn" disabled={busy} onClick={() => onLink(b.id)}>Link this bid</button>
                    </div>
                  </li>
                ))
              )}
            </ul>
          )}
        </>
      )}
    </>
  );
}

function NoticeList({
  rows,
  busy,
  linked,
  onLink,
  onAddAndLink,
  onDismiss,
}: {
  rows: PursuitNotice[];
  busy: boolean;
  linked: boolean;
  onLink: (id: string) => void;
  onAddAndLink: (link: string) => void;
  onDismiss: (id: string) => void;
}) {
  return (
    <ul className="pu-notices">
      {rows.map((n) => {
        // Only something still open can be bid on; an award or a justification is information.
        const biddable = n.active && (n.kind === "rebid" || n.kind === "early");
        return (
          <li key={n.id} className="pu-notice">
            <div className="pu-notice-title">
              {n.link ? <a href={n.link} target="_blank" rel="noreferrer">{n.title} ↗</a> : n.title}
            </div>
            <div className="pu-person-sub">
              {[
                n.type,
                n.solicitation_number,
                n.posted_date && `posted ${fmtDay(n.posted_date)}`,
                n.active && n.response_deadline && `due ${fmtDay(n.response_deadline)}`,
                n.awardee && `won by ${n.awardee}`,
              ].filter(Boolean).join(" · ")}
            </div>
            <div className="pu-tags">
              <span className={`pu-tag ${n.kind === "award" ? "warn" : ""}`}>{KIND_WORD[n.kind]}</span>
              <span className="pu-tag">{n.active ? "Open" : "Closed"}</span>
              {n.similar && <span className="pu-tag on">Similar name</span>}
              {n.opportunity_id && <span className="pu-tag">In your Pipeline</span>}
            </div>
            <div className="pu-step-acts">
              {!linked && n.opportunity_id && (
                <button className="act-btn" disabled={busy} onClick={() => onLink(n.opportunity_id!)}>
                  This is the re-bid
                </button>
              )}
              {!linked && !n.opportunity_id && biddable && n.link && (
                <button className="act-btn" disabled={busy} onClick={() => onAddAndLink(n.link!)}>
                  Add to Pipeline and link
                </button>
              )}
              <button className="act-btn ghost" disabled={busy} onClick={() => onDismiss(n.id)}>Not it</button>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function Notes({
  p,
  busy,
  onAdd,
  onDelete,
}: {
  p: Pursuit;
  busy: boolean;
  onAdd: (text: string) => Promise<unknown>;
  onDelete: (id: string) => void;
}) {
  const [text, setText] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const t = text.trim();
    if (!t) return;
    void onAdd(t).then(() => setText("")).catch(() => undefined);
  };
  return (
    <>
      <div className="sec-title first">What you&apos;ve learned</div>
      <form className="pu-note-form" onSubmit={submit}>
        <textarea
          rows={3}
          placeholder="Who you spoke to, what they said, what to do next."
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button className="mini-btn" type="submit" disabled={busy || !text.trim()}>Add note</button>
      </form>
      {p.notes.length === 0 ? (
        <div className="ct-unset">No notes yet.</div>
      ) : (
        <ul className="pu-notes">
          {p.notes.map((n) => (
            <li key={n.id} className="pu-note">
              <div className="pu-note-text">{n.text}</div>
              <div className="pu-person-sub">
                {n.by} · {fmtStamp(n.at)}
                <button className="pu-clear" disabled={busy} onClick={() => onDelete(n.id)}>Delete</button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
