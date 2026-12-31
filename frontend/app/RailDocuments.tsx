"use client";

import { useQuery } from "@tanstack/react-query";
import type { Opportunity } from "@/lib/data";
import { sharePointFilesQuery } from "@/lib/queries";
import { RailCard } from "./RecordLayout";

/**
 * The bid's documents, in view whichever section is open: the folders as they are in the
 * company's SharePoint or Google Drive, and the files in each. A file opens for editing in
 * Word, Excel or PowerPoint online, and saves back to the same place.
 */
const ORDER = ["Solicitation", "Capture Docs", "Resources", "Subcontractors", "Response", "PPQs"];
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
  const { data, isLoading } = useQuery({ ...sharePointFilesQuery(opp.id), staleTime: 60_000 });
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
  const names = [...ORDER.filter((n) => by[n]), ...Object.keys(by).filter((n) => !ORDER.includes(n))];
  const total = (data?.files ?? []).filter((f) => !f.is_folder).length;

  return (
    <RailCard title={total ? `Documents · ${total}` : "Documents"}>
      {isLoading ? (
        <div className="rc-note" style={{ marginTop: 0 }}>Loading…</div>
      ) : data?.error ? (
        <div className="rc-note" style={{ marginTop: 0 }}>{data.error}</div>
      ) : names.length === 0 ? (
        <div className="rc-note" style={{ marginTop: 0 }}>Nothing in the bid&rsquo;s folder yet.</div>
      ) : (
        <div className="rdocs">
          {names.map((n) => (
            <div key={n} className="rdocs-group">
              <div className="rdocs-folder">
                {n}
                <span className="rdocs-n">{by[n].length}</span>
              </div>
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
