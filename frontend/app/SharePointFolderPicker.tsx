"use client";

import { useEffect, useMemo, useState } from "react";
import { browseSharePointFolders, saveSharePointExcludedFolders, type SPBrowseNode } from "@/lib/data";

/**
 * Folder-picker for the Library — ingestion is opt-OUT: everything is included by default,
 * and unticking a site/library/folder excludes it (and everything inside it, via the
 * backend's path-prefix match — see sharepoint_graph_client._is_excluded). A cheap shallow
 * browse (no ACL, top-level folders only) powers the tree; the real crawl applies the saved
 * exclusion on the next sync. Mirrors ContactReviewModal's checkbox-list pattern/CSS classes.
 *
 * Google Drive's "Shared with me" is the exception: opt-IN. It holds whatever anyone ever shared
 * with the account (on a personal account, family photos too), so its items start unticked and
 * only the ones ticked are read.
 */
interface TreeNode extends SPBrowseNode {
  children: TreeNode[];
}

function buildTree(nodes: SPBrowseNode[]): TreeNode[] {
  const byId = new Map<string, TreeNode>();
  nodes.forEach((n) => byId.set(n.id, { ...n, children: [] }));
  const roots: TreeNode[] = [];
  for (const n of byId.values()) {
    const parent = n.parent_id ? byId.get(n.parent_id) : null;
    (parent ? parent.children : roots).push(n);
  }
  return roots;
}

/** The opt-out list after ticking or unticking `path` (outside "Shared with me"). Pure, so it
 *  can be checked on its own. `childrenOf` maps a folder's path to its children's paths. */
export function toggleOptOut(
  prev: Set<string>,
  path: string,
  currentlyIncluded: boolean,
  childrenOf: Map<string, string[]>,
): Set<string> {
  const next = new Set(prev);
  const inside = (p: string) => p === path || p.startsWith(`${path}/`);
  if (currentlyIncluded) {
    // Untick: this folder is out, which covers everything inside it.
    for (const p of Array.from(next)) if (inside(p)) next.delete(p);
    next.add(path);
    return next;
  }
  // Tick: this folder and everything inside it are in (a folder unticked on its own inside it
  // would otherwise stay out, and the tick would look like it did nothing).
  for (const p of Array.from(next)) if (inside(p)) next.delete(p);
  // If a folder ABOVE it is unticked, that alone kept this one out — the tick used to spring
  // back (Parth, 2026-12-08: "I can't even click it"). Turn the ancestor back on and keep
  // everything else in it out, so only the path down to this folder opens up.
  for (const anc of Array.from(next)) {
    if (!path.startsWith(`${anc}/`)) continue;
    next.delete(anc);
    let at = anc;
    for (const step of path.slice(anc.length + 1).split("/")) {
      const onPath = `${at}/${step}`;
      for (const sib of childrenOf.get(at) ?? []) if (sib !== onPath) next.add(sib);
      at = onPath;
    }
  }
  return next;
}

export function isExcluded(path: string, excluded: Set<string>): boolean {
  if (excluded.has(path)) return true;
  for (const p of excluded) if (path.startsWith(`${p}/`)) return true;
  return false;
}

export default function SharePointFolderPicker({
  onClose,
  onSaved,
}: {
  onClose: () => void;
  onSaved: () => void;
}) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [nodes, setNodes] = useState<SPBrowseNode[]>([]);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [shared, setShared] = useState<Set<string>>(new Set());
  const [sharedRoot, setSharedRoot] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    browseSharePointFolders()
      .then((res) => {
        setNodes(res.nodes);
        setExcluded(new Set(res.excluded_paths));
        setShared(new Set(res.shared_paths ?? []));
        setSharedRoot(res.shared_root ?? null);
      })
      .catch(() => setError("Couldn't read your folders. Make sure Library is connected."))
      .finally(() => setLoading(false));
  }, []);

  // Files aren't pickable — only sites/libraries/folders.
  const tree = useMemo(() => buildTree(nodes.filter((n) => n.type !== "file")), [nodes]);

  const underShared = (path: string) => !!sharedRoot && path.startsWith(`${sharedRoot}/`);

  // Children of each folder, by path: to tick one folder inside an unticked parent.
  const childrenOf = useMemo(() => {
    const byPath = new Map<string, string[]>();
    const walk = (list: TreeNode[]) => {
      for (const n of list) {
        byPath.set(n.path, n.children.map((c) => c.path));
        walk(n.children);
      }
    };
    walk(tree);
    return byPath;
  }, [tree]);

  const toggle = (path: string, currentlyIncluded: boolean) => {
    if (!underShared(path)) {
      // Everywhere else the list is what's OUT.
      setExcluded((prev) => toggleOptOut(prev, path, currentlyIncluded, childrenOf));
      return;
    }
    // Under "Shared with me" the list is what's IN. A subfolder can be ticked on its own, or
    // unticked inside a ticked folder (then it goes on the OUT list, which applies here too).
    const nextShared = new Set(shared);
    const nextExcluded = new Set(excluded);
    if (currentlyIncluded) {
      if (nextShared.has(path)) nextShared.delete(path);
      else nextExcluded.add(path);
    } else {
      for (const p of Array.from(nextExcluded)) {
        if (p === path || path.startsWith(`${p}/`)) nextExcluded.delete(p);
      }
      if (!isExcluded(path, nextShared)) nextShared.add(path);
    }
    setShared(nextShared);
    setExcluded(nextExcluded);
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await saveSharePointExcludedFolders(Array.from(excluded), sharedRoot ? Array.from(shared) : undefined);
      onSaved();
    } catch {
      setError("Couldn't save your selection.");
      setSaving(false);
    }
  };

  return (
    <div className="crm-backdrop" onClick={onClose}>
      <div className="crm-modal" onClick={(e) => e.stopPropagation()}>
        <div className="crm-head">
          <div>
            <h2>Select folders to ingest</h2>
            <div className="crm-sub">
              Everything is included by default. Untick a site, library, or folder to exclude it
              — and everything inside it — from the knowledge graph.
              {sharedRoot && " Items shared with you from other people's Drives are the exception: tick the ones to read."}
              {" Files you uploaded by hand aren't in any folder, so this doesn't change them: remove those from the Library list."}
            </div>
          </div>
          <button className="crm-x" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        <div className="crm-body">
          {loading ? (
            <div className="crm-state">
              <span className="spin" /> Reading your folders…
            </div>
          ) : error ? (
            <div className="crm-state crm-err">{error}</div>
          ) : tree.length === 0 ? (
            <div className="crm-state">No folders found — connect and sync Library first.</div>
          ) : (
            <div className="crm-rows">
              {tree.map((n) => (
                <FolderRow
                  key={n.id}
                  node={n}
                  depth={0}
                  sharedRoot={sharedRoot}
                  excluded={excluded}
                  shared={shared}
                  onToggle={toggle}
                />
              ))}
            </div>
          )}
        </div>

        <div className="crm-foot">
          <span className="crm-total">
            {excluded.size} excluded{sharedRoot ? ` · ${shared.size} shared item${shared.size === 1 ? "" : "s"} ticked` : ""}
          </span>
          <div className="crm-actions">
            <button className="sel-link" onClick={onClose}>
              Cancel
            </button>
            <button className="btn primary" onClick={save} disabled={loading || !!error || saving}>
              {saving ? "Saving…" : "Save & resync"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

/** One folder and its children. Outside the picker on purpose: defined inside it, React saw a
 *  new component on every click and rebuilt every row of the tree, which was slow on a big Drive. */
function FolderRow({
  node,
  depth,
  sharedRoot,
  excluded,
  shared,
  onToggle,
}: {
  node: TreeNode;
  depth: number;
  sharedRoot: string | null;
  excluded: Set<string>;
  shared: Set<string>;
  onToggle: (path: string, included: boolean) => void;
}) {
  const underShared = !!sharedRoot && node.path.startsWith(`${sharedRoot}/`);
  const kids = node.children.map((c) => (
    <FolderRow
      key={c.id}
      node={c}
      depth={depth + 1}
      sharedRoot={sharedRoot}
      excluded={excluded}
      shared={shared}
      onToggle={onToggle}
    />
  ));
  // The "Shared with me" shelf itself is a heading: its items are picked one by one.
  if (sharedRoot && node.path === sharedRoot) {
    return (
      <>
        <div className="crm-row" style={{ paddingLeft: 12 + depth * 20 }}>
          <span className="crm-main">
            <span className="crm-name">{node.name}</span>
            <span className="crm-co">Off unless ticked: only the items you tick here are read.</span>
          </span>
        </div>
        {node.children.length === 0 ? (
          <div className="crm-row" style={{ paddingLeft: 12 + (depth + 1) * 20 }}>
            <span className="crm-co">Nothing has been shared with this account.</span>
          </div>
        ) : (
          kids
        )}
      </>
    );
  }
  const included = underShared
    ? isExcluded(node.path, shared) && !isExcluded(node.path, excluded) // ticked (or inside a tick), not unticked
    : !isExcluded(node.path, excluded);
  return (
    <>
      <label className={`crm-row ${included ? "on" : ""}`} style={{ paddingLeft: 12 + depth * 20 }}>
        <input type="checkbox" checked={included} onChange={() => onToggle(node.path, included)} />
        <span className="crm-check" aria-hidden />
        <span className="crm-main">
          <span className="crm-name">{node.name}</span>
        </span>
        <span className="crm-meta">
          <span className="crm-co" style={{ textTransform: "uppercase", fontSize: 10, letterSpacing: "0.04em" }}>
            {node.type}
          </span>
        </span>
      </label>
      {kids}
    </>
  );
}
