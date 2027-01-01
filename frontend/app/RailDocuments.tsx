"use client";

import { useQuery } from "@tanstack/react-query";
import { fetchOpportunitySharePointFiles, isPlacing, type Opportunity } from "@/lib/data";
import { bidPackageQuery, capabilityQuery, queryKeys, requirementsQuery } from "@/lib/queries";
import { RailCard } from "./RecordLayout";

/**
 * The bid's documents, in view whichever section is open: the folders as they are in the
 * company's SharePoint or Google Drive, and the files in each. A file opens for editing in
 * Word, Excel or PowerPoint online, and saves back to the same place.
 */
const ORDER = ["Solicitation", "Capture Docs", "Resources", "Subcontractors", "Response", "PPQs"];
// The five folders every bid has. They are listed even when empty, so a folder with nothing in
// it yet (Solicitation, before the files are filed there) does not look like a missing folder.
const ALWAYS = ["Solicitation", "Capture Docs", "Resources", "Subcontractors", "Response"];
const SHOWN = 8; // files per folder before "and N more"

/** What kind of file it is, said in the three letters people already know. */
function kind(name: string, folder: boolean): { tag: string; cls: string } {
  if (folder) return { tag: "DIR", cls: "dir" };
  const ext = (name.split(".").pop() ?? "").toLowerCase();
  if (["doc", "docx"].includes(ext)) return { tag: "DOC", cls: "doc" };
  if (["xls", "xlsx", "csv"].includes(ext)) return { tag: "XLS", cls: "xls" };
  if (["ppt", "pptx"].includes(ext)) return { tag: "PPT", cls: "ppt" };
  if (ext === "pdf") return { tag: "PDF", cls: "pdf" };
  return { tag: (ext || "file").slice(0, 3).toUpperCase(), cls: "" };
}

export default function RailDocuments({ opp, onAll }: { opp: Opportunity; onAll: () => void }) {
  // Asked of the server, not read off the bid in hand: a folder made a moment ago (by adding a
  // subcontractor, say) is not on that record yet.
  // The writers and the matrix add files from the background, with nobody clicking anything
  // here. So the list is read again every 20 seconds, but only while a build is running: each
  // read goes to the company's Drive or SharePoint, and an idle page must not keep calling it.
  const building = useQuery(bidPackageQuery(opp.id)).data?.status === "building";
  const list = useQuery(requirementsQuery(opp.id)).data;
  const cap = useQuery(capabilityQuery(opp.id)).data;
  // Ready is said a few seconds before the matrix's Excel file is in the folder.
  const matrix = cap?.status === "ready" && !cap.file && !cap.file_error ? "filing" : cap?.status;
  const items = list?.items ?? [];
  const working =
    building || !!opp.ingesting || list?.status === "reading" || matrix === "building" || matrix === "filing" ||
    items.some((i) => ["queued", "writing"].includes(i.gen_status ?? "") ||
      ["queued", "pricing"].includes(i.pricing?.status ?? "") || isPlacing(i.pricing));
  // Part of the key, so the folder is read once more the moment any of that work ends or adds a file.
  const mark = [working, matrix, list?.status, items.reduce((n, i) => n + i.files.length, 0)].join("|");
  const { data, isLoading } = useQuery({
    queryKey: [...queryKeys.sharePointFiles(opp.id), mark],
    queryFn: () => fetchOpportunitySharePointFiles(opp.id),
    // The list stays on screen while it is read again, but never another bid's list.
    placeholderData: (previous, q) => (q?.queryKey[1] === opp.id ? previous : undefined),
    staleTime: 30_000,
    refetchInterval: working ? 20_000 : false,
    refetchOnWindowFocus: true,
  });
  const has = !!(data?.folder ?? opp.sharepoint_folder)?.folder_id;
  const folderUrl = (data?.folder ?? opp.sharepoint_folder)?.web_url;

  if (!has && !isLoading) {
    return (
      <RailCard title="Documents">
        <div className="rc-note" style={{ marginTop: 0 }}>
          This bid has no folder in your file storage yet.
        </div>
      </RailCard>
    );
  }
  const by: Record<string, { name: string; url?: string | null; folder: boolean }[]> = {};
  for (const f of data?.files ?? []) {
    (by[f.subfolder] ??= []).push({ name: f.name ?? "Untitled", url: f.edit_url ?? f.web_url, folder: !!f.is_folder });
  }
  for (const n of ALWAYS) by[n] ??= [];
  const names = [...ORDER.filter((n) => by[n]), ...Object.keys(by).filter((n) => !ORDER.includes(n))];
  const total = (data?.files ?? []).filter((f) => !f.is_folder).length;

  return (
    <RailCard title={total ? `Documents · ${total}` : "Documents"}>
      {isLoading ? (
        <div className="rc-note" style={{ marginTop: 0 }}>Loading…</div>
      ) : data?.error ? (
        <div className="rc-note" style={{ marginTop: 0 }}>{data.error}</div>
      ) : (
        <div className="rdocs">
          {names.map((n) => (
            <div key={n} className="rdocs-group">
              <div className="rdocs-folder">
                {n}
                <span className="rdocs-n">{by[n].length}</span>
              </div>
              {by[n].length === 0 && <span className="rdocs-file rdocs-empty">No files yet</span>}
              {by[n].slice(0, SHOWN).map((f, i) => {
                const k = kind(f.name, f.folder);
                const inner = (
                  <>
                    <span className={`rdocs-kind ${k.cls}`} aria-hidden="true">{k.tag}</span>
                    <span className="rdocs-name">{f.name}</span>
                  </>
                );
                return f.url ? (
                  <a key={i} className="rdocs-file" href={f.url} target="_blank" rel="noreferrer" title={f.name}>
                    {inner}
                  </a>
                ) : (
                  <span key={i} className="rdocs-file" title={f.name}>{inner}</span>
                );
              })}
              {by[n].length > SHOWN && (
                <button type="button" className="rdocs-more" onClick={onAll}>
                  and {by[n].length - SHOWN} more
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      <div className="rdocs-foot">
        <button type="button" className="rc-link rdocs-all" onClick={onAll}>All files</button>
        {folderUrl && (
          <a className="rc-link" href={folderUrl} target="_blank" rel="noreferrer">Open folder ↗</a>
        )}
      </div>
    </RailCard>
  );
}
