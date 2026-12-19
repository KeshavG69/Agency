"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  checkRestrictedDocuments,
  draftRestrictedRequest,
  type Opportunity,
  type RestrictedDocuments,
} from "@/lib/data";
import { queryKeys } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";

/** Solicitation documents SAM.gov doesn't post (CUI, by request) and the email asking for them.
 *  Found by the Analyst after a Bid. Nothing is sent from here: the draft goes to the person's
 *  own Outlook, where they read it and press Send. */
export default function RestrictedDocs({ opp }: { opp: Opportunity }) {
  const r = opp.restricted_documents;
  if (!r) return <RecheckLink opp={opp} />;
  // Keyed on the stored draft: a recheck that redrafts it starts the form fresh, no effect needed.
  return <RequestCard key={`${r.subject}|${r.body.length}`} opp={opp} r={r} />;
}

function RecheckLink({ opp }: { opp: Opportunity }) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  const check = useMutation({
    mutationFn: () => checkRestrictedDocuments(opp.id),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: queryKeys.opportunity(opp.id) });
      if (!res.restricted_documents) toast("Every solicitation document is on SAM.gov.");
    },
    onError: () => toast("Couldn't check the notice — try again."),
  });
  if (opp.source !== "sam.gov") return null;
  return (
    <button className="sel-link" disabled={check.isPending} onClick={() => check.mutate()}>
      {check.isPending ? "Checking the notice…" : "Check for documents SAM.gov doesn't post"}
    </button>
  );
}

function RequestCard({ opp, r }: { opp: Opportunity; r: RestrictedDocuments }) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  const [to, setTo] = useState(r.request_to ?? opp.poc_email ?? "");
  const [subject, setSubject] = useState(r.subject);
  const [body, setBody] = useState(r.body);
  const [link, setLink] = useState<string | null | undefined>(undefined);
  const draft = useMutation({
    mutationFn: () => draftRestrictedRequest(opp.id, { to: to.split(",").map((a) => a.trim()).filter(Boolean), subject, body }),
    onSuccess: (res) => {
      setLink(res.web_link ?? null);
      qc.invalidateQueries({ queryKey: queryKeys.opportunity(opp.id) });
    },
    onError: (e: unknown) => {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? "Outlook couldn't create the draft — try again.");
    },
  });
  const recheck = useMutation({
    mutationFn: () => checkRestrictedDocuments(opp.id),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.opportunity(opp.id) }),
    onError: () => toast("Couldn't check the notice — try again."),
  });
  const n = r.documents.length;

  return (
    <>
      <div className="sec-title">Documents not on SAM.gov</div>
      <div className="req-email">
        <div className="req-warn">
          {n > 0
            ? `${n} solicitation document${n === 1 ? " is" : "s are"} only available on request. The requirements and drafts can't see ${n === 1 ? "it" : "them"} until you have ${n === 1 ? "it" : "them"}:`
            : "Some solicitation documents are only available on request:"}
          {n > 0 && (
            <ul className="req-gaps">
              {r.documents.map((d) => (
                <li key={d}>{d}</li>
              ))}
            </ul>
          )}
        </div>
        {(r.new_documents?.length ?? 0) > 0 && (
          <div className="req-warn">
            Since your request, the notice also lists:
            <ul className="req-gaps">
              {r.new_documents!.map((d) => (
                <li key={d}>{d}</li>
              ))}
            </ul>
            Add them to the message and create a new draft, or ask for them in a follow-up.
          </div>
        )}
        {r.who_may_request && <p className="req-muted">Who can request them: {r.who_may_request}.</p>}
        <label className="req-field">
          <span>To</span>
          <input className="search" value={to} onChange={(e) => setTo(e.target.value)} />
        </label>
        <label className="req-field">
          <span>Subject</span>
          <input className="search" value={subject} onChange={(e) => setSubject(e.target.value)} />
        </label>
        <label className="req-field">
          <span>Message</span>
          <textarea className="search" rows={12} value={body} onChange={(e) => setBody(e.target.value)} />
        </label>
        <div className="req-row-actions">
          <button className="btn primary" disabled={draft.isPending || !to.trim()} onClick={() => draft.mutate()}>
            {draft.isPending ? "Creating the draft…" : "Create Outlook draft"}
          </button>
          <button className="sel-link" disabled={recheck.isPending} onClick={() => recheck.mutate()}>
            {recheck.isPending ? "Checking…" : "Check the notice again"}
          </button>
        </div>
        {(link !== undefined || r.status === "draft_created") && (
          <p className="req-approved">
            Draft saved in your Outlook.{" "}
            {link && (
              <a href={link} target="_blank" rel="noreferrer">Open it ↗</a>
            )}
          </p>
        )}
        <p className="req-muted">
          Nothing is sent from Collecct. Fill in anything in [brackets], then press Send in Outlook. When the files
          arrive, add them to the bid with Add amendment.
        </p>
      </div>
    </>
  );
}
