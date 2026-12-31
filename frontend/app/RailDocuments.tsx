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
const SHOWN = 4; // files per folder before "and N more"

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
              <div className="rdocs-folder">{n}</div>
              {by[n].slice(0, SHOWN).map((f, i) =>
                f.url ? (
                  <a key={i} className="rdocs-file" href={f.url} target="_blank" rel="noreferrer" title={f.name}>
                    {f.folder ? `${f.name} /` : f.name}
                  </a>
                ) : (
                  <span key={i} className="rdocs-file">{f.name}</span>
                ),
              )}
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
