"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTeamGate } from "./TeamQuestion";
import { buildBidPackage, type Opportunity } from "@/lib/data";
import { bidAccessQuery, bidPackageQuery, queryKeys, requirementsQuery } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";
import { useAuthStore } from "@/lib/stores/authStore";
import { useUiStore } from "@/lib/stores/uiStore";
import { fetchPriceQuote, priceiqQuery } from "@/lib/priceiq";

/**
 * The one place a person starts, updates or rebuilds the whole-bid package. It sits on the
 * Requirements tab, above the list it fills in; the Scorecard tab only shows the result.
 */
export default function PackageBuild({ opp }: { opp: Opportunity }) {
  const toast = useToastStore((s) => s.push);
  const qc = useQueryClient();
  const q = useQuery(bidPackageQuery(opp.id));
  const build = useMutation({
    mutationFn: (fresh: boolean) => buildBidPackage(opp.id, fresh),
    onSuccess: (p) => {
      qc.setQueryData(queryKeys.bidPackage(opp.id), p);
      qc.invalidateQueries({ queryKey: queryKeys.requirements(opp.id) });
    },
    onError: (e: unknown) => {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? "Couldn't start the package — try again.");
    },
  });

  const teamGate = useTeamGate(opp);
  const p = q.data;
  const building = p?.status === "building" || build.isPending;
  const built = (p?.grades ?? []).length > 0;

  // The sheet's footer button asked for this bid's build. The footer itself starts it (see
  // usePackageAutoStart below, which runs whichever tab is open). The one case handled here
  // is a company with nowhere to save files: say so in a dialog instead of doing nothing.
  const asked = useUiStore((s) => s.buildPackageFor) === opp.id;
  const clearAsk = useUiStore((s) => s.setBuildPackageFor);
  // Every file of a bid is saved in the company's storage, so nothing can be built without it.
  const access = useQuery(bidAccessQuery(opp.id)).data;
  const noStorage = access ? !access.sharepoint_connected : false;
  const [connectOpen, setConnectOpen] = useState(false);
  useEffect(() => {
    if (!asked || !noStorage) return;
    clearAsk(null);
    setConnectOpen(true); // never stop silently: say what is missing
  }, [asked, noStorage, clearAsk]);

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

  const alsoPrices = useBuildAlsoPrices(opp.id, !building);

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
          ? `${p.stage ?? "Starting"}… Writing every document takes 20 to 30 minutes. You can leave this page.`
          : failed && p.error
            ? p.error
            : built && missing.length
              ? `The documents are written, except ${missing.length} that could not be: ${missing.join(", ")}.`
            : built
              ? p.rewritten === 0
                ? `Every document was already written, so nothing was rewritten. They were checked again${mins ? ` in ${mins} minutes` : ""}. What still needs fixing is under Review.`
                : `Every document written${mins ? ` in ${mins} minutes` : ""}. What still needs fixing is under Review.`
              : `Write every document this bid needs from one plan, so each tells the same story, then check the drafts.`}
        {!building && !noStorage && alsoPrices}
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
            <button className="btn primary" onClick={() => (noStorage ? setConnectOpen(true) : teamGate(() => build.mutate(false)))}>
              {failed ? "Try again" : "Write the documents"}
            </button>
          )}
        </div>
      )}
      {connectOpen && <ConnectStorage onClose={() => setConnectOpen(false)} />}
    </div>
  );
}

/**
 * With PriceIQ connected, a build prices the bid too, with no click and no separate
 * confirmation. So every place that can start a build says so first, with the cost. Returns
 * that sentence, or "" when this build would not price: PriceIQ not connected or unable to
 * price, or the bid already has a pricing (a build never prices a bid twice).
 */
export function useBuildAlsoPrices(oppId: string, on = true): string {
  const connected = !!useQuery(priceiqQuery()).data?.connected;
  const items = useQuery(requirementsQuery(oppId)).data?.items ?? [];
  const priced = items.some((i) => i.production === "price" && i.pricing?.status);
  const quote = useQuery({
    queryKey: ["priceiq-quote", oppId] as const,
    queryFn: () => fetchPriceQuote(oppId),
    enabled: on && connected && !priced,
    staleTime: 60_000,
    retry: false,
  }).data;
  if (!on || !connected || priced || !quote?.can_price) return "";
  return quote.free
    ? " PriceIQ is connected, so this also prices the bid. This one is free."
    : ` PriceIQ is connected, so this also prices the bid: PriceIQ charges your organisation's saved card${quote.price_usd != null ? ` $${quote.price_usd}` : ""}${quote.advanced_usd ? ", which includes its advanced analysis and Excel workbook" : ""}.`;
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

/**
 * Starts the build the footer button asked for, as soon as it can be started: once the
 * solicitation has been read and the company has storage. It lives with the footer, which is on
 * screen whichever tab is open, so the build no longer waits for someone to stay on the
 * Requirements tab. Returns what the footer should say meanwhile.
 */
export function usePackageAutoStart(opp: Opportunity): "idle" | "reading" | "starting" {
  const toast = useToastStore((s) => s.push);
  const qc = useQueryClient();
  const asked = useUiStore((s) => s.buildPackageFor) === opp.id;
  const clearAsk = useUiStore((s) => s.setBuildPackageFor);
  const req = useQuery({ ...requirementsQuery(opp.id), enabled: asked }).data;
  const pkg = useQuery({ ...bidPackageQuery(opp.id), enabled: asked }).data;
  const access = useQuery({ ...bidAccessQuery(opp.id), enabled: asked }).data;
  const fired = useRef(false); // an effect can run twice before the store clears: start once
  const build = useMutation({
    mutationFn: () => buildBidPackage(opp.id, false),
    onSuccess: (p) => {
      qc.setQueryData(queryKeys.bidPackage(opp.id), p);
      qc.invalidateQueries({ queryKey: queryKeys.requirements(opp.id) });
    },
    onError: (e: unknown) => {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? "Couldn't start the package — try again.");
    },
    onSettled: () => {
      fired.current = false;
    },
  });
  const { mutate: start } = build;

  const read = req?.status === "ready" || req?.status === "approved";
  const failedRead = req?.status === "failed";
  const building = pkg?.status === "building";
  const built = (pkg?.grades ?? []).length > 0;
  const noStorage = access ? !access.sharepoint_connected : false;
  const known = !!req && !!pkg && !!access;

  useEffect(() => {
    if (!asked || !known) return;
    if (failedRead || building || built) return clearAsk(null); // nothing to start
    if (noStorage || !read) return; // the Requirements tab says why; keep waiting on the read
    clearAsk(null);
    if (fired.current) return;
    fired.current = true;
    start();
  }, [asked, known, failedRead, building, built, noStorage, read, start, clearAsk]);

  if (build.isPending) return "starting";
  return asked && !noStorage && !failedRead ? "reading" : "idle";
}
