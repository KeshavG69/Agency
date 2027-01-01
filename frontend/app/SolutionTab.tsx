"use client";

import { useEffect, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  buildSolution,
  saveSolution,
  type BidPackage,
  type Opportunity,
  type PlanMaturity,
  type PlanSource,
  type SolutionPlan,
} from "@/lib/data";
import { bidPackageQuery, queryKeys } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";
import { useTeamGate } from "./TeamQuestion";

/**
 * The bid's solution: what we offer, how, with whom and by when. It is the one plan every
 * document is written from, so it is shown (and can be changed) before anything is written.
 * A fact about the company shows the library file words that prove it; the server checked them.
 */

// A row being edited: `_i` is its place in the saved plan (so the server keeps its proof); a row
// the person added has none. `_k` only keys the list on screen.
type Row<T> = T & { _i?: number; _k: string };
type Draft = {
  offer: string;
  doubt: string;
  themes: string[];
  schedule: string[];
  risks: string[];
  decisions: string[];
  never_say: string[];
  areas: Row<SolutionPlan["areas"][number]>[];
  products: Row<SolutionPlan["products"][number]>[];
  innovations: Row<SolutionPlan["innovations"][number]>[];
  targets: Row<SolutionPlan["targets"][number]>[];
  savings: Row<SolutionPlan["savings"][number]>[];
  people: Row<SolutionPlan["people"][number]>[];
  references: Row<SolutionPlan["references"][number]>[];
  methods: Row<SolutionPlan["methods"][number]>[];
  company_facts: Row<PlanSource>[];
};
type ListKey = "areas" | "products" | "innovations" | "targets" | "savings" | "people" | "references" | "methods" | "company_facts";
type LinesKey = "themes" | "schedule" | "risks" | "decisions" | "never_say";

const tag = <T,>(list: T[] | undefined): Row<T>[] => (list ?? []).map((x, i) => ({ ...x, _i: i, _k: `s${i}` }));

function toDraft(p: SolutionPlan): Draft {
  return {
    offer: p.offer ?? "",
    doubt: p.doubt ?? "",
    themes: [...(p.themes ?? [])],
    schedule: [...(p.schedule ?? [])],
    risks: [...(p.risks ?? [])],
    decisions: [...(p.decisions ?? [])],
    never_say: [...(p.never_say ?? [])],
    areas: tag(p.areas),
    products: tag(p.products),
    innovations: tag(p.innovations),
    targets: tag(p.targets),
    savings: tag(p.savings),
    people: tag(p.people),
    references: tag(p.references),
    methods: tag(p.methods),
    company_facts: tag(p.company_facts),
  };
}

/**
 * Only the sections the person changed. An untouched section is not sent at all, so its wording
 * stays exactly as saved: any change to the plan makes the next build rewrite every document.
 */
function changedSections(d: Draft, saved: SolutionPlan): Record<string, unknown> {
  const now = toPayload(d);
  const before = toPayload(toDraft(saved));
  return Object.fromEntries(Object.entries(now).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(before[k])));
}

/** What is sent: wording for the rows a person may reword, and only "still here" for proven ones. */
function toPayload(d: Draft): Record<string, unknown> {
  const at = (r: { _i?: number }) => (r._i === undefined ? {} : { _i: r._i });
  return {
    offer: d.offer,
    doubt: d.doubt,
    themes: d.themes,
    schedule: d.schedule,
    risks: d.risks,
    decisions: d.decisions,
    never_say: d.never_say,
    areas: d.areas.map((r) => ({ ...at(r), name: r.name, approach: r.approach })),
    innovations: d.innovations.map((r) => ({
      ...at(r), name: r.name, problem: r.problem, how: r.how, different: r.different,
      government_sees: r.government_sees, live_by: r.live_by, fallback: r.fallback, measure: r.measure,
    })),
    targets: d.targets.map((r) => ({ ...at(r), outcome: r.outcome, target: r.target, by_when: r.by_when, measured_by: r.measured_by })),
    people: d.people.map((r) => ({ ...at(r), role: r.role, name: r.name ?? "", why: r.why })),
    products: d.products.map((r) => ({ ...at(r), fits: r.fits })),
    savings: d.savings.map(at),
    references: d.references.map(at),
    methods: d.methods.map(at),
    company_facts: d.company_facts.map(at),
  };
}

const MATURITY: Record<PlanMaturity, string> = {
  fielded: "In use on a contract today",
  proposed: "Offered or piloted before",
  new: "New for this bid",
};
const BASIS = { solicitation: "Set by the solicitation", company: "From your record", proposed: "Proposed by us" } as const;

let added = 0;

export default function SolutionTab({ opp }: { opp: Opportunity }) {
  const toast = useToastStore((s) => s.push);
  const teamGate = useTeamGate(opp); // the solution names the team, so the team is asked first
  const qc = useQueryClient();
  const q = useQuery(bidPackageQuery(opp.id));
  const [draft, setDraft] = useState<Draft | null>(null);

  const fail = (fallback: string) => (e: unknown) => {
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
    toast(detail ?? fallback);
  };
  const keep = (p: BidPackage) => qc.setQueryData(queryKeys.bidPackage(opp.id), p);
  const build = useMutation({
    mutationFn: (fresh: boolean) => buildSolution(opp.id, fresh),
    onSuccess: keep,
    onError: fail("Couldn't start the solution — try again."),
  });
  const save = useMutation({
    mutationFn: (changes: Record<string, unknown>) => saveSolution(opp.id, changes),
    onSuccess: (p) => {
      keep(p);
      setDraft(null);
      toast("Solution saved.");
    },
    onError: fail("Couldn't save the changes — try again."),
  });

  // Settling the plan also settles the list of documents, so read the checklist again when a
  // new plan lands: its count must not wait for the build to change.
  const builtAt = q.data?.plan_built_at;
  useEffect(() => {
    if (builtAt) qc.invalidateQueries({ queryKey: queryKeys.requirements(opp.id) });
  }, [builtAt, opp.id, qc]);

  if (q.isLoading) return <p className="req-muted">Loading…</p>;
  const pkg = q.data;
  const plan = pkg?.plan;
  const settling = pkg?.plan_status === "building" || build.isPending;
  const writing = pkg?.status === "building";
  const hasDrafts = (pkg?.written ?? 0) > 0 || (pkg?.grades ?? []).length > 0;

  if (!plan) {
    return (
      <div className="req-empty">
        {settling || writing ? (
          <p className="req-muted">
            {settling ? pkg?.plan_stage ?? "Starting" : "Settling the solution as part of writing the documents"}…
            This takes a few minutes. You can leave this page.
          </p>
        ) : (
          <>
            <p className="req-muted">
              {pkg?.plan_status === "failed" && pkg.plan_error
                ? pkg.plan_error
                : "Decide what you offer before anything is written: the approach, the new ideas, the targets, the timeline, the team and the past contracts to cite. Collecct works it out from the solicitation and your library, and every document is then written from it."}
            </p>
            <button className="btn primary" onClick={() => teamGate(() => build.mutate(false))}>
              {pkg?.plan_status === "failed" ? "Try again" : "Build the solution"}
            </button>
          </>
        )}
      </div>
    );
  }

  const d = draft;
  const editing = !!d;
  const busy = settling || writing;

  // ---- editing helpers (no-ops when not editing) ----
  const put = <K extends keyof Draft>(k: K, v: Draft[K]) => setDraft((x) => (x ? { ...x, [k]: v } : x));
  const patch = (k: ListKey, key: string, fields: Record<string, unknown>) =>
    setDraft((x) => (x ? { ...x, [k]: (x[k] as Row<object>[]).map((r) => (r._k === key ? { ...r, ...fields } : r)) } : x));
  const drop = (k: ListKey, key: string) =>
    setDraft((x) => (x ? { ...x, [k]: (x[k] as Row<object>[]).filter((r) => r._k !== key) } : x));
  const add = (k: ListKey, row: object) =>
    setDraft((x) => (x ? { ...x, [k]: [...(x[k] as Row<object>[]), { ...row, _k: `n${++added}` }] } : x));

  const lines = (k: LinesKey, addLabel: string) =>
    editing ? (
      <LinesEditor value={d[k]} onChange={(v) => put(k, v)} addLabel={addLabel} />
    ) : (
      <ul className="soln-lines">{(plan[k] ?? []).map((t, i) => <li key={i}>{t}</li>)}</ul>
    );
  const removeBtn = (k: ListKey, key: string, label = "Remove") => (
    <button className="sel-link soln-remove" onClick={() => drop(k, key)}>{label}</button>
  );

  const areas = editing ? d.areas : tag(plan.areas);
  const innovations = editing ? d.innovations : tag(plan.innovations);
  const targets = editing ? d.targets : tag(plan.targets);
  const people = editing ? d.people : tag(plan.people);
  const products = editing ? d.products : tag(plan.products);
  const references = editing ? d.references : tag(plan.references);
  const methods = editing ? d.methods : tag(plan.methods);
  const facts = editing ? d.company_facts : tag(plan.company_facts);
  const savings = editing ? d.savings : tag(plan.savings);
  const fit = products.filter((x) => x.fits);
  const unfit = products.filter((x) => !x.fits);
  const dropped = pkg?.plan_dropped ?? [];

  return (
    <div className="soln">
      <div className="req-head">
        <div className="req-progress">
          <span className="req-count">
            {plan.areas?.length ?? 0} areas · {plan.innovations?.length ?? 0} new ideas · {plan.targets?.length ?? 0} targets
          </span>
          {settling && <span className="req-muted">{pkg?.plan_stage ?? "Starting"}… the solution below is the last one.</span>}
          {writing && <span className="req-muted">Documents are being written from this solution.</span>}
          {!busy && pkg?.plan_status === "failed" && pkg.plan_error && <span className="req-flag">{pkg.plan_error}</span>}
          {!busy && !editing && pkg?.plan_edited_at && <span className="req-muted">Changed by your team.</span>}
        </div>
        {!editing && (
          <div className="req-head-actions">
            <button
              className="sel-link"
              disabled={busy}
              title="Works out a new solution from the solicitation and your library. Use after the library changes."
              onClick={() => {
                if (window.confirm(
                  "Build a new solution? Changes your team made to this one are replaced" +
                    (hasDrafts ? ", and the documents already written will be rewritten from the new one at the next update." : "."),
                ))
                  build.mutate(true);
              }}
            >
              Build a new one
            </button>
            <button className="mini-btn" disabled={busy} onClick={() => setDraft(toDraft(plan))}>
              Change
            </button>
          </div>
        )}
      </div>

      {editing && (
        <div className="soln-savebar">
          <span>
            {hasDrafts
              ? "The documents already written stay as they are for now. The next Update under What to submit rewrites them from this solution, which replaces edits made to those drafts and uses AI credit."
              : "Every document will be written from the solution as you save it."}
          </span>
          <div className="req-row-actions">
            <button className="btn" disabled={save.isPending} onClick={() => setDraft(null)}>Cancel</button>
            <button
              className="btn primary"
              disabled={save.isPending}
              onClick={() => {
                const changes = changedSections(d, plan);
                // Nothing changed: leave the plan alone, so no document is rewritten for it.
                if (Object.keys(changes).length === 0) return setDraft(null);
                save.mutate(changes);
              }}
            >
              {save.isPending ? "Saving…" : "Save changes"}
            </button>
          </div>
        </div>
      )}

      <Section title="What we offer">
        {editing ? (
          <Text value={d.offer} onChange={(v) => put("offer", v)} label="The offer, in one sentence" rows={2} />
        ) : (
          <p className="soln-offer">{plan.offer}</p>
        )}
        <h4 className="soln-sub">What the customer is counting on</h4>
        {lines("themes", "Add a theme")}
      </Section>

      <Section title="How we will do it" hint="One approach for each thing the solicitation asks for.">
        <ul className="soln-list">
          {areas.map((a) => (
            <li key={a._k}>
              {editing ? (
                <>
                  <Text value={a.name} onChange={(v) => patch("areas", a._k, { name: v })} label="Area" rows={1} />
                  <Text value={a.approach} onChange={(v) => patch("areas", a._k, { approach: v })} label="Approach" rows={4} />
                  {removeBtn("areas", a._k)}
                </>
              ) : (
                <>
                  <b>{a.name}</b>
                  <span>{a.approach}</span>
                </>
              )}
            </li>
          ))}
        </ul>
        {editing && <AddBtn onClick={() => add("areas", { name: "", approach: "" })}>Add an area</AddBtn>}
      </Section>

      {(fit.length > 0 || unfit.length > 0) && (
        <Section title="Your own products" hint="A product is in the offer only when it does something this solicitation asks for.">
          <ul className="soln-list">
            {fit.map((x) => (
              <li key={x._k}>
                <b>
                  {x.name} <Badge>{MATURITY[x.maturity] ?? x.maturity}</Badge>
                </b>
                <span>{x.does}</span>
                {x.role && <span>Its part in the offer: {x.role}</span>}
                {x.requirement && <span className="req-quote">Asked for: “{x.requirement}”</span>}
                <Proof s={x.source} />
                {editing && (
                  <button className="sel-link soln-remove" onClick={() => patch("products", x._k, { fits: false, why_not: "Left out of this offer by your team." })}>
                    Leave out of the offer
                  </button>
                )}
              </li>
            ))}
          </ul>
          {unfit.length > 0 && (
            <>
              <h4 className="soln-sub">Left out of this bid</h4>
              <ul className="soln-lines">
                {unfit.map((x) => (
                  <li key={x._k}>
                    {x.name}: {x.why_not || "does not match what this solicitation asks for"}
                  </li>
                ))}
              </ul>
            </>
          )}
        </Section>
      )}

      <Section title="New ideas" hint="What we do that another bidder would not. The same ideas appear in every document.">
        <ul className="soln-list">
          {innovations.map((n) => (
            <li key={n._k}>
              {editing ? (
                <>
                  {n.maturity === "fielded" && n._i !== undefined && (
                    <span className="req-detail">
                      Your library proves this idea as it is worded now. If you reword it, it is shown as offered
                      before, not as in use today.
                    </span>
                  )}
                  <Text value={n.name} onChange={(v) => patch("innovations", n._k, { name: v })} label="Name" rows={1} />
                  <Text value={n.problem} onChange={(v) => patch("innovations", n._k, { problem: v })} label="The customer's problem it ends" rows={2} />
                  <Text value={n.how} onChange={(v) => patch("innovations", n._k, { how: v })} label="How it works" rows={3} />
                  <Text value={n.different} onChange={(v) => patch("innovations", n._k, { different: v })} label="What is different" rows={2} />
                  <Text value={n.government_sees} onChange={(v) => patch("innovations", n._k, { government_sees: v })} label="What the government sees" rows={2} />
                  <Text value={n.live_by} onChange={(v) => patch("innovations", n._k, { live_by: v })} label="In use by" rows={1} />
                  <Text value={n.fallback} onChange={(v) => patch("innovations", n._k, { fallback: v })} label="If it fails" rows={2} />
                  <Text value={n.measure} onChange={(v) => patch("innovations", n._k, { measure: v })} label="The number that shows it worked" rows={1} />
                  {removeBtn("innovations", n._k)}
                </>
              ) : (
                <>
                  <b>
                    {n.name} <Badge>{MATURITY[n.maturity] ?? n.maturity}</Badge>
                  </b>
                  <Fact label="Problem it ends" text={n.problem} />
                  <Fact label="How it works" text={n.how} />
                  <Fact label="What is different" text={n.different} />
                  <Fact label="The government sees" text={n.government_sees} />
                  <Fact label="In use by" text={n.live_by} />
                  <Fact label="If it fails" text={n.fallback} />
                  <Fact label="Measured by" text={n.measure} />
                  <Proof s={n.source} />
                </>
              )}
            </li>
          ))}
        </ul>
        {editing && (
          <AddBtn onClick={() => add("innovations", { name: "", problem: "", how: "", different: "", government_sees: "", live_by: "", fallback: "", measure: "", maturity: "new" })}>
            Add an idea
          </AddBtn>
        )}
      </Section>

      <Section title="Targets we commit to" hint="The same numbers in every document.">
        <ul className="soln-list">
          {targets.map((t) => (
            <li key={t._k}>
              {editing ? (
                <>
                  <Text value={t.outcome} onChange={(v) => patch("targets", t._k, { outcome: v })} label="Outcome" rows={1} />
                  <Text value={t.target} onChange={(v) => patch("targets", t._k, { target: v })} label="Target (a number)" rows={1} />
                  <Text value={t.by_when} onChange={(v) => patch("targets", t._k, { by_when: v })} label="By when" rows={1} />
                  <Text value={t.measured_by} onChange={(v) => patch("targets", t._k, { measured_by: v })} label="Measured by" rows={1} />
                  {removeBtn("targets", t._k)}
                </>
              ) : (
                <>
                  <b>
                    {t.outcome}: {t.target} <Badge>{BASIS[t.basis] ?? t.basis}</Badge>
                  </b>
                  {(t.by_when || t.measured_by) && (
                    <span>
                      {t.by_when}
                      {t.by_when && t.measured_by ? " · " : ""}
                      {t.measured_by && `measured by ${t.measured_by}`}
                    </span>
                  )}
                  {t.basis === "proposed" && t.reasoning && <span className="req-detail">Why it is reachable: {t.reasoning}</span>}
                </>
              )}
            </li>
          ))}
        </ul>
        {editing && <AddBtn onClick={() => add("targets", { outcome: "", target: "", by_when: "", measured_by: "", basis: "proposed", reasoning: "" })}>Add a target</AddBtn>}
      </Section>

      {savings.length > 0 && (
        <Section title="Where time or cost is saved" hint="The working only. No prices.">
          <ul className="soln-list">
            {savings.map((s) => (
              <li key={s._k}>
                <b>{s.what}</b>
                <span>{s.arithmetic}</span>
                {s.assumptions?.length > 0 && <span className="req-detail">Assumes: {s.assumptions.join("; ")}</span>}
                {editing && removeBtn("savings", s._k, "Leave out")}
              </li>
            ))}
          </ul>
        </Section>
      )}

      <Section title="Timeline" hint="The timing of each step is the same in every document.">
        {lines("schedule", "Add a step")}
      </Section>

      <Section title="The team" hint="A person is named only when your library shows someone who fits the role.">
        <ul className="soln-list">
          {people.map((p) => (
            <li key={p._k}>
              {editing ? (
                <>
                  <Text value={p.role} onChange={(v) => patch("people", p._k, { role: v })} label="Role" rows={1} />
                  <Text value={p.name ?? ""} onChange={(v) => patch("people", p._k, { name: v })} label="Name (leave empty if not decided)" rows={1} />
                  {removeBtn("people", p._k)}
                </>
              ) : (
                <>
                  <b>
                    {p.role}: {p.name || <span className="soln-open">not named yet</span>}
                    {p.name && !p.source?.verified && <Badge>Named by your team</Badge>}
                  </b>
                  {p.why && <span>{p.why}</span>}
                  <Proof s={p.source} />
                </>
              )}
            </li>
          ))}
        </ul>
        {editing && <AddBtn onClick={() => add("people", { role: "", name: "", why: "" })}>Add a role</AddBtn>}
      </Section>

      <Section title="Past contracts to cite" hint="Used only where the solicitation allows past performance.">
        {references.length === 0 && <p className="req-muted">None proven in your library for this bid.</p>}
        <ul className="soln-list">
          {references.map((r) => (
            <li key={r._k}>
              <b>
                {r.name}
                {r.contract_number ? ` (${r.contract_number})` : ""}
              </b>
              <span>{[r.customer, r.value, r.period, r.rating && `rating: ${r.rating}`].filter(Boolean).join(" · ")}</span>
              <span>{r.why_relevant}</span>
              {r.facts.map((f, i) => (
                <Proof key={i} s={f} text={f.text} />
              ))}
              {editing && removeBtn("references", r._k, "Don't cite this one")}
            </li>
          ))}
        </ul>
      </Section>

      {methods.length > 0 && (
        <Section title="Your company's own terms" hint="Written exactly like this, every time.">
          <ul className="soln-list">
            {methods.map((m) => (
              <li key={m._k}>
                <b>{m.name}</b>
                <span>{m.meaning}</span>
                <Proof s={m.source} />
                {editing && removeBtn("methods", m._k, "Leave out")}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {facts.length > 0 && (
        <Section title="Company facts">
          <ul className="soln-list">
            {facts.map((f) => (
              <li key={f._k}>
                <Proof s={f} text={f.text} />
                {editing && removeBtn("company_facts", f._k, "Leave out")}
              </li>
            ))}
          </ul>
        </Section>
      )}

      <Section title="The doubt an evaluator will have, and our answer">
        {editing ? (
          <Text value={d.doubt} onChange={(v) => put("doubt", v)} label="Doubt and answer" rows={3} />
        ) : (
          <p className="soln-text">{plan.doubt || "None noted."}</p>
        )}
      </Section>

      <Section title="Risks and how we handle them">{lines("risks", "Add a risk")}</Section>

      <Section title="Only your company can decide" hint="Left as blanks in the documents, never stated as done.">
        {lines("decisions", "Add a decision")}
      </Section>

      <Section title="What the documents must not say">{lines("never_say", "Add a line")}</Section>

      {dropped.length > 0 && !editing && (
        <Section title="Left out because your library does not prove it" hint="Add the document that proves it on the Library page, then build a new solution.">
          <ul className="soln-lines">{dropped.map((t, i) => <li key={i}>{t}</li>)}</ul>
        </Section>
      )}
    </div>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="cap-area soln-section">
      <h3 className="cap-area-name">{title}</h3>
      {hint && <p className="req-detail soln-hint">{hint}</p>}
      {children}
    </section>
  );
}

function Badge({ children }: { children: ReactNode }) {
  return <span className="req-limit soln-badge">{children}</span>;
}

function Fact({ label, text }: { label: string; text?: string }) {
  if (!text) return null;
  return (
    <span>
      <span className="soln-label">{label}:</span> {text}
    </span>
  );
}

/** A proven fact, with the library's own words behind a click. Nothing shows for an unproven one. */
function Proof({ s, text }: { s?: PlanSource | null; text?: string }) {
  const [open, setOpen] = useState(false);
  if (!s?.verified) return text ? <span>{text}</span> : null;
  return (
    <span className="soln-proof">
      {text && <span>{text} </span>}
      <button className="sel-link" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {open ? "Hide proof" : "Proven in your library"}
      </button>
      {open && <span className="req-quote">“{s.quote}”</span>}
    </span>
  );
}

function Text({ value, onChange, label, rows }: { value: string; onChange: (v: string) => void; label: string; rows: number }) {
  return (
    <label className="req-field soln-field">
      {label}
      <textarea className="soln-input" rows={rows} value={value} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}

function AddBtn({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <button className="mini-btn soln-add" onClick={onClick}>
      {children}
    </button>
  );
}

function LinesEditor({ value, onChange, addLabel }: { value: string[]; onChange: (v: string[]) => void; addLabel: string }) {
  return (
    <div className="soln-lines-edit">
      {value.map((t, i) => (
        <div key={i} className="soln-line-edit">
          <textarea
            className="soln-input"
            rows={2}
            value={t}
            aria-label={`Line ${i + 1}`}
            onChange={(e) => onChange(value.map((x, j) => (j === i ? e.target.value : x)))}
          />
          <button className="sel-link soln-remove" onClick={() => onChange(value.filter((_, j) => j !== i))}>
            Remove
          </button>
        </div>
      ))}
      <AddBtn onClick={() => onChange([...value, ""])}>{addLabel}</AddBtn>
    </div>
  );
}
