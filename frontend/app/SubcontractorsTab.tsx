"use client";

import CuiNote from "@/app/CuiNote";
import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addSubcontractor,
  editSubcontractor,
  removeSubcontractor,
  retrySubcontractorFolder,
  type AgreementStatus,
  type Opportunity,
  type SubRole,
  type Subcontractor,
  type SubcontractorInput,
  uploadSubcontractorDocs,
} from "@/lib/data";
import { bidPackageQuery, queryKeys, subcontractorFilesQuery, subcontractorsQuery } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";
import { EmailList, useBidEmails } from "./EmailsTab";
import SubcontractorKnown from "./SubcontractorKnown";
import { useAnswerSolo, useTeam } from "./TeamQuestion";

/**
 * The companies teaming with us on this bid. One button adds one; each gets its own tab, its own
 * folder in the bid's storage, and a teaming-agreement status. What is typed here is given to the
 * writers after the solution, so the documents name the same companies doing the same work.
 */

const AGREEMENT: Record<AgreementStatus, string> = {
  not_started: "Not started",
  sent: "Sent",
  in_review: "In review",
  signed: "Signed",
};

type Form = { name: string; uei: string; work: string; contact_name: string; contact_email: string; roles: (SubRole & { _k: string })[]; notes: string };
let seq = 0;
const key = () => `r${++seq}`;
const blank = (): Form => ({ name: "", uei: "", work: "", contact_name: "", contact_email: "", roles: [], notes: "" });
const toForm = (s: Subcontractor): Form => ({
  name: s.name, uei: s.uei ?? "", work: s.work ?? "", contact_name: s.contact_name ?? "", contact_email: s.contact_email ?? "",
  roles: (s.roles ?? []).map((r) => ({ ...r, _k: key() })), notes: s.notes ?? "",
});
const toInput = (f: Form): SubcontractorInput => ({
  name: f.name, uei: f.uei, work: f.work, contact_name: f.contact_name, contact_email: f.contact_email, notes: f.notes,
  roles: f.roles.filter((r) => r.title.trim()).map((r) => ({ title: r.title.trim(), people: Math.max(1, Math.round(r.people) || 1) })),
});

export function SubcontractorsTab({ opp }: { opp: Opportunity }) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  const { data: subs, isLoading } = useQuery(subcontractorsQuery(opp.id));
  const { data: pkg } = useQuery(bidPackageQuery(opp.id));
  const [picked, setPicked] = useState<string | null>(null);
  // "new" while the add form is open, a subcontractor's id while it is being changed.
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState<Form>(blank);
  // Their documents, picked while adding them: uploaded right after the company is saved.
  const [files, setFiles] = useState<File[]>([]);
  const picker = useRef<HTMLInputElement>(null);

  const team = useTeam(opp);
  const solo = useAnswerSolo(opp);
  const list = subs ?? [];
  const current = list.find((s) => s.id === picked) ?? list[0] ?? null;
  const written = (pkg?.written ?? 0) > 0;

  const fail = (e: unknown, fallback: string) => {
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
    toast(typeof detail === "string" ? detail : fallback);
  };
  // Adding or changing a subcontractor makes folders and files in the bid's storage, so the
  // documents column is read again too: it kept saying "no folder yet" after one was made.
  const refresh = () => {
    qc.invalidateQueries({ queryKey: queryKeys.sharePointFiles(opp.id) });
    return qc.invalidateQueries({ queryKey: queryKeys.subcontractors(opp.id) });
  };

  const save = useMutation({
    mutationFn: async () => {
      if (editing !== "new") return { sub: await editSubcontractor(opp.id, editing!, toInput(form)), note: "Saved." };
      const sub = await addSubcontractor(opp.id, toInput(form));
      if (!files.length) return { sub, note: `${sub.name} added to this bid.` };
      // The company is saved either way; a failed upload is said, and can be tried again on its tab.
      try {
        const r = await uploadSubcontractorDocs(opp.id, sub.id, files);
        const kept = r.saved.length;
        return { sub, note: r.refused.length
          ? `${sub.name} added. ${kept} of ${files.length} documents were saved; the rest could not be.`
          : `${sub.name} added with ${kept} ${kept === 1 ? "document" : "documents"}. Collecct is reading them now.` };
      } catch (e) {
        const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
        return { sub, note: `${sub.name} added, but the documents were not saved. ${typeof detail === "string" ? detail : "Upload them again from its tab."}` };
      }
    },
    onSuccess: ({ sub: s, note }) => {
      toast(note);
      setFiles([]);
      setPicked(s.id);
      setEditing(null);
      refresh();
    },
    onError: (e) => fail(e, "Couldn't save this just now. Try again."),
  });
  const setAgreement = useMutation({
    mutationFn: (v: { id: string; agreement: AgreementStatus }) => editSubcontractor(opp.id, v.id, { agreement: v.agreement }),
    onSuccess: refresh,
    onError: (e) => fail(e, "Couldn't save this just now. Try again."),
  });
  const remove = useMutation({
    mutationFn: (id: string) => removeSubcontractor(opp.id, id),
    onSuccess: () => { setPicked(null); refresh(); },
    onError: (e) => fail(e, "Couldn't remove this just now. Try again."),
  });
  const folder = useMutation({
    mutationFn: (id: string) => retrySubcontractorFolder(opp.id, id),
    onSuccess: refresh,
    onError: (e) => fail(e, "Couldn't make the folder just now. Try again."),
  });

  const open = (id: string | null) => {
    setForm(id ? toForm(list.find((s) => s.id === id)!) : blank());
    setFiles([]);
    setEditing(id ?? "new");
  };

  if (isLoading) return <p className="req-muted">Loading…</p>;

  return (
    <div className="soln subc">
      <div className="req-head">
        <div className="subc-tabs" role="tablist" aria-label="Subcontractors on this bid">
          {list.map((s) => (
            <button
              key={s.id}
              type="button"
              role="tab"
              aria-selected={!editing && current?.id === s.id}
              className={`subc-tab${!editing && current?.id === s.id ? " on" : ""}`}
              onClick={() => { setEditing(null); setPicked(s.id); }}
            >
              {s.name}
            </button>
          ))}
        </div>
        {editing !== "new" && list.length > 0 && (
          <button type="button" className="mini-btn" onClick={() => open(null)}>
            Add a subcontractor
          </button>
        )}
      </div>

      {written && list.length > 0 && !editing && (
        <p className="req-detail soln-hint">
          The documents are written from the solution and this list together. If you change who is on the team, the next
          &ldquo;Write the documents&rdquo; rewrites them to match.
        </p>
      )}

      {editing ? (
        <form
          className="subc-form"
          onSubmit={(e) => { e.preventDefault(); if (form.name.trim()) save.mutate(); }}
        >
          <label className="req-field soln-field">
            Company name
            <input className="soln-input" value={form.name} maxLength={120} autoFocus required
              onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </label>
          <label className="req-field soln-field">
            Their UEI, if you know it (the 12-character SAM.gov ID; leave empty and Collecct looks them up by name)
            <input className="soln-input subc-uei" value={form.uei} maxLength={20}
              onChange={(e) => setForm({ ...form, uei: e.target.value })} />
          </label>
          <label className="req-field soln-field">
            What they will do on this bid
            <textarea className="soln-input" rows={3} value={form.work} maxLength={2000}
              onChange={(e) => setForm({ ...form, work: e.target.value })} />
          </label>
          <div className="subc-two">
            <label className="req-field soln-field">
              Contact person
              <input className="soln-input" value={form.contact_name} maxLength={120}
                onChange={(e) => setForm({ ...form, contact_name: e.target.value })} />
            </label>
            <label className="req-field soln-field">
              Contact email
              <input className="soln-input" type="email" value={form.contact_email} maxLength={200}
                onChange={(e) => setForm({ ...form, contact_email: e.target.value })} />
            </label>
          </div>
          <div className="req-field soln-field">
            The people they bring
            <div className="soln-lines-edit">
              {form.roles.map((r, i) => (
                <div key={r._k} className="soln-line-edit">
                  <input className="soln-input subc-count" type="number" min={1} max={500} aria-label="How many" value={r.people}
                    onChange={(e) => setForm({ ...form, roles: form.roles.map((x, j) => (j === i ? { ...x, people: Number(e.target.value) } : x)) })} />
                  <input className="soln-input" aria-label="Role" placeholder="Role, for example Network Engineer" value={r.title} maxLength={120}
                    onChange={(e) => setForm({ ...form, roles: form.roles.map((x, j) => (j === i ? { ...x, title: e.target.value } : x)) })} />
                  <button type="button" className="sel-link soln-remove"
                    onClick={() => setForm({ ...form, roles: form.roles.filter((_, j) => j !== i) })}>
                    Remove
                  </button>
                </div>
              ))}
            </div>
            <button type="button" className="mini-btn soln-add"
              onClick={() => setForm({ ...form, roles: [...form.roles, { title: "", people: 1, _k: key() }] })}>
              Add a role
            </button>
          </div>
          <label className="req-field soln-field">
            Notes about them
            <textarea className="soln-input" rows={3} value={form.notes} maxLength={4000}
              placeholder="What you know about this company: what they are good at, work you have done together."
              onChange={(e) => setForm({ ...form, notes: e.target.value })} />
            <span className="req-muted subc-up-note">
              The writers read this. It is also saved as a text file in their folder.
            </span>
          </label>
          {editing === "new" && (
            <div className="req-field soln-field">
              Their documents
              <p className="req-muted subc-up-note">
                Capability statement, past performance, resumes, certificates. Collecct saves them in this
                subcontractor&rsquo;s folder and reads them, so the writers can use what is in them.
              </p>
              <CuiNote />
              <input ref={picker} type="file" multiple hidden
                accept=".pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.txt,.md"
                onChange={(e) => {
                  const more = Array.from(e.target.files ?? []);
                  e.target.value = "";
                  setFiles((old) => [...old, ...more.filter((f) => !old.some((o) => o.name === f.name && o.size === f.size))].slice(0, 20));
                }} />
              {files.length > 0 && (
                <ul className="subc-up-list">
                  {files.map((f, i) => (
                    <li key={`${f.name}-${f.size}`}>
                      <span className="subc-up-name">{f.name}</span>
                      <button type="button" className="mini-btn" aria-label={`Remove ${f.name}`}
                        onClick={() => setFiles(files.filter((_, j) => j !== i))}>Remove</button>
                    </li>
                  ))}
                </ul>
              )}
              <button type="button" className="mini-btn soln-add" onClick={() => picker.current?.click()}>
                {files.length ? "Choose more files" : "Choose files"}
              </button>
            </div>
          )}
          <div className="req-head-actions">
            <button type="submit" className="btn primary" disabled={save.isPending || !form.name.trim()}>
              {save.isPending ? (files.length ? "Saving and uploading…" : "Saving…") : editing === "new" ? "Add to this bid" : "Save changes"}
            </button>
            <button type="button" className="btn" onClick={() => setEditing(null)}>Cancel</button>
          </div>
        </form>
      ) : current ? (
        <SubCard
          opp={opp}
          sub={current}
          onEdit={() => open(current.id)}
          onAgreement={(a) => setAgreement.mutate({ id: current.id, agreement: a })}
          onRemove={() => {
            if (window.confirm(`Take ${current.name} off this bid? Its folder and the files in it stay where they are.`)) remove.mutate(current.id);
          }}
          onFolder={() => folder.mutate(current.id)}
          folderBusy={folder.isPending}
        />
      ) : (
        <div className="req-empty">
          <p className="soln-offer">Are you teaming with anyone on this bid?</p>
          <p className="req-muted">
            {team.solo
              ? "You said no: this bid is just your company. If that changes, add the company here before the documents are written."
              : "Add the companies you are working with before anything is written. Each gets its own folder for the teaming agreement, and the documents and the price will name them for the work you give them."}
          </p>
          <div className="req-head-actions">
            <button type="button" className="btn primary" onClick={() => open(null)}>{team.solo ? "Add a subcontractor" : "Yes, add a subcontractor"}</button>
            {!team.solo && (
              <button type="button" className="btn" disabled={solo.isPending} onClick={() => solo.mutate(true)}>
                No, just us
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function SubCard({ opp, sub, onEdit, onAgreement, onRemove, onFolder, folderBusy }: {
  opp: Opportunity; sub: Subcontractor; onEdit: () => void; onAgreement: (a: AgreementStatus) => void;
  onRemove: () => void; onFolder: () => void; folderBusy: boolean;
}) {
  const hasFolder = !!sub.folder?.id;
  // The folder is made just after the subcontractor is saved. If it still isn't there a minute
  // later, that attempt died: offer to try again instead of waiting for ever.
  const stuck = !hasFolder && !sub.folder_note && (!sub.created_at || Date.now() - new Date(sub.created_at).getTime() > 60_000);
  const folderNote = sub.folder_note ?? (stuck ? "This subcontractor has no folder yet." : null);
  const { data: files, isLoading } = useQuery({ ...subcontractorFilesQuery(opp.id, sub.id), enabled: hasFolder });
  const docs = (files?.files ?? []).filter((f) => !f.is_folder);
  const { data: mail } = useBidEmails(opp.id);
  const theirs = (mail?.emails ?? []).filter((m) => m.subcontractor_id === sub.id);
  return (
    <div className="subc-card">
      <div className="req-head">
        <h3 className="subc-name">{sub.name}</h3>
        <div className="req-head-actions">
          <button type="button" className="mini-btn" onClick={onEdit}>Change</button>
          <button type="button" className="sel-link soln-remove" onClick={onRemove}>Remove</button>
        </div>
      </div>

      <label className="req-field soln-field subc-agreement">
        Teaming agreement
        <select className="soln-input" value={sub.agreement} onChange={(e) => onAgreement(e.target.value as AgreementStatus)}>
          {(Object.keys(AGREEMENT) as AgreementStatus[]).map((k) => <option key={k} value={k}>{AGREEMENT[k]}</option>)}
        </select>
      </label>

      <dl className="subc-facts">
        <dt>Does</dt>
        <dd>{sub.work || <span className="req-muted">Not written yet</span>}</dd>
        <dt>Contact</dt>
        <dd>
          {sub.contact_name || sub.contact_email
            ? <>{sub.contact_name}{sub.contact_name && sub.contact_email ? ", " : ""}{sub.contact_email && <a href={`mailto:${sub.contact_email}`}>{sub.contact_email}</a>}</>
            : <span className="req-muted">None yet</span>}
        </dd>
        <dt>Brings</dt>
        <dd>
          {sub.roles?.length
            ? sub.roles.map((r) => (r.people > 1 ? `${r.people} ${r.title}` : r.title)).join(", ")
            : <span className="req-muted">No roles listed</span>}
        </dd>
        {sub.notes && (<><dt>Notes</dt><dd>{sub.notes}</dd></>)}
      </dl>

      {/* Keyed by company: switching tabs must not show the last company's files while this one's load. */}
      <SubcontractorKnown key={sub.id} opp={opp} sub={sub} />

      <div className="soln-section">
        <div className="req-head">
          <span className="soln-sub subc-files-title">Everything in their folder</span>
          {hasFolder && sub.folder?.web_url && (
            <a className="sel-link" href={sub.folder.web_url} target="_blank" rel="noreferrer">Open folder</a>
          )}
        </div>
        {!hasFolder ? (
          folderNote ? (
            <div className="req-empty">
              <p className="req-muted">{folderNote}</p>
              <button type="button" className="mini-btn" disabled={folderBusy} onClick={onFolder}>
                {folderBusy ? "Trying…" : "Try again"}
              </button>
            </div>
          ) : <p className="req-muted">Making this subcontractor&rsquo;s folder…</p>
        ) : isLoading ? (
          <p className="req-muted">Loading…</p>
        ) : files?.note ? (
          <p className="req-muted">{files.note}</p>
        ) : docs.length === 0 ? (
          <p className="req-muted">
            Nothing here yet. Files you upload above land here, and so does anything put in the folder directly.
          </p>
        ) : (
          <ul className="subc-files">
            {docs.map((f) => (
              <li key={f.id}>
                <a href={f.edit_url ?? f.web_url ?? "#"} target="_blank" rel="noreferrer">{f.name}</a>
                {f.modified && <span className="req-muted">{new Date(f.modified).toLocaleDateString()}</span>}
              </li>
            ))}
          </ul>
        )}
      </div>
      {theirs.length > 0 && (
        <div className="soln-section">
          <span className="soln-sub subc-files-title">Your emails with {sub.name} on this bid</span>
          <EmailList oppId={opp.id} emails={theirs} />
        </div>
      )}
    </div>
  );
}
