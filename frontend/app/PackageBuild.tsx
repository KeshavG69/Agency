"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { buildBidPackage, type Opportunity } from "@/lib/data";
import { bidAccessQuery, bidPackageQuery, queryKeys } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";
import { useAuthStore } from "@/lib/stores/authStore";
import { useUiStore } from "@/lib/stores/uiStore";

/**
 * The one place a person starts, updates or rebuilds the whole-bid package. It sits on the
 * Requirements tab, above the list it fills in; the Scorecard tab only shows the result.
 */
export default function PackageBuild({ opp }: { opp: Opportunity }) {
  const toast = useToastStore((s) => s.push);
  const qc = useQueryClient();
  const q = useQuery(bidPackageQuery(opp.id));
  const fired = useRef(false); // an effect can run twice before the store clears: start once
  const build = useMutation({
    mutationFn: (fresh: boolean) => buildBidPackage(opp.id, fresh),
    onSuccess: (p) => {
      qc.setQueryData(queryKeys.bidPackage(opp.id), p);
      qc.invalidateQueries({ queryKey: queryKeys.requirements(opp.id) });
    },
    onSettled: () => {
      fired.current = false; // a later click must be able to start a build again
    },
    onError: (e: unknown) => {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? "Couldn't start the package — try again.");
    },
  });

  const p = q.data;
  const building = p?.status === "building" || build.isPending;
  const built = (p?.grades ?? []).length > 0;

  // The sheet's footer button asked for this bid's build. This bar only exists once the
  // solicitation has been read, so the build starts here, as soon as it can, with no second click.
  const asked = useUiStore((s) => s.buildPackageFor) === opp.id;
  const clearAsk = useUiStore((s) => s.setBuildPackageFor);
  // Every file of a bid is saved in the company's storage, so nothing can be built without it.
  const access = useQuery(bidAccessQuery(opp.id)).data;
  const noStorage = access ? !access.sharepoint_connected : false;
  const { mutate: start } = build;
  const ready = !!p && !!access;
  const [connectOpen, setConnectOpen] = useState(false);
  useEffect(() => {
    if (!asked || !ready) return;
    clearAsk(null);
    if (noStorage) return setConnectOpen(true); // never stop silently: say what is missing
    if (fired.current || building || built) return;
    fired.current = true;
    start(false);
  }, [asked, ready, building, built, noStorage, start, clearAsk]);

  // The checklist gains its round-by-round rows, and each row its status, as the build goes:
  // keep the list on screen in step with it.
  const status = p?.status;
  const stageNow = p?.stage;
  useEffect(() => {
    qc.invalidateQueries({ queryKey: queryKeys.requirements(opp.id) });
    if (status !== "building") return;
    const t = setInterval(() => qc.invalidateQueries({ queryKey: queryKeys.requirements(opp.id) }), 10_000);
    return () => clearInterval(t);
  }, [status, stageNow, qc, opp.id]);

  if (!p) return null;
  const missing = p.not_written ?? [];
  const failed = p.status === "failed";
  const mins = p.timings_seconds?.total ? Math.round(p.timings_seconds.total / 60) : null;

  return (
    <div className="req-package">
      <span>
        {noStorage && !building
          ? "Connect SharePoint or Google Drive on the Library page first. The package's files are saved there."
          : building
          ? `${p.stage ?? "Starting"}… Writing every round takes 20 to 30 minutes. You can leave this page.`
          : failed && p.error
            ? p.error
            : built && missing.length
              ? `The package is built, but ${missing.length} ${missing.length === 1 ? "document was" : "documents were"} not written: ${missing.join(", ")}.`
            : built
              ? `Whole package built${mins ? ` in ${mins} minutes` : ""}. Its scores are on the Scorecard tab.`
              : "Write every round of this bid from one plan, so each document tells the same story, then score the drafts."}
      </span>
      {!building && (
        <div className="req-row-actions">
          {built ? (
            <>
              <button
                className={missing.length ? "btn primary" : "mini-btn"}
                title="Writes the documents that are missing or whose plan or instructions changed, then reviews again"
                onClick={() => build.mutate(false)}
              >
                {missing.length ? "Write the missing ones" : "Update"}
              </button>
              <button
                className="mini-btn"
                title="Settles a new plan and rewrites every document. Use after the company's library changes."
                onClick={() => {
                  if (window.confirm("Rewrite every document from a new plan? Edits made to the drafts will be replaced."))
                    build.mutate(true);
                }}
              >
                Rebuild everything
              </button>
            </>
          ) : (
            <button className="btn primary" onClick={() => (noStorage ? setConnectOpen(true) : build.mutate(false))}>
              {failed ? "Try again" : "Build the whole package"}
            </button>
          )}
        </div>
      )}
      {connectOpen && <ConnectStorage onClose={() => setConnectOpen(false)} />}
    </div>
  );
}

/** Shown when a build is asked for and the company has nowhere to save its files yet. */
function ConnectStorage({ onClose }: { onClose: () => void }) {
  const isAdmin = useAuthStore((s) => s.user?.role) === "admin";
  const setView = useUiStore((s) => s.setView);
  const setSelectedId = useUiStore((s) => s.setSelectedId);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="preview-overlay" onClick={onClose}>
      <div className="assign-modal" role="dialog" aria-modal="true" aria-label="Connect storage first" onClick={(e) => e.stopPropagation()}>
        <div className="am-head">
          <div style={{ minWidth: 0 }}>
            <div className="am-title">Connect storage first</div>
            <div className="am-sub">The package can&apos;t be built yet</div>
          </div>
          <button className="preview-btn" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>
        <div className="am-body">
          <div className="am-hint">
            Collecct saves every file of a bid in your company&apos;s own SharePoint or Google Drive, and neither
            is connected yet.{" "}
            {isAdmin
              ? "Connect one on the Library page, then come back and build the package."
              : "Ask an admin of your organisation to connect one on the Library page."}
          </div>
        </div>
        <div className="am-foot">
          <button className="btn" onClick={onClose}>
            Not now
          </button>
          {isAdmin && (
            <button
              className="btn primary"
              onClick={() => {
                onClose();
                setSelectedId(null);
                setView("documents");
              }}
            >
              Open the Library
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
