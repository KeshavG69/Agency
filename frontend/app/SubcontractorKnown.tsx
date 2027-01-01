"use client";

import CuiNote from "@/app/CuiNote";
import { useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  editSubcontractor,
  fetchSubcontractorDocs,
  researchSubcontractor,
  uploadSubcontractorDocs,
  type Opportunity,
  type SubDocument,
  type Subcontractor,
} from "@/lib/data";
import { queryKeys } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";

/**
 * What Collecct knows about a subcontractor beyond what was typed, and where each thing comes
 * from: SAM.gov, the government's award records, and the company's own documents. A person
 * uploads those documents here; Collecct files them in the subcontractor's folder in the
 * company's SharePoint or Google Drive and reads them. Only what is shown here reaches the
 * writers, so it can be checked before anything is written.
 */
const KIND: Record<string, string> = {
  capability: "What they do",
  past_contract: "Past work",
  certification: "Certifications and vehicles",
  person: "Their people",
  fact: "Other facts",
};
const money = (v?: number) => (v == null ? "" : `$${Math.round(v).toLocaleString()}`);

export default function SubcontractorKnown({ opp, sub }: { opp: Opportunity; sub: Subcontractor }) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  const picker = useRef<HTMLInputElement>(null);
  // Keyed on the last research run as well, so "Reading…" turns into "Read" when it finishes.
  const { data: docs } = useQuery({
    queryKey: [...queryKeys.subcontractorDocs(opp.id, sub.id), sub.researched_at ?? ""],
    queryFn: () => fetchSubcontractorDocs(opp.id, sub.id),
    staleTime: 15_000,
    placeholderData: (previous: SubDocument[] | undefined) => previous,
  });
  const running = sub.research === "running";

  const refresh = () => {
    // Its key starts every query about this bid's subcontractors: the list, the uploads, the folder.
    qc.invalidateQueries({ queryKey: queryKeys.subcontractors(opp.id) });
    qc.invalidateQueries({ queryKey: queryKeys.sharePointFiles(opp.id) });
  };
  const fail = (e: unknown, fallback: string) => {
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
    toast(typeof detail === "string" ? detail : fallback);
  };
  const upload = useMutation({
    mutationFn: (files: File[]) => uploadSubcontractorDocs(opp.id, sub.id, files),
    onSuccess: (r) => {
      if (r.saved.length) toast(`${r.saved.length} file${r.saved.length === 1 ? "" : "s"} saved to ${sub.name}'s folder. Reading ${r.saved.length === 1 ? "it" : "them"} now.`);
      r.refused.forEach((m) => toast(m));
      refresh();
    },
    onError: (e) => fail(e, "Couldn't upload that just now. Try again."),
  });
  const again = useMutation({
    mutationFn: () => researchSubcontractor(opp.id, sub.id),
    onSuccess: refresh,
    onError: (e) => fail(e, "Couldn't start the research just now. Try again."),
  });
  const pick = useMutation({
    mutationFn: (uei: string) => editSubcontractor(opp.id, sub.id, { uei }),
    onSuccess: refresh,
    onError: (e) => fail(e, "Couldn't save that just now. Try again."),
  });

  const facts = (sub.profile?.facts ?? []).filter((f) => f.verified);
  const kinds = Object.keys(KIND).filter((k) => facts.some((f) => f.kind === k));
  const sam = sub.sam;
  const matches = !sam ? sub.sam_matches ?? [] : [];

  return (
    <div className="soln-section">
      <div className="req-head">
        <span className="soln-sub subc-files-title">What Collecct knows about {sub.name}</span>
        <div className="req-head-actions">
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            accept=".pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.txt,.md"
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              e.target.value = "";
              if (files.length) upload.mutate(files);
            }}
          />
          <button type="button" className="btn primary" disabled={upload.isPending} onClick={() => picker.current?.click()}>
            {upload.isPending ? "Uploading…" : "Upload their documents"}
          </button>
          <button type="button" className="mini-btn" disabled={running || again.isPending} onClick={() => again.mutate()}>
            {running ? "Researching…" : "Research again"}
          </button>
        </div>
      </div>
      <p className="req-detail soln-hint">
        Capability statement, past performance, resumes, certificates. They are saved in this subcontractor&rsquo;s folder
        in your file storage, listed in the Library under Subcontractors, and read. The writers read these files and your
        notes when they write about this company; what none of them says stays a blank for you to fill.
      </p>
      <CuiNote />
      {running && <p className="req-muted"><span className="spin" /> Looking the company up and reading its documents…</p>}
      {sub.research === "failed" && sub.research_note && <p className="req-muted">{sub.research_note}</p>}

      {matches.length > 0 && (
        <div className="subc-known">
          <span className="soln-label">Which company is this on SAM.gov?</span>
          <ul className="subc-files">
            {matches.map((m) => (
              <li key={m.uei}>
                <span>
                  {m.legal_business_name} <span className="req-muted">{[m.city, m.state].filter(Boolean).join(", ")} · UEI {m.uei}</span>
                </span>
                <button type="button" className="sel-link" disabled={pick.isPending} onClick={() => pick.mutate(m.uei)}>
                  This one
                </button>
              </li>
            ))}
          </ul>
          <span className="req-detail">None of these? Use Change to type their UEI.</span>
        </div>
      )}
      {!sam && !matches.length && sub.sam_note && <p className="req-muted">{sub.sam_note}</p>}

      {sam && (
        <div className="subc-known">
          <span className="soln-label">From SAM.gov</span>
          <span className="soln-text">
            {sam.legal_business_name}, UEI {sam.uei}
            {sam.cage_code ? `, CAGE ${sam.cage_code}` : ""}
            {sam.physical_address?.city ? `, ${sam.physical_address.city}${sam.physical_address.state ? `, ${sam.physical_address.state}` : ""}` : ""}.
            {sam.business_types?.length ? ` ${sam.business_types.join(", ")}.` : ""}
            {sam.naics?.length ? ` NAICS ${sam.naics.slice(0, 12).join(", ")}.` : ""}
          </span>
        </div>
      )}
      {(sub.awards?.length ?? 0) > 0 && (
        <div className="subc-known">
          <span className="soln-label">Government contracts awarded to them (USAspending)</span>
          <ul className="soln-lines">
            {sub.awards!.slice(0, 5).map((a, i) => (
              <li key={i}>
                {a.url ? <a href={a.url} target="_blank" rel="noreferrer">{a.award_id}</a> : a.award_id}
                {", "}{a.sub_agency || a.agency}{a.obligated != null ? `, ${money(a.obligated)}` : ""}
                {a.start_date ? `, ${a.start_date} to ${a.end_date ?? "?"}` : ""}
                {a.description ? <span className="req-muted">: {a.description.slice(0, 140)}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      )}

      {kinds.map((k) => (
        <div key={k} className="subc-known">
          <span className="soln-label">{KIND[k]} (from their documents)</span>
          <ul className="soln-list">
            {facts.filter((f) => f.kind === k).map((f, i) => (
              <li key={i}>
                <span>{f.text}</span>
                <span className="req-quote">&ldquo;{f.quote}&rdquo; <span className="req-muted">{f.file}</span></span>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {(sub.profile_dropped ?? 0) > 0 && (
        <p className="req-detail">
          {sub.profile_dropped} thing{sub.profile_dropped === 1 ? " was" : "s were"} left out because the words could not be found in the file.
        </p>
      )}

      {(docs?.length ?? 0) > 0 && (
        <div className="subc-known">
          <span className="soln-label">Uploaded documents</span>
          <ul className="subc-files">
            {docs!.map((d) => (
              <li key={d.item_id}>
                {d.url ? <a href={d.url} target="_blank" rel="noreferrer">{d.name}</a> : <span>{d.name}</span>}
                <span className="req-muted">{d.read_note ?? (d.chars ? "Read" : running ? "Reading…" : "Not read yet")}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {!running && !sam && !matches.length && !facts.length && !(docs?.length) && !sub.sam_note && (
        <p className="req-muted">Nothing yet. Upload their documents and Collecct will read them.</p>
      )}
    </div>
  );
}
