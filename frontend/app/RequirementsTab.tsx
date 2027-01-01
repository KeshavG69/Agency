"use client";

import CuiNote from "@/app/CuiNote";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addAmendment,
  addedByPerson,
  addRequirementItem,
  attachRequirementFile,
  createPackageDraft,
  downloadPackage,
  editRequirementItem,
  fetchOutstanding,
  getDocUrl,
  readRequirements,
  removeRequirementItem,
  writeRequirementItem,
  writeSubmissionEmail,
  type Opportunity,
  type ProposalRequirements,
  type RequirementItem,
  type SubmissionEmail,
} from "@/lib/data";
import { bidAccessQuery, queryKeys, requirementsQuery } from "@/lib/queries";
import PackageBuild from "@/app/PackageBuild";
import PriceWithPriceIQ from "@/app/PriceWithPriceIQ";
import WriterChat from "@/app/WriterChat";
import { useToastStore } from "@/lib/stores/toastStore";

/**
 * Everything this solicitation says must be submitted, read from its original files.
 *
 * It is a DRAFT until the package is built from it: every line shows the words it came from, anything
 * that couldn't be confirmed in the files is flagged, and all of it can be edited. Once work
 * starts it doubles as the to-do list: tick a line off, attach the finished file.
 */

const KIND_LABEL: Record<RequirementItem["kind"], string> = {
  volume: "Volume",
  plan: "Plan",
  resume: "Resumes",
  form: "Form",
  certification: "Certification",
  pricing: "Pricing",
  past_performance: "Past performance",
  letter: "Letter",
  attachment: "Attachment",
  other: "Other",
};

/** A fact and the words it came from. Renders nothing when the solicitation doesn't state it. */
function Fact({
  label,
  value,
  sheet,
  name,
}: {
  label: string;
  value?: string | null;
  sheet: { evidence?: Record<string, string>; unverified?: string[] };
  name: string;
}) {
  if (!value) return null;
  const quote = sheet.evidence?.[name];
  return (
    <div className="lib-fact">
      <span className="lib-fact-k">{label}</span>
      <span className="lib-fact-v">
        {value}
        {sheet.unverified?.includes(name) && <span className="req-flag req-flag-inline">Check this</span>}
      </span>
      {quote && <span className="lib-fact-q">“{quote}”</span>}
    </div>
  );
}

/** Who has to act on a line that Collecct doesn't write, and what the upload button says. */
const OWNER: Record<string, { label: string; upload: string }> = {
  sign: { label: "Needs your signature", upload: "Upload signed file" },
  price: { label: "Waiting for PriceIQ", upload: "Upload price file" },
  provide: { label: "You provide this", upload: "Upload file" },
};

const WRITE_STATE: Record<string, string> = {
  queued: "Waiting to write…",
  writing: "Writing…",
  failed: "Couldn't write this",
};

function Item({
  item,
  oppId,
  onRow,
}: {
  item: RequirementItem;
  oppId: string;
  onRow: (row: ProposalRequirements) => void;
}) {
  const toast = useToastStore((s) => s.push);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(item.title);
  const [limit, setLimit] = useState(item.page_limit ?? "");
  const [detail, setDetail] = useState(item.detail ?? "");
  const [note, setNote] = useState(item.note ?? "");

  const fail = () => toast("Couldn't save that — try again.");
  const edit = useMutation({
    mutationFn: (f: Parameters<typeof editRequirementItem>[2]) => editRequirementItem(oppId, item.id, f),
    onSuccess: onRow,
    onError: fail,
  });
  const remove = useMutation({ mutationFn: () => removeRequirementItem(oppId, item.id), onSuccess: onRow, onError: fail });
  const attach = useMutation({
    mutationFn: (f: File) => attachRequirementFile(oppId, item.id, f),
    onSuccess: onRow,
    onError: (e: unknown) => {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? "Couldn't attach that file — try again.");
    },
  });

  // The chat beside the document replaces the old one-shot rewrite dialog: watch it write, ask
  // why, ask for changes — one thread per document.
  const [chatOpen, setChatOpen] = useState(false);
  const write = useMutation({
    mutationFn: () => writeRequirementItem(oppId, item.id),
    onSuccess: (r) => {
      onRow(r);
      setChatOpen(true); // watch it work
    },
    onError: fail,
  });
  const production = item.production ?? "write";
  const owner = OWNER[production];
  const gaps = item.gaps ?? [];
  const busy = item.gen_status === "queued" || item.gen_status === "writing";
  // Once Collecct has drafted it, writing again is a rewrite — even after a failed attempt.
  const drafted = item.files.some((f) => f.generated);

  const saveEdit = () => {
    edit.mutate({ title: title.trim() || item.title, detail, page_limit: limit.trim() || null });
    setEditing(false);
  };

  return (
    <li className={`req-item ${item.done ? "done" : ""}`}>
      <label className="req-check">
        <input
          type="checkbox"
          checked={item.done}
          disabled={edit.isPending}
          aria-label={`Mark ${item.title} ready`}
          onChange={(e) => edit.mutate({ done: e.target.checked })}
        />
      </label>
      <div className="req-main">
        {editing ? (
          <div className="req-edit">
            <input className="search" value={title} aria-label="Title" onChange={(e) => setTitle(e.target.value)} />
            <input
              className="search"
              value={limit}
              aria-label="Page limit"
              placeholder="Page limit"
              onChange={(e) => setLimit(e.target.value)}
            />
            <textarea
              className="search"
              rows={3}
              value={detail}
              aria-label="What it must contain"
              onChange={(e) => setDetail(e.target.value)}
            />
            <div className="req-row-actions">
              <button className="mini-btn" onClick={saveEdit}>Save</button>
              <button className="sel-link" onClick={() => setEditing(false)}>Cancel</button>
            </div>
          </div>
        ) : (
          <>
            <div className="req-title-row">
              <button className="req-title" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
                {item.title}
              </button>
              {/* One status per line. What kind of document it is, its page limit and its
                  length are reference: they are a click away, under the title. */}
              {item.gen_status && WRITE_STATE[item.gen_status] ? (
                <span className={`req-owner ${item.gen_status === "written" ? "ok" : ""}`}>{WRITE_STATE[item.gen_status]}</span>
              ) : owner ? (
                <span className={`req-owner ${item.files.length ? "ok" : ""}`}>{item.files.length ? "Uploaded" : owner.label}</span>
              ) : null}
              {!item.verified && <span className="req-flag" title="We couldn't find these exact words in the files">Check this</span>}
              {item.dropped_by_reread && <span className="req-flag">No longer listed</span>}
            </div>
          </>
        )}

        {item.files.length > 0 && (
          <ul className="req-files">
            {item.files.map((f) => (
              <li key={f.id}>
                <button
                  className="req-file"
                  onClick={async () => {
                    try {
                      window.open(f.edit_url ?? (await getDocUrl(f.id)), "_blank", "noopener");
                    } catch {
                      toast("Couldn't open that file.");
                    }
                  }}
                >
                  {f.title}
                  {f.edit_url && <span className="req-file-edit">Edit online</span>}
                </button>
              </li>
            ))}
          </ul>
        )}

        {gaps.length > 0 && (
          <ul className="req-gaps" aria-label="To fix in this document">
            {gaps.map((g, i) => (
              <li key={i}>{g}</li>
            ))}
          </ul>
        )}
        {item.gen_error && <p className="req-detail">{item.gen_error}</p>}

        {!editing && production === "price" && (
          <div data-step="price">
            <PriceWithPriceIQ oppId={oppId} item={item} onRow={onRow} />
          </div>
        )}

        {!editing && (owner || production === "write") && (
          <div className="req-row-actions">
            {owner ? (
              <>
                <button className="mini-btn" disabled={attach.isPending} onClick={() => fileRef.current?.click()}>
                  {attach.isPending ? "Uploading…" : owner.upload}
                </button>
                {/* A form Collecct drafted (or kept as the government's own file) can be talked
                    about and written again like any other document; before, the only way to redo
                    one form was to rebuild the whole bid. */}
                {(drafted || busy) && (
                  <button className="mini-btn" onClick={() => setChatOpen(true)}>
                    {busy ? "Watch it write" : "Chat & rewrite"}
                  </button>
                )}
              </>
            ) : drafted || busy ? (
              <button className="mini-btn" onClick={() => setChatOpen(true)}>
                {busy ? "Watch it write" : "Chat & rewrite"}
              </button>
            ) : (
              <>
                <button className="mini-btn" disabled={write.isPending} onClick={() => write.mutate()}>
                  {write.isPending ? "Starting…" : "Write this"}
                </button>
                <button className="sel-link" onClick={() => setChatOpen(true)}>
                  Tell the writer first
                </button>
              </>
            )}
          </div>
        )}
        {chatOpen && <WriterChat oppId={oppId} item={item} onClose={() => setChatOpen(false)} />}
        <input
          ref={fileRef}
          type="file"
          hidden
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) attach.mutate(f);
            e.target.value = "";
          }}
        />

        {open && !editing && (
          <div className="req-more">
            <p className="req-meta">
              <span className="req-kind">{KIND_LABEL[item.kind] ?? "Other"}</span>
              {item.page_limit && <span className="req-limit">{item.page_limit}</span>}
              {item.pages != null && item.gen_status === "written" && <span className="req-limit">About {item.pages} pages</span>}
            </p>
            {item.detail && <p className="req-detail">{item.detail}</p>}
            {item.quote && (
              <p className="req-quote">
                “{item.quote}”{item.source_ref ? ` — ${item.source_ref}` : ""}
              </p>
            )}
            {item.page_limit_quote && <p className="req-quote">“{item.page_limit_quote}”</p>}
            {item.format && <p className="req-detail">Format: {item.format}</p>}
            <textarea
              className="search"
              rows={2}
              placeholder="Note to self…"
              aria-label="Note"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              onBlur={() => note !== (item.note ?? "") && edit.mutate({ note })}
            />
            <div className="req-row-actions">
              <button className="sel-link" disabled={attach.isPending} onClick={() => fileRef.current?.click()}>
                {attach.isPending ? "Attaching…" : "Attach file"}
              </button>
              <button className="sel-link" onClick={() => setEditing(true)}>Edit</button>
              <button className="sel-link" disabled={remove.isPending} onClick={() => remove.mutate()}>
                Remove
              </button>
            </div>
          </div>
        )}
      </div>
    </li>
  );
}

/** The last step: the email that sends the package, as a draft in the person's own Outlook. */
function EmailPanel({ opp, row, onRow, canDownload }: { opp: Opportunity; row: ProposalRequirements; onRow: (r: ProposalRequirements) => void; canDownload: boolean }) {
  const toast = useToastStore((s) => s.push);
  const [email, setEmail] = useState<SubmissionEmail | null>(row.email ?? null);
  const [result, setResult] = useState<{ link?: string | null; attachments: number; warning?: string | null } | null>(null);
  const check = useQuery({
    queryKey: [...queryKeys.requirements(opp.id), "outstanding", row.items.map((i) => `${i.files.length}${i.gaps?.length ?? 0}`).join()],
    queryFn: () => fetchOutstanding(opp.id),
    enabled: Boolean(email),
  });
  const write = useMutation({
    mutationFn: () => writeSubmissionEmail(opp.id),
    onSuccess: (r) => {
      onRow(r);
      setEmail(r.email ?? null);
    },
    onError: () => toast("Couldn't write the email — try again."),
  });
  const draft = useMutation({
    mutationFn: (e: SubmissionEmail) => createPackageDraft(opp.id, e),
    onSuccess: (r) => setResult({ link: r.web_link, attachments: r.attachments, warning: r.warning }),
    onError: (e: unknown) => {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? "Outlook couldn't create the draft — try again.");
    },
  });
  const portal = /portal|ebuy|upload/i.test(`${row.submission?.method ?? ""}`);
  const files = row.items.flatMap((i) => i.files).filter((f) => !f.working); // a working file stays behind

  return (
    <>
      <div className="sec-title" data-step="send">Send it</div>
      {portal && <p className="req-muted">The solicitation says to submit by: {row.submission?.method}. The email below may not be needed.</p>}
      {!email ? (
        <button className="btn primary" disabled={write.isPending || files.length === 0} onClick={() => write.mutate()}>
          {write.isPending ? "Writing the email…" : "Write the email"}
        </button>
      ) : (
        <div className="req-email">
          {(check.data?.outstanding ?? []).length > 0 && (
            <div className="req-warn">
              Not ready to send yet:
              <ul className="req-gaps">
                {check.data!.outstanding.map((o, i) => (
                  <li key={i}>{o}</li>
                ))}
              </ul>
            </div>
          )}
          <label className="req-field">
            <span>To</span>
            <input
              className="search"
              value={email.to.join(", ")}
              placeholder="Submission address"
              onChange={(e) => setEmail({ ...email, to: e.target.value.split(",").map((a) => a.trim()).filter(Boolean) })}
            />
          </label>
          <label className="req-field">
            <span>Subject</span>
            <input className="search" value={email.subject} onChange={(e) => setEmail({ ...email, subject: e.target.value })} />
          </label>
          <label className="req-field">
            <span>Message</span>
            <textarea className="search" rows={9} value={email.body} onChange={(e) => setEmail({ ...email, body: e.target.value })} />
          </label>
          <p className="req-muted">{files.length} file{files.length === 1 ? "" : "s"} will be attached: {files.map((f) => f.title).join(", ")}</p>
          <div className="req-row-actions">
            {canDownload ? (
              <button className="btn primary" disabled={draft.isPending} onClick={() => draft.mutate(email)}>
                {draft.isPending ? "Creating the draft…" : "Create Outlook draft"}
              </button>
            ) : (
              <span className="req-muted">Only the people named in Organisation settings can create the draft.</span>
            )}
            <button className="sel-link" disabled={write.isPending} onClick={() => write.mutate()}>Rewrite the email</button>
          </div>
          {result && (
            <p className="req-approved">
              Draft saved in your Outlook with {result.attachments} attachment{result.attachments === 1 ? "" : "s"}.{" "}
              {result.link && (
                <a href={result.link} target="_blank" rel="noreferrer">Open it ↗</a>
              )}
            </p>
          )}
          {result?.warning && <p className="req-warn">{result.warning}</p>}
          <p className="req-muted">Nothing is sent from Collecct. You read it and press Send in Outlook.</p>
        </div>
      )}
    </>
  );
}

export default function RequirementsTab({ opp }: { opp: Opportunity }) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  const q = useQuery(requirementsQuery(opp.id));
  const accessQ = useQuery(bidAccessQuery(opp.id));
  const amendRef = useRef<HTMLInputElement | null>(null);
  const [newTitle, setNewTitle] = useState("");

  const setRow = (row: ProposalRequirements) => qc.setQueryData(queryKeys.requirements(opp.id), row);
  const read = useMutation({
    mutationFn: (onlyIfNew: boolean) => readRequirements(opp.id, onlyIfNew),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.requirements(opp.id) }),
    onError: () => toast("Couldn't start reading — try again."),
  });
  const download = useMutation({
    mutationFn: () => downloadPackage(opp.id, opp.solicitation_number || opp.title),
    onError: () => toast("Couldn't download the files — try again."),
  });
  const amend = useMutation({
    mutationFn: (files: File[]) => addAmendment(opp.id, files),
    onSuccess: () => {
      toast("Amendment added — reading the requirements again.", "success");
      qc.invalidateQueries({ queryKey: queryKeys.requirements(opp.id) });
    },
    onError: () => toast("Couldn't add the amendment — try again."),
  });
  const add = useMutation({
    mutationFn: (title: string) => addRequirementItem(opp.id, title),
    onSuccess: (row) => {
      setRow(row);
      setNewTitle("");
    },
    onError: () => toast("Couldn't add that — try again."),
  });

  // A Bid gets read the first time anyone opens this tab. Only a Bid: reading also builds the
  // capability matrix, which makes the bid's storage folder.
  const { mutate: startRead } = read;
  // A bid someone added themselves is read whatever the Analyst called it: adding it was the call.
  const pursue = opp.bid_decision === "Bid" || addedByPerson(opp);
  const unread = q.data?.status === "none" && pursue;
  useEffect(() => {
    if (unread) startRead(true);
  }, [unread, startRead]);

  const r = q.data;
  if (q.isError && !r) return <div className="mail-err">Couldn&apos;t load the requirements.</div>;
  if (!r) return <p className="req-muted">Loading…</p>;

  if (r.status === "failed" || (r.status === "none" && read.isError)) {
    return (
      <div className="req-empty">
        <div className="sec-title first">Required documents</div>
        <p className="req-muted">{r.error ?? "Couldn't start reading the solicitation's files."}</p>
        <button className="btn primary" disabled={read.isPending} onClick={() => read.mutate(false)}>
          Try again
        </button>
      </div>
    );
  }

  if (r.status === "none" && !pursue) {
    return (
      <div className="req-empty">
        <div className="sec-title first">Required documents</div>
        <p className="req-muted">
          Mark this opportunity as Bid and Collecct reads its files and lists everything you must submit.
        </p>
      </div>
    );
  }

  if (r.status === "reading" || r.status === "none") {
    return (
      <div className="req-empty">
        <div className="sec-title first">Required documents</div>
        <p className="req-muted">Reading the solicitation&apos;s files. This usually takes a couple of minutes.</p>
      </div>
    );
  }

  // A line the package wrote as separate sections is set aside: listed apart, never counted.
  const replaced = (r.items ?? []).filter((i) => i.replaced_by_package);
  const all = (r.items ?? []).filter((i) => !i.replaced_by_package);
  // Progress and "ready to send" count only what is due with this offer; later rounds are drafts.
  const items = all.filter((i) => i.due_now !== false);
  // Once the whole package is built each item knows its round: show them round by round.
  const rounds: { name: string | null; dueNow: boolean; items: typeof all }[] = [];
  for (const i of [...all].sort((a, b) => (a.phase_order ?? 0) - (b.phase_order ?? 0))) {
    const name = all.some((x) => x.phase) ? i.phase ?? "Also on the list" : null;
    const last = rounds[rounds.length - 1];
    if (last && last.name === name) last.items.push(i);
    else rounds.push({ name, dueNow: i.due_now !== false, items: [i] });
  }
  const done = items.filter((i) => i.done).length;
  const toWrite = items.filter((i) => (i.production ?? "write") === "write");
  const written = toWrite.filter((i) => i.gen_status === "written").length;
  const writing = toWrite.some((i) => i.gen_status === "queued" || i.gen_status === "writing");
  const hasFiles = items.some((i) => i.files.length > 0);
  // The whole package, later rounds included, when there are any.
  // Everything Collecct produces, in every round: the documents it writes in full, and the
  // government forms it drafts for the company to complete and sign.
  const allWrite = all.filter((i) => (i.production ?? "write") === "write" || (i.production === "sign" && !!i.gen_status));
  const allWritten = allWrite.filter((i) => i.gen_status === "written").length;
  const dueNow = allWrite.filter((i) => i.due_now !== false).length;
  // Work has started once the list was agreed (starting the package build agrees it) or a file exists.
  const started = r.status === "approved" || written > 0 || writing || hasFiles;
  const access = accessQ.data;
  const s = r.submission ?? {};
  const f = r.format_rules ?? {};
  const pp = r.past_performance ?? {};
  const e = r.evaluation ?? {};
  const flagged =
    items.filter((i) => !i.verified).length +
    (r.pass_fail_rules ?? []).filter((p) => !p.verified).length +
    [s, f, pp, e].reduce((n, sheet) => n + (sheet.unverified?.length ?? 0), 0);

  return (
    <>
      <div className="req-head">
        <div className="req-progress">
          {/* The big number is writing progress. A person's sign-off (the tick on each line) sits
              beside it, smaller: read alone, "0 checked off" looked like nothing had been done. */}
          <div className="req-count">
            {allWrite.length ? `${allWritten} of ${allWrite.length} documents written` : `${done} of ${items.length} reviewed`}
            {allWrite.length > 0 && (
              <span className="req-muted" title="Tick a line once you have reviewed it and it is ready to send">
                {dueNow < allWrite.length ? ` · ${dueNow} due now` : ""} · {done} of {items.length} reviewed
              </span>
            )}
          </div>
          <div
            className="req-bar"
            role="progressbar"
            aria-valuenow={allWrite.length ? allWritten : done}
            aria-valuemin={0}
            aria-valuemax={allWrite.length || items.length}
          >
            <i
              style={{
                width: allWrite.length
                  ? `${(allWritten / allWrite.length) * 100}%`
                  : items.length ? `${(done / items.length) * 100}%` : 0,
              }}
            />
          </div>
        </div>
        <div className="req-head-actions">
          <button className="sel-link" disabled={amend.isPending} onClick={() => amendRef.current?.click()} title="Add an amendment. The requirements are read again with it, and your ticks, notes and files are kept.">
            {amend.isPending ? "Adding…" : "Add amendment"}
          </button>
          <input
            ref={amendRef}
            type="file"
            multiple
            hidden
            onChange={(e) => {
              const picked = Array.from(e.target.files ?? []);
              if (picked.length) amend.mutate(picked);
              e.target.value = "";
            }}
          />
          <button className="sel-link" disabled={read.isPending} onClick={() => read.mutate(false)} title="Read the files again. Your ticks, notes and files are kept.">
            Re-read
          </button>
        </div>
      </div>

      <PackageBuild opp={opp} />
      <CuiNote also="including amendments and signed files" />

      {r.summary && <p className="req-summary">{r.summary}</p>}
      {r.solicitation_type === "rfi" && (
        <p className="req-muted">This is an RFI, so Collecct started writing straight away. Nothing goes out until you send it.</p>
      )}
      {access && !access.sharepoint_connected && (
        <p className="req-warn">Connect SharePoint or Google Drive on the Library page first. Every file for this bid is saved there.</p>
      )}

      {started && (
        <div className="req-package">
          <span>
            {writing ? "Writing your files…" : "Your files"}
          </span>
          <div className="req-row-actions">
            {access?.folder_url && (
              <a className="mini-btn" href={access.folder_url} target="_blank" rel="noreferrer">
                Open folder ↗
              </a>
            )}
            {hasFiles && access?.can_download && (
              <button className="mini-btn" disabled={download.isPending} onClick={() => download.mutate()}>
                {download.isPending ? "Preparing…" : "Download all"}
              </button>
            )}
          </div>
        </div>
      )}

      {r.files?.number_missing && (
        <p className="req-warn">
          The solicitation number on this opportunity, {r.files.number_missing}, isn&apos;t in its files
          {r.files.numbers_found?.length ? <>, which name {r.files.numbers_found.join(", ")}</> : null}. Check that the
          right RFQ is attached, or correct the number.
        </p>
      )}
      {r.files?.from_summary && (
        <p className="req-warn">Only a summary of this solicitation was available, not its files. Page limits and forms may be missing.</p>
      )}
      {r.files?.truncated && <p className="req-warn">This package is very large and wasn&apos;t read in full. Check the instructions yourself.</p>}
      {r.found_instructions === false && (
        <p className="req-warn">No submission instructions were found in these files. Upload them if you have them.</p>
      )}
      {flagged > 0 && (
        <p className="req-warn">
          {flagged} line{flagged > 1 ? "s" : ""} marked “Check this” couldn&apos;t be confirmed word for word in the files.
        </p>
      )}

      <div className="sec-title first">What to submit</div>
      {rounds.map((round) => (
        <div key={round.name ?? "all"}>
          {round.name && (
            <h3 className="cap-area-name sc-round-head">
              {round.name}{" "}
              <span className={`req-owner${round.dueNow ? " ok" : ""}`}>
                {round.dueNow ? "Due now" : "For a later step. Do not send yet"}
              </span>
            </h3>
          )}
          <ul className="req-list">
            {round.items.map((i) => (
              <Item key={i.id} item={i} oppId={opp.id} onRow={setRow} />
            ))}
          </ul>
        </div>
      ))}
      {replaced.length > 0 && (
        <details className="req-muted">
          <summary>
            {replaced.length} earlier {replaced.length === 1 ? "line" : "lines"}, now covered by the documents above
          </summary>
          <ul className="req-list">
            {replaced.map((i) => (
              <li key={i.id} className="req-muted">{i.title}</li>
            ))}
          </ul>
        </details>
      )}
      <form
        className="req-add"
        onSubmit={(ev2) => {
          ev2.preventDefault();
          if (newTitle.trim()) add.mutate(newTitle.trim());
        }}
      >
        <input
          className="search"
          placeholder="Add something the list missed…"
          aria-label="Add a requirement"
          value={newTitle}
          onChange={(ev2) => setNewTitle(ev2.target.value)}
        />
        <button className="mini-btn" disabled={add.isPending || !newTitle.trim()}>Add</button>
      </form>

      {started && <EmailPanel key={String(r.email?.subject)} opp={opp} row={r} onRow={setRow} canDownload={access?.can_download ?? false} />}

      {(r.pass_fail_rules ?? []).length > 0 && (
        <details className="req-fold">
          <summary>
            Rules that can get an offer rejected <span className="today-count">{r.pass_fail_rules!.length}</span>
          </summary>
          <ul className="req-rules">
            {r.pass_fail_rules!.map((p, i) => (
              <li key={i}>
                <span>{p.rule}</span>
                {!p.verified && <span className="req-flag">Check this</span>}
                {p.quote && (
                  <span className="lib-fact-q">
                    “{p.quote}”{p.source_ref ? ` — ${p.source_ref}` : ""}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}

      <div className="sec-title">How to submit</div>
      <div className="req-facts">
        <Fact label="Due" value={s.due} sheet={s} name="due" />
        <Fact label="Method" value={s.method} sheet={s} name="method" />
        <Fact label="Where" value={s.address} sheet={s} name="address" />
        <Fact label="File rules" value={s.file_rules} sheet={s} name="file_rules" />
        <Fact label="Questions due" value={s.questions_due} sheet={s} name="questions_due" />
        <Fact label="Font" value={f.font} sheet={f} name="font" />
        <Fact label="Margins" value={f.margins} sheet={f} name="margins" />
        <Fact label="Page size" value={f.page_size} sheet={f} name="page_size" />
        <Fact label="Page count" value={f.page_counting} sheet={f} name="page_counting" />
        {!s.due && <p className="req-muted">No due date is stated in these files — check the RFQ notice.</p>}
      </div>

      {(e.basis || (e.factors ?? []).length > 0) && (
        <>
          <div className="sec-title">How it&apos;s scored</div>
          <div className="req-facts">
            <Fact label="Basis" value={e.basis} sheet={e} name="basis" />
            {(e.factors ?? []).length > 0 && (
              <ol className="req-factors">
                {e.factors!.map((x, i) => (
                  <li key={i}>
                    {x.name}
                    {x.importance ? ` — ${x.importance}` : ""}
                  </li>
                ))}
              </ol>
            )}
          </div>
        </>
      )}

      {(pp.references || pp.recency || pp.relevancy || pp.prime_rule || pp.form) && (
        <>
          <div className="sec-title">Past performance rules</div>
          <div className="req-facts">
            <Fact label="References" value={pp.references} sheet={pp} name="references" />
            <Fact label="Recency" value={pp.recency} sheet={pp} name="recency" />
            <Fact label="Relevancy" value={pp.relevancy} sheet={pp} name="relevancy" />
            <Fact label="Prime rule" value={pp.prime_rule} sheet={pp} name="prime_rule" />
            <Fact label="Form" value={pp.form} sheet={pp} name="form" />
          </div>
        </>
      )}

      {(r.prohibited ?? []).length > 0 && (
        <>
          <div className="sec-title">Do not include</div>
          <ul className="req-rules">
            {r.prohibited!.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </>
      )}

      {(r.files?.read ?? []).length > 0 && (
        <p className="req-muted req-sources">
          Read from {r.files!.read.length} file{r.files!.read.length > 1 ? "s" : ""}: {r.files!.read.join(", ")}.
          {r.files!.not_read.length > 0 && ` Not read: ${r.files!.not_read.join(", ")}.`}
        </p>
      )}
      {(r.files?.older ?? []).length > 0 && (
        <details className="req-muted req-sources">
          <summary>
            {r.files!.older!.length} older version{r.files!.older!.length > 1 ? "s" : ""} set aside, because a newer
            file replaced {r.files!.older!.length > 1 ? "them" : "it"}
          </summary>
          <ul className="req-list">
            {r.files!.older!.map((o, i) => (
              <li key={i} className="req-muted">{o}</li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}
