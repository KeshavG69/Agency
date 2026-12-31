"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { findBidEmails, keepBidEmail, removeBidEmail, type BidEmail, type Opportunity } from "@/lib/data";
import { bidEmailsQuery, queryKeys } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";

/**
 * The signed-in person's own mail that belongs to this bid, newest first. A row opens the mail in
 * Outlook. Nothing is sent, moved or deleted from here; "Not this bid" only takes the row off.
 */

const WHY: Record<BidEmail["reason"], string> = {
  number: "Has the solicitation number",
  thread: "Same conversation",
  contact: "From a contact on this bid",
  subcontractor: "From a subcontractor",
};

const when = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "";

export function useBidEmails(oppId: string) {
  return useQuery(bidEmailsQuery(oppId));
}

export function EmailList({ oppId, emails, empty }: { oppId: string; emails: BidEmail[]; empty?: string }) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  const refresh = () => qc.invalidateQueries({ queryKey: queryKeys.bidEmails(oppId) });
  const fail = () => toast("Couldn't save that just now. Try again.");
  const remove = useMutation({ mutationFn: (id: string) => removeBidEmail(oppId, id), onSuccess: refresh, onError: fail });
  const keep = useMutation({ mutationFn: (id: string) => keepBidEmail(oppId, id), onSuccess: refresh, onError: fail });

  if (!emails.length) return empty ? <p className="req-muted">{empty}</p> : null;
  return (
    <ul className="bmail-list">
      {emails.map((m) => (
        <li key={m.message_id} className="bmail-row">
          <div className="bmail-top">
            <span className="bmail-from">{m.sender_name || m.sender_email || "Unknown sender"}</span>
            <span className="req-muted">{when(m.received_at)}</span>
          </div>
          {m.web_link
            ? <a className="bmail-subject" href={m.web_link} target="_blank" rel="noreferrer">{m.subject || "(no subject)"}</a>
            : <span className="bmail-subject">{m.subject || "(no subject)"}</span>}
          {m.snippet && <p className="req-detail bmail-snippet">{m.snippet}</p>}
          <div className="bmail-foot">
            <span className={`req-limit${m.sure ? "" : " bmail-check"}`}>{m.sure ? WHY[m.reason] : `Check this: ${WHY[m.reason].toLowerCase()}, who is on more than one bid`}</span>
            {!m.sure && (
              <button type="button" className="sel-link" disabled={keep.isPending} onClick={() => keep.mutate(m.message_id)}>
                Yes, this bid
              </button>
            )}
            <button type="button" className="sel-link soln-remove" disabled={remove.isPending} onClick={() => remove.mutate(m.message_id)}>
              Not this bid
            </button>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function EmailsTab({ opp }: { opp: Opportunity }) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  const { data, isLoading } = useBidEmails(opp.id);
  const find = useMutation({
    mutationFn: () => findBidEmails(opp.id),
    onSuccess: (d) => qc.setQueryData(queryKeys.bidEmails(opp.id), d),
    onError: (e) => {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(typeof detail === "string" ? detail : "Couldn't look through your mailbox just now. Try again.");
    },
  });

  if (isLoading || !data) return <p className="req-muted">Loading…</p>;
  const busy = data.looking || find.isPending;
  const unsure = data.emails.filter((m) => !m.sure).length;

  return (
    <div className="soln">
      <div className="req-head">
        <p className="req-muted bmail-intro">
          Your own Outlook mail about this bid. Only you see these. Colleagues see theirs.
          {unsure > 0 && ` ${unsure} to check.`}
        </p>
        <button type="button" className={data.emails.length ? "mini-btn" : "btn primary"} disabled={busy || !data.connected} onClick={() => find.mutate()}>
          {busy ? "Looking through your mailbox…" : data.looked_at ? "Look again" : "Find this bid's emails"}
        </button>
      </div>
      {!data.connected && <p className="req-muted">Connect your Outlook from the Dashboard to see this bid&rsquo;s emails here.</p>}
      {data.note && <p className="req-muted">{data.note}</p>}
      <EmailList
        oppId={opp.id}
        emails={data.emails}
        empty={
          !data.connected ? undefined
            : busy ? undefined
            : data.looked_at ? "No mail about this bid in your mailbox yet. New mail is added here as it arrives."
            : "Nothing here yet. Mail is matched by the solicitation number, the bid's contacts and its subcontractors."
        }
      />
    </div>
  );
}
