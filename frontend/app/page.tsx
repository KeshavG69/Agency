"use client";

import {
  useCallback,
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import RestrictedDocs from "@/app/RestrictedDocs";
import { AgentTrail } from "@/components/agent/AgentTrail";
import { PageTransition, switchView } from "@/components/PageTransition";
import { useQueryState, useQueryStates, parseAsString, debounce } from "nuqs";
import { GROUP_KEYS, GROUP_LABELS, pipelineParsers } from "@/lib/pipeline-params";
import {
  fetchOpportunityPage,
  fetchOpportunityCounts,
  fetchFacets,
  fetchPostedDates,
  fetchOpportunity,
  pullFromSam,
  analyzeSelected,
  setDecision,
  assignOpportunity,
  updateOpportunityContacts,
  type RecommendedContact,
  getDocUrl,
  fetchOpportunitySharePointFiles,
  type SharePointFile,
  type SharePointFilesResponse,
  setCallStatus,
  fetchCollisions,
  type CallPlanItem,
  type CollisionItem,
  approveCapture,
  runOutreach,
  runOutreachOne,
  sendMail,
  connectOutlook,
  disconnectOutlook,
  syncOutlookContacts,
  previewOutlookContacts,
  ingestOutlookContacts,
  type ContactCandidate,
  connectGoogleDrive,
  connectSharePoint,
  connectSharePointRest,
  disconnectSharePoint,
  getConnStatus,
  syncSharePointStructure,
  type Opportunity,
  type OutreachDraft,
  type BidDecision,
  type DocItem,
  addedByPerson,
} from "@/lib/data";
import ContactsGraph from "./ContactsGraph";
import RequirementsTab from "./RequirementsTab";
import CapabilityTab from "./CapabilityTab";
import MarketTab from "./MarketTab";
import SolutionTab from "./SolutionTab";
import { SubcontractorsTab } from "./SubcontractorsTab";
import { EmailsTab } from "./EmailsTab";
import RailDocuments from "./RailDocuments";
import TeamQuestion, { useTeamGate } from "./TeamQuestion";
import ScorecardTab from "./ScorecardTab";
import SharePointGraph from "./SharePointGraph";
import WorkflowSettings from "./WorkflowSettings";
import FilePreview from "./FilePreview";
import AddOpportunityModal from "./AddOpportunityModal";
import AssignModal from "./AssignModal";
import ContactReviewModal from "./ContactReviewModal";
import SharePointFolderPicker from "./SharePointFolderPicker";
import VoiceSettings from "./VoiceSettings";
import PriceIQSettings from "./PriceIQSettings";
import { useBuildAlsoPrices, usePackageAutoStart } from "./PackageBuild";
import SideNav from "./SideNav";
import PipelineBoard from "./PipelineBoard";
import RecordLayout, { RailCard } from "./RecordLayout";
import { priorityName } from "@/lib/priority";
import Logo from "@/components/Logo";
import { BidSteps, useBidProgress, wasBuilt } from "./BidSteps";
import ContractsView from "./ContractsView";
import UpcomingView from "./UpcomingView";
import { OUTCOMES, type Outcome, contractForOpportunityQuery, setOpportunityOutcome } from "@/lib/contracts";
import { useUiStore, type ViewKey, type TabKey } from "@/lib/stores/uiStore";
import { useToastStore } from "@/lib/stores/toastStore";
import CallBriefDialog from "./CallBriefDialog";
import TodayView from "./TodayView";
import DashboardView from "./DashboardView";
import RiskMeter from "./RiskMeter";
import CallPlanFilters, {
  EMPTY_CALL_FILTERS,
  type CallFilters,
} from "./CallPlanFilters";
import BidSidebar from "./BidSidebar";
import FilterBar, { type Facets, EMPTY_FACETS, activeFacetCount } from "./FilterBar";
import {
  bidsQuery,
  callPlanQuery,
  opportunityListQuery,
  opportunityQuery,
  capabilityQuery, bidPackageQuery,
  requirementsQuery,
  organizationQuery,
  queryKeys,
  type OrgBundle,
} from "@/lib/queries";
import { useCollecctCache } from "@/lib/cache";
import { usePrefetchOpportunity } from "@/lib/use-prefetch";
import { dueLabel, storageName } from "@/lib/format";
import { useAuthStore } from "@/lib/stores/authStore";
import { useConnectionStore } from "@/lib/stores/connectionStore";
import { organizationsApi } from "@/lib/api/organizations";
import { invitationsApi } from "@/lib/api/invitations";
import type { User, TeamMember, Invitation } from "@/lib/types";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

const money = (n?: number | null) =>
  n == null
    ? "—"
    : n >= 1_000_000
      ? `$${(n / 1_000_000).toFixed(1)}M`
      : `$${(n / 1000).toFixed(0)}K`;

const badgeClass = (d?: BidDecision) =>
  d === "Bid" ? "bid" : d === "No-Bid" ? "nobid" : d === "Watch" ? "watch" : "none";

// In-flight / failed state shown as a row chip, independent of the bid verdict.
// Ingesting: the upload -> parse -> digest -> Analyst pipeline is still running.
// Processing: a Capture run (agent + contact search) is in flight for a Bid.
const isIngesting = (o: Opportunity) => !!o.ingesting;
// A run that DIED is not a run in flight. Without the failure clause a crashed capture sits
// in "Processing" forever showing a spinner — four of them sat there for a month.
const isProcessing = (o: Opportunity) =>
  !!o.capture_approved && !o.captured_at && !o.capture_failed_at;
const activityChip = (o: Opportunity): { label: string; cls: string } | null => {
  if (o.ingest_error) return { label: "Ingest failed", cls: "failed" };
  if (isIngesting(o)) return { label: "Being read", cls: "ingesting" };
  if (o.capture_error) return { label: "Capture failed", cls: "failed" };
  if (isProcessing(o)) return { label: "Processing", cls: "processing" };
  return null;
};

/** Priority band as a FILL — the table's dot. */
const priColor = (p?: number) =>
  p == null
    ? "var(--line-strong)"
    : p >= 80
      ? "var(--bid)"
      : p >= 55
        ? "var(--watch)"
        : "var(--nobid)";

/**
 * The same bands as INK.
 *
 * A fill and a label cannot share a colour here: `--bid` (#006b4f) carries white on top
 * perfectly well as a dot, but as lettering on the dark sheet it measures 2.5:1 — below
 * even the 3:1 large-text floor. The score in the detail header was painted with the fill
 * value and was, at a high priority, the least readable figure on the panel.
 */
const priInk = (p?: number) =>
  p == null
    ? "var(--muted)"
    : p >= 80
      ? "var(--bid-ink)"
      : p >= 55
        ? "var(--watch)"
        : "var(--nobid)";

const fmtDate = (s?: string | null) => {
  if (!s) return "—";
  const d = new Date(s);
  if (isNaN(d.getTime())) return s;
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
};


// One shared empty array, so `query.data ?? NO_OPPS` keeps a stable identity while a query
// is still pending. A fresh `[]` per render would re-trigger every useMemo/useDeferredValue
// downstream of it on every commit.
const NO_OPPS: Opportunity[] = [];

// Same stable-identity trick for the call sheet, so `query.data ?? NO_CALLS` does not hand a
// fresh array to every downstream useMemo on each render.
const NO_CALLS: CallPlanItem[] = [];

// Pipeline stages shown as the portfolio nav. "All" first.
const FILTERS: { key: string; label: string; match: (o: Opportunity) => boolean }[] = [
  // The decision first, in the order a person works them; then the two states that are only
  // worth a filter while something is actually in them (the bar hides those at zero).
  { key: "all", label: "All", match: () => true },
  { key: "Bid", label: "Bid", match: (o) => o.bid_decision === "Bid" },
  { key: "Watch", label: "Watch", match: (o) => o.bid_decision === "Watch" },
  { key: "No-Bid", label: "No-bid", match: (o) => o.bid_decision === "No-Bid" },
  // Not analysed = no verdict yet AND not still being read (those are under "Being read").
  { key: "new", label: "Not analysed", match: (o) => !o.bid_decision && !isIngesting(o) },
  { key: "captured", label: "Capture done", match: (o) => !!o.captured_at },
  { key: "ingesting", label: "Being read", match: (o) => isIngesting(o) },
  { key: "processing", label: "Capture running", match: (o) => isProcessing(o) },
];

// Status pills the board can show: "all" (every column) or one verdict column. The others
// (ingesting, processing, capture complete) cut across verdicts, so they fall back to the list.
const BOARD_STATUSES = new Set(["all", "new", "Watch", "Bid", "No-Bid"]);

// Auth gate: the whole console is behind login. While auth initializes we show a
// splash; if there's no session we bounce to /auth/login. Console only mounts
// (and only fires its data loads) once we have an authenticated user.
export default function Page() {
  const { user, isInitializing, serverUnreachable } = useAuthStore();

  useEffect(() => {
    if (!isInitializing && !user && typeof window !== "undefined") {
      window.location.href = "/auth/login";
    }
  }, [isInitializing, user]);

  if (isInitializing || !user) {
    return (
      <div className="loading-full" style={{ flexDirection: "column", gap: 14 }}>
        <div className="word">
          <Logo size={34} />
        </div>
        <div style={{ fontFamily: "var(--font-sans)", fontSize: 14, color: "var(--muted)" }}>
          {serverUnreachable
            ? "Can't reach Collecct right now. Trying again…"
            : isInitializing
              ? "Signing you in…"
              : "Redirecting to sign in…"}
        </div>
      </div>
    );
  }

  return <Console user={user} />;
}

function Console({ user }: { user: User }) {
  const isAdmin = user.role === "admin";
  const logout = useAuthStore((s) => s.logout);
  const onSignOut = async () => {
    await logout();
    if (typeof window !== "undefined") window.location.href = "/auth/login";
  };
  const qc = useQueryClient();
  const cache = useCollecctCache();
  const prefetchOpp = usePrefetchOpportunity();
  const pushToast = useToastStore((s) => s.push);
  // Thin shim over the toast store: existing handlers call setError("msg") / setError(null).
  // A message becomes a toast; the null-clear is a no-op now that toasts auto-dismiss.
  const setError = (msg: string | null) => {
    if (msg) pushToast(msg);
  };
  // Filter state lives in the URL, so a filtered pipeline is shareable and the back button
  // works. `q` is separate from the group because it carries a debounce — folding a debounced
  // key into useQueryStates would debounce every filter with it.
  const [urlParams, setUrlParams] = useQueryStates(pipelineParsers);
  const filter = urlParams.status;
  const setFilter = useCallback(
    (v: string) => void setUrlParams({ status: v }),
    [setUrlParams],
  );
  const [query, setQuery] = useQueryState(
    "q",
    // The input stays instant; only the URL write waits for the pause.
    parseAsString.withDefault("").withOptions({ limitUrlUpdates: debounce(300) }),
  );
  // FilterBar still speaks the `Facets` shape; the URL uses the BACKEND's key names so the
  // query string can be forwarded as-is. This adapts between the two.
  const facets: Facets = useMemo(
    () => ({
      agencies: urlParams.agency,
      naics: urlParams.naics,
      setAsides: urlParams.set_aside,
      source: urlParams.source,
      value: urlParams.value,
      due: urlParams.due,
    }),
    [urlParams],
  );
  const setFacets = useCallback(
    (f: Facets) =>
      void setUrlParams({
        agency: f.agencies,
        naics: f.naics,
        set_aside: f.setAsides,
        source: f.source,
        value: f.value,
        due: f.due,
      }),
    [setUrlParams],
  );
  const selectedId = useUiStore((s) => s.selectedId);
  const setSelectedId = useUiStore((s) => s.setSelectedId);
  // Detail sheet width: null = the CSS default. The expand button sets a wide preset; dragging
  // the sheet's left edge sets a custom px width. Both write here so there's one source of truth.
  const detailWidth = useUiStore((s) => s.detailWidth);
  const setDetailWidth = useUiStore((s) => s.setDetailWidth);
  const startDetailResize = useCallback((e: ReactMouseEvent) => {
    e.preventDefault();
    const onMove = (ev: MouseEvent) => {
      // The sheet is anchored to the right, so its width is the distance from the pointer to
      // the right edge. Clamp between a readable minimum and (nearly) the full window.
      const w = Math.min(Math.max(window.innerWidth - ev.clientX, 380), window.innerWidth - 48);
      setDetailWidth(w);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      document.body.style.userSelect = "";
    };
    document.body.style.userSelect = "none";
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  }, []);
  const tab = useUiStore((s) => s.tab);
  const setTab = useUiStore((s) => s.setTab);
  const [pulling, setPulling] = useState(false);
  const [analyzingSel, setAnalyzingSel] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [members, setMembers] = useState<TeamMember[]>([]); // for the assign dropdown (admins)
  const [viewingDate, setViewingDate] = useState<string | null>(null); // calendar day, null = All
  const [capturing, setCapturing] = useState(false);
  const [outreachBusy, setOutreachBusy] = useState<string | null>(null);
  const [outreachOne, setOutreachOne] = useState<string | null>(null);
  // Connection state is cached (set on the OAuth redirect) so most loads don't need a
  // round trip. But the cache is per-browser localStorage — if the user connected on a
  // different device/browser, hit a stale attempt before a later one actually succeeded,
  // or cleared storage, the cache can say "not connected" while the backend disagrees.
  // Reconcile from the real backend status once on mount so the UI is never permanently
  // wrong just because the redirect-time cache write didn't happen on THIS browser.
  const outlook = useConnectionStore((s) => s.outlook);
  const sharepoint = useConnectionStore((s) => s.sharepoint);
  const setConnection = useConnectionStore((s) => s.setConnection);
  const outlookConnected = outlook.connected;
  const outlookAccount = outlook.accountId;
  const spConnected = sharepoint.connected;
  const googleDrive = useConnectionStore((s) => s.googledrive);
  const driveConnected = googleDrive.connected;

  // Which providers are connected drives the Connect bars on Contacts and Library and the
  // Organisation panel — and nothing else. Checked when one of those is opened, once, rather
  // than on every app start regardless of destination.
  const view = useUiStore((s) => s.view);

  const wantsConnStatus =
    view === "contacts" || view === "documents" || view === "org";
  const connChecked = useRef(false);
  useEffect(() => {
    if (!wantsConnStatus || connChecked.current) return;
    connChecked.current = true;
    getConnStatus("outlook")
      .then((s) => setConnection("outlook", s.connected, s.connected_account_id ?? null))
      .catch(() => {}); // offline/unauthenticated — keep whatever the cache already says
    getConnStatus("sharepoint")
      .then((s) => setConnection("sharepoint", s.connected, s.connected_account_id ?? null))
      .catch(() => {});
    getConnStatus("googledrive")
      .then((s) => setConnection("googledrive", s.connected, s.connected_account_id ?? null))
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantsConnStatus]);
  const [connecting, setConnecting] = useState(false);
  const [spConnecting, setSpConnecting] = useState(false);
  const [driveConnecting, setDriveConnecting] = useState(false);
  const [resyncing, setResyncing] = useState(false);
  const [spResyncing, setSpResyncing] = useState(false);
  // "Go refetch" signals for the graph views, now in the ui store so the graph components
  // subscribe directly instead of taking a refreshSignal prop. Bumped when a sync starts
  // (SharePoint) / an ingest completes (Contacts) / a disconnect purges the graph server-side.
  const bumpSharePointRefresh = useUiStore((s) => s.bumpSharePointRefresh);
  const bumpContactsRefresh = useUiStore((s) => s.bumpContactsRefresh);
  const spPickerOpen = useUiStore((s) => s.spPickerOpen);
  const setSpPickerOpen = useUiStore((s) => s.setSpPickerOpen);
  const addOppOpen = useUiStore((s) => s.addOppOpen);
  const setAddOppOpen = useUiStore((s) => s.setAddOppOpen);
  // Outlook contact-review dialog (pick which contacts to ingest).
  const reviewOpen = useUiStore((s) => s.reviewOpen);
  const setReviewOpen = useUiStore((s) => s.setReviewOpen);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [reviewContacts, setReviewContacts] = useState<ContactCandidate[]>([]);
  const setView = useUiStore((s) => s.setView);
  const setPrepCallFor = useUiStore((s) => s.setPrepCallFor);
  // Every view change goes through here so the swap animates. Sibling tabs imply no
  // hierarchy, so the transition is "lateral": a fade and a 12px rise, no directional slide.
  const navigate = useCallback((v: ViewKey) => switchView(() => setView(v)), []);

  // --- server-side pagination state (replaces "load every opp") ---
  const PAGE = 50;
  const [counts, setCounts] = useState<Record<string, number>>({}); // filter-pill counts (server)
  const [groupCounts, setGroupCounts] = useState<Record<string, number>>({}); // the five groups (server)
  const [decidingId, setDecidingId] = useState<string | null>(null); // row whose verdict is saving
  // Pipeline layout: the sortable table, or the verdict board. Remembered per browser; the
  // Console only mounts client-side (behind the auth splash), so reading storage here is safe.
  const [pipeMode, setPipeModeState] = useState<"list" | "board">(() => {
    try {
      return localStorage.getItem("collecct.pipeline.mode") === "board" ? "board" : "list";
    } catch {
      return "list";
    }
  });
  const setPipeMode = (m: "list" | "board") => {
    setPipeModeState(m);
    try {
      localStorage.setItem("collecct.pipeline.mode", m);
    } catch {
      /* not persisted */
    }
  };
  const [inFlight, setInFlight] = useState(0); // ingesting+processing (arms the poll)
  const [facetOptions, setFacetOptions] = useState<{ agencies: string[]; naics: string[]; setAsides: string[] }>(
    { agencies: [], naics: [], setAsides: [] },
  );
  const [availableDates, setAvailableDates] = useState<string[]>([]); // calendar dots (server)
  const [selectedOpp, setSelectedOpp] = useState<Opportunity | null>(null); // enriched, lazy-loaded
  const [detailLoading, setDetailLoading] = useState(false);
  const [debouncedQuery, setDebouncedQuery] = useState(""); // search, debounced ~300ms

  // Debounce the search box so we don't fire a server query per keystroke.
  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(query), 300);
    return () => clearTimeout(t);
  }, [query]);

  // All active filters/search/calendar folded into the server query params.
  const params = useMemo(
    () => ({
      status: filter,
      group: urlParams.group,
      agencies: facets.agencies,
      naics: facets.naics,
      setAsides: facets.setAsides,
      source: facets.source !== "any" ? facets.source : undefined,
      value: facets.value,
      due: facets.due,
      q: debouncedQuery,
      postedDate: viewingDate,
    }),
    [filter, urlParams.group, facets, debouncedQuery, viewingDate],
  );

  // "Load more" grows ONE query's window rather than appending a second query's result.
  // The window is part of the query key, so the bigger page is fetched while the smaller
  // one stays on screen (placeholderData) — no accumulator state to keep in step with the
  // filters, and a refetch/poll can never interleave two offsets into a duplicated list.
  //
  // The window is stored WITH the params it was opened against, so the reset on a filter
  // change is a pure derivation rather than a second piece of state to keep in sync. An
  // effect that reset it would commit one render at {new params, old window} and fire a
  // request for a page nobody asked for.
  // The board sets the status per column, so it gets every filter except the status pill.
  // Memoised: the columns key their "show more" window on this object's identity.
  const boardParams = useMemo(() => ({ ...params, status: undefined }), [params]);

  const [listWindow, setListWindow] = useState({ params, extra: 0 });
  const extra = listWindow.params === params ? listWindow.extra : 0;
  const limit = PAGE + extra;

  const listOptions = useMemo(
    () => opportunityListQuery({ ...params, offset: 0, limit }),
    [params, limit],
  );

  // THE LOADING RULE (plan 5.2). `placeholderData: previous` lives in opportunityListQuery,
  // so a filter change, a keystroke or the 5s poll keeps the current rows painted and only
  // flips isFetching. Nothing below may gate rendering on isFetching — only on isPending.
  // Same gating as the Bid set: a 50-row page of the pipeline is meaningless on Today or
  // Contacts, and on this deployment it measured ~3.9s of the landing view's wait.
  const listQuery = useQuery({ ...listOptions, enabled: view === "pipeline" });

  const rows = listQuery.data?.items ?? NO_OPPS;
  const total = listQuery.data?.total ?? 0;

  // The list failing to reach the backend is its own toast. Fires on the false→true edge, so
  // a retry that stays failed doesn't re-toast on every poll.
  useEffect(() => {
    // Customers read this: no ports or "backend". The 5s poll keeps retrying on its own.
    if (listQuery.isError) pushToast("Couldn't load the pipeline. Retrying…");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listQuery.isError]);

  // Reload the pipeline list + the Bid set. Both live under the "opportunities" key prefix,
  // so one invalidation covers what used to be loadPage() + loadBids(). Awaitable: the SAM
  // pull and the analyst poll below want the refreshed rows before they continue.
  const reload = useCallback(() => cache.opportunities(), [cache]);

  // Display-only optimism for a verdict/assignment the user just clicked: patch the row in
  // the page currently on screen so the badge flips under their finger. There is nothing to
  // roll back — the server stays the authority and the invalidation that follows re-reads
  // it. Deliberately NOT in lib/cache.ts, which is an invalidation layer by design.
  const patchRow = useCallback(
    (id: string, patch: Partial<Opportunity>) => {
      qc.setQueryData(listOptions.queryKey, (page) =>
        page
          ? { ...page, items: page.items.map((o) => (o.id === id ? { ...o, ...patch } : o)) }
          : page,
      );
    },
    [qc, listOptions.queryKey],
  );

  // Write a freshly-fetched record through to BOTH the open pane and the cache. The
  // long-poll handlers below (capture, outreach, analyse) already hold the server's answer,
  // so writing it through is a fact, not optimism — and it stops the row's hover prefetch
  // from later handing the detail pane the pre-run copy it cached minutes ago.
  const putOpp = useCallback(
    (fresh: Opportunity) => {
      qc.setQueryData(opportunityQuery(fresh.id).queryKey, fresh);
      setSelectedOpp((prev) => (prev && prev.id === fresh.id ? fresh : prev));
    },
    [qc],
  );

  // Per-status pill counts + in-flight total (for the poll) — recomputed when filters change.
  const loadCounts = useCallback(async () => {
    try {
      const { counts: c, in_flight, groups } = await fetchOpportunityCounts(params);
      if (groups) setGroupCounts(groups);
      setCounts(c);
      setInFlight(in_flight);
    } catch {
      /* leave last counts */
    }
  }, [params]);

  // Calendar dots — distinct posted dates across the active filter (correct across all pages).
  const loadDates = useCallback(async () => {
    try {
      setAvailableDates(await fetchPostedDates(params));
    } catch {
      /* leave last dates */
    }
  }, [params]);

  // The Bid set for the Call Plan sidebar + the Dashboard.
  //
  // GATED ON THE VIEW, and it matters more than it looks: `fetchBids` pages through the org's
  // ENTIRE Bid set 100 at a time, so on a few hundred pursuits it is several SEQUENTIAL round
  // trips — the single most expensive thing this shell can ask for. It used to run on mount
  // whatever you were looking at, which meant landing on Today (which never reads it) put its
  // one small request behind this, the pipeline page, the counts, the dates and the facets.
  // Today is the landing view; it should not wait on the rest of the console's data.
  const wantsBids = view === "callplan" || view === "dashboard";
  const bidsQ = useQuery({ ...bidsQuery(), enabled: wantsBids });
  const bidOpps = bidsQ.data ?? NO_OPPS;

  // Counts, calendar dots and facet options all feed the Pipeline's filter bar and nothing
  // else, so they load with the Pipeline rather than with the app.
  const onPipeline = view === "pipeline";

  // On any filter/search/status/calendar change: refresh counts + dots. The rows themselves
  // need no effect — `params` is part of the query key, so changing it IS the refetch.
  useEffect(() => {
    if (!onPipeline) return;
    loadCounts();
    loadDates();
  }, [onPipeline, loadCounts, loadDates]);

  // Facet dropdown options: once, the first time the Pipeline is opened.
  const facetsLoaded = useRef(false);
  useEffect(() => {
    if (!onPipeline || facetsLoaded.current) return;
    facetsLoaded.current = true;
    fetchFacets()
      .then((f) => setFacetOptions({ agencies: f.agencies, naics: f.naics, setAsides: f.set_asides }))
      .catch(() => {});
  }, [onPipeline]);

  // While anything is mid-flight (ingesting / a capture run), poll so the Ingesting/Processing
  // sections self-empty as workers finish — even for items not on the current page. Armed by the
  // server-side in_flight count, so it works cross-tab and after reload; disarms when idle.
  useEffect(() => {
    if (inFlight <= 0) return;
    const t = setInterval(() => {
      void reload();
      loadCounts();
    }, 5000);
    return () => clearInterval(t);
  }, [inFlight, reload, loadCounts]);

  // The detail pane lazy-loads the FULL (enriched) opportunity when a row is opened.
  // Through the query cache, not a bare fetch: that is what makes the row's hover/focus
  // prefetch pay off — an already-warm record resolves without a round trip, so the
  // "Loading…" state below never gets a chance to render.
  useEffect(() => {
    if (!selectedId) {
      setSelectedOpp(null);
      return;
    }
    let alive = true;
    setDetailLoading(true);
    qc.fetchQuery(opportunityQuery(selectedId))
      .then((o) => alive && setSelectedOpp(o))
      .catch(() => alive && setSelectedOpp(null))
      .finally(() => alive && setDetailLoading(false));
    return () => {
      alive = false;
    };
  }, [selectedId, qc]);

  // A bid added a moment ago is still being read and analysed in the background. While the
  // open bid carries that flag, ask again every few seconds, so its verdict, score and stage
  // appear on the page by themselves instead of "Not analysed" staying until it is reopened.
  const openIngestingId = selectedOpp?.ingesting ? selectedOpp.id : null;
  useEffect(() => {
    if (!openIngestingId) return;
    const t = setInterval(() => {
      fetchOpportunity(openIngestingId)
        .then((o) => {
          putOpp(o);
          if (!o.ingesting) {
            reload();
            loadCounts();
          }
        })
        .catch(() => {});
    }, 5000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openIngestingId]);

  // NOTE: the localStorage filter cache that used to live here is gone. Filters are in the
  // URL now (see lib/pipeline-params.ts), which is both shareable and survives a reload — and
  // a localStorage restore running on mount would immediately fight the URL for control.

  // Keep non-admins out of the admin-only views (e.g. if demoted mid-session).
  useEffect(() => {
    if (!isAdmin && (view === "documents" || view === "org")) {
      navigate("pipeline");
    }
  }, [isAdmin, view]);

  // Admins need the member roster to assign opportunities — which happens in the pursuit
  // detail sheet, reachable from the Pipeline. Fetched once, when the Pipeline is first
  // opened, rather than on every app start: on Today it was two more requests competing
  // with the only one that view actually needs.
  const membersLoaded = useRef(false);
  useEffect(() => {
    if (!isAdmin || view !== "pipeline" || membersLoaded.current) return;
    membersLoaded.current = true;
    organizationsApi.getMembers().then(setMembers).catch(() => {});
  }, [isAdmin, view]);

  // Assign an opportunity to members (admin). Optimistic; reverts on failure.
  const onAssign = async (id: string, userIds: string[]) => {
    setError(null);
    patchRow(id, { assigned_to: userIds });
    setSelectedOpp((prev) => (prev && prev.id === id ? { ...prev, assigned_to: userIds } : prev));
    try {
      await assignOpportunity(id, userIds);
      void cache.opportunity(id);
    } catch {
      setError("Couldn't update the assignment — reverting.");
      void reload();
    }
  };

  // Manual add/remove of contacts on the Contacts tab. The tab always sends the FULL list it
  // wants to keep, so add and remove are one code path. Optimistic: patch the open opp now,
  // reconcile with the server's echo, revert by refetch on failure.
  const onContactsChange = async (id: string, contacts: RecommendedContact[]) => {
    setError(null);
    const patch = (o: Opportunity): Opportunity => ({
      ...o,
      recommended_contacts: contacts,
      contacts_searched_at: o.contacts_searched_at ?? new Date().toISOString(),
    });
    setSelectedOpp((prev) => (prev && prev.id === id ? patch(prev) : prev));
    qc.setQueryData(opportunityQuery(id).queryKey, (o?: Opportunity) => (o ? patch(o) : o));
    try {
      const saved = await updateOpportunityContacts(id, contacts);
      const apply = (o: Opportunity): Opportunity => ({ ...o, recommended_contacts: saved });
      setSelectedOpp((prev) => (prev && prev.id === id ? apply(prev) : prev));
      qc.setQueryData(opportunityQuery(id).queryKey, (o?: Opportunity) => (o ? apply(o) : o));
    } catch {
      setError("Couldn't update the contact list — reverting.");
      void cache.opportunity(id);
    }
  };

  const onConnectOutlook = async () => {
    setConnecting(true);
    try {
      sessionStorage.setItem("pendingProvider", "outlook");
      const { auth_url } = await connectOutlook(`${window.location.origin}/oauth-callback`);
      window.location.href = auth_url; // off to Microsoft consent; returns to /oauth-callback
    } catch {
      setError("Couldn't start the Outlook connection — check COMPOSIO_* settings.");
      setConnecting(false);
    }
  };

  // "Connect Library" is ONE click but SharePoint is really two Composio connections
  // chained back-to-back — Graph first (structure/ACL/write), then REST (exact
  // site-group member emails, which Graph alone can't resolve). We check which stage
  // still needs authorizing and start there; the oauth-callback page drives the rest
  // of the chain automatically once the user returns from Microsoft.
  const onConnectSharePoint = async () => {
    setSpConnecting(true);
    try {
      sessionStorage.setItem("pendingProvider", "sharepoint");
      const graphStatus = await getConnStatus("sharepoint");
      if (!graphStatus.connected) {
        sessionStorage.setItem("spStage", "sharepoint");
        const { auth_url } = await connectSharePoint(`${window.location.origin}/oauth-callback`);
        window.location.href = auth_url;
        return;
      }
      const restStatus = await getConnStatus("sharepoint_rest");
      if (!restStatus.connected) {
        sessionStorage.setItem("spStage", "sharepoint_rest");
        const { auth_url } = await connectSharePointRest(`${window.location.origin}/oauth-callback`);
        window.location.href = auth_url;
        return;
      }
      // Both stages were already connected (e.g. a stale local cache) — nothing to do.
      sessionStorage.removeItem("pendingProvider");
      setConnection("sharepoint", true, graphStatus.connected_account_id ?? null);
      setSpConnecting(false);
    } catch {
      setError("Couldn't start the SharePoint connection — check the COMPOSIO_SHAREPOINT_* settings.");
      setSpConnecting(false);
    }
  };

  const onDisconnectSharePoint = async () => {
    setSpConnecting(true);
    setError(null);
    try {
      const result = await disconnectSharePoint();
      // Clear the local cache regardless — the next "Connect" click always re-checks the
      // real backend status per stage, so this never causes a stage to be skipped. But if a
      // stage's delete call itself errored, tell the admin rather than implying full success.
      setConnection("sharepoint", false, null);
      bumpSharePointRefresh(); // disconnect purges the graph server-side — re-fetch to reflect it
      if (result.failed.length > 0) {
        setError(
          `SharePoint disconnect was incomplete (${result.failed.join(", ")} still connected) — try again.`,
        );
      }
    } catch {
      setError("Couldn't disconnect SharePoint.");
    } finally {
      setSpConnecting(false);
    }
  };

  const onConnectGoogleDrive = async () => {
    setDriveConnecting(true);
    setError(null);
    try {
      sessionStorage.setItem("pendingProvider", "googledrive");
      const { auth_url } = await connectGoogleDrive(`${window.location.origin}/oauth-callback`);
      window.location.href = auth_url;
    } catch (e: unknown) {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      sessionStorage.removeItem("pendingProvider");
      setError(detail ?? "Couldn't start the Google Drive connection.");
      setDriveConnecting(false);
    }
  };

  const onDisconnectGoogleDrive = async () => {
    if (!googleDrive.accountId) return;
    setDriveConnecting(true);
    setError(null);
    try {
      await disconnectOutlook(googleDrive.accountId); // the plain disconnect endpoint
      setConnection("googledrive", false, null);
      bumpSharePointRefresh(); // disconnecting clears the library server-side
    } catch {
      setError("Couldn't disconnect Google Drive.");
    } finally {
      setDriveConnecting(false);
    }
  };

  const onDisconnectOutlook = async () => {
    if (!outlookAccount) return;
    setConnecting(true);
    setError(null);
    try {
      await disconnectOutlook(outlookAccount);
      setConnection("outlook", false, null);
      bumpContactsRefresh(); // disconnect purges the graph server-side — re-fetch to reflect it
    } catch {
      setError("Couldn't disconnect Outlook.");
    } finally {
      setConnecting(false);
    }
  };

  // Open the contact-review dialog: fetch candidates (classified work/personal),
  // let the user pick, then ingest only the selected ones. Used both right after
  // connecting Outlook and on an explicit "Resync".
  const openContactReview = useCallback(async () => {
    setReviewOpen(true);
    setReviewLoading(true);
    setReviewError(null);
    setReviewContacts([]);
    try {
      const { contacts } = await previewOutlookContacts();
      setReviewContacts(contacts);
    } catch {
      setReviewError("Couldn't read your Outlook contacts. Make sure Outlook is connected, then retry.");
    } finally {
      setReviewLoading(false);
    }
  }, []);

  const onResyncContacts = () => openContactReview();

  // Confirm: enrich + graph only the selected contacts (background task).
  const onConfirmContacts = async (selected: ContactCandidate[]) => {
    setReviewOpen(false);
    setResyncing(true);
    setError(null);
    try {
      await ingestOutlookContacts(selected);
      setError(`Importing ${selected.length} contact${selected.length === 1 ? "" : "s"} — this runs in the background.`);
      bumpContactsRefresh();
    } catch {
      setError("Couldn't import the selected contacts.");
    } finally {
      setResyncing(false);
    }
  };

  // Returning from the Outlook OAuth round-trip lands on /?review=outlook — open the
  // review dialog automatically, then strip the param so a refresh doesn't re-open it.
  // Landing on /?connected=sharepoint (after the Graph+REST OAuth chain) bumps the
  // SharePoint refresh signal so the Library graph starts polling for the background crawl's
  // result automatically — the user shouldn't have to manually reload the page.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const p = new URLSearchParams(window.location.search);
    if (p.get("review") === "outlook") {
      openContactReview();
    }
    if (p.get("connected") === "sharepoint") {
      navigate("documents");        // land on Library tab
      bumpSharePointRefresh();
      setSpPickerOpen(true);        // open folder picker immediately
    }
    if (p.has("review") || p.has("connected")) {
      p.delete("review");
      p.delete("connected");
      const qs = p.toString();
      window.history.replaceState({}, "", window.location.pathname + (qs ? `?${qs}` : ""));
    }
  }, [openContactReview]);

  // Resync the org's SharePoint structure (admin; background task).
  const onResyncSharePoint = async () => {
    setSpResyncing(true);
    setError(null);
    try {
      await syncSharePointStructure();
      setError("Refresh started — it runs in the background.");
      bumpSharePointRefresh();
    } catch {
      setError("Couldn't start the refresh.");
    } finally {
      setSpResyncing(false);
    }
  };

  const onPullSam = async () => {
    setPulling(true);
    setError(null);
    setPicked(new Set());
    navigate("pipeline"); // jump to the list so the incoming notices are actually visible
    const before = total;
    try {
      await pullFromSam(1); // only TODAY's new still-open notices (fresh-per-day)
      // Ingest-only: the matched opportunities land unanalyzed for the user to review.
      // The first pull of the day downloads ~217 MB in the worker, so be patient.
      setFilter("new"); // surface the freshly-matched, awaiting-analysis list (triggers a reload)
      for (let i = 0; i < 45; i++) {
        await sleep(4000);
        await loadCounts();
        const { total: t } = await fetchOpportunityPage({ ...params, status: "new", offset: 0, limit: PAGE });
        if (t > before) {
          await reload();
          break; // new arrivals landed
        }
      }
    } catch {
      setError(
        "Couldn't pull from SAM.gov. Check that your company UEI is set in Settings, then try again.",
      );
    } finally {
      setPulling(false);
    }
  };

  // Toggle one opportunity in the review selection (without opening its detail).
  const toggleSelect = (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    setPicked((prev) => {
      const next = new Set(prev);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });
  };

  // Analyst core: send ids → poll until every one has a verdict. Shared by the
  // pipeline "Analyze selected" action and the Dashboard "Analyze pending" action.
  const analyzeIds = useCallback(
    async (ids: string[]) => {
      if (!ids.length) return;
      await analyzeSelected(ids);
      for (let i = 0; i < 60; i++) {
        await sleep(4000);
        // Poll each picked opp by id (it may not be on the current page).
        const verdicts = await Promise.all(
          ids.map((id) =>
            fetchOpportunity(id)
              .then((o) => {
                putOpp(o);
                return !!o.bid_decision;
              })
              .catch(() => false),
          ),
        );
        if (verdicts.every(Boolean)) break;
      }
      await reload();
      await loadCounts();
    },
    [reload, loadCounts, putOpp],
  );

  // Send only the hand-picked opportunities to the Analyst, then poll for their verdicts.
  const onAnalyzeSelected = async () => {
    const ids = [...picked];
    if (!ids.length) return;
    setAnalyzingSel(true);
    setError(null);
    try {
      await analyzeIds(ids);
      setPicked(new Set());
    } catch {
      setError("Couldn't analyze the selected opportunities. Try again in a minute.");
    } finally {
      setAnalyzingSel(false);
    }
  };

  // Jump from the Dashboard into an opportunity's detail in the Pipeline. The detail pane
  // fetches the opp by id independently of the list, so no need to clear filters to "find" it.
  const openOpp = (id: string) => {
    setSelectedId(id);
    setTab("info");
    navigate("pipeline");
  };

  // Today's cards open the tool that FINISHES the job, not just the record — a card that
  // only linked to the pipeline would recreate the "here's the data, you work it out"
  // problem the view exists to remove.
  const openOppDocuments = (id: string) => {
    setSelectedId(id);
    setTab("documents");
    navigate("pipeline");
  };
  const openOppRequirements = (id: string) => {
    setSelectedId(id);
    setTab("requirements");
    navigate("pipeline");
  };
  const prepCallFor = (id: string) => {
    setPrepCallFor(id);
    navigate("callplan");
  };

  // Refetch the open opp's full record (after a mutation completes server-side).
  const refreshSelected = useCallback(
    (id: string) => {
      fetchOpportunity(id).then(putOpp).catch(() => {});
    },
    [putOpp],
  );

  // Human override of the Analyst verdict (Bid / Watch / No-Bid).
  const onSetDecision = async (id: string, decision: BidDecision) => {
    setError(null);
    // Optimistic: reflect the new verdict on the UI immediately; persist in the background.
    patchRow(id, { bid_decision: decision, decision_overridden: true });
    setSelectedOpp((prev) =>
      prev && prev.id === id ? { ...prev, bid_decision: decision, decision_overridden: true } : prev,
    );
    try {
      await setDecision(id, decision);
      loadCounts(); // the verdict moves it between pills
      void cache.opportunity(id); // ...and the record, the list and in/out of the Bid set
    } catch {
      setError("Couldn't save the decision — reverting.");
      await reload();
      refreshSelected(id);
    }
  };

  // Record what happened to a bid (Submitted / Won / Lost / Cancelled), or clear it. Not
  // optimistic: Won creates a contract server-side, and the pane should only say "Won" once
  // that is true. Returns the contract id when one exists, so the pane can link to it.
  const onSetOutcome = async (id: string, outcome: Outcome | null): Promise<string | null> => {
    setError(null);
    try {
      const r = await setOpportunityOutcome(id, outcome);
      patchRow(id, { stage: r.stage });
      setSelectedOpp((prev) => (prev && prev.id === id ? { ...prev, stage: r.stage } : prev));
      void cache.opportunity(id);
      void qc.invalidateQueries({ queryKey: ["contracts"] });
      if (outcome === "Won") pushToast("Marked Won. Its contract is ready in Contracts.");
      return r.contract_id;
    } catch (e) {
      const r = (e as { response?: { status?: number; data?: { detail?: unknown } } }).response;
      const d = r?.data?.detail;
      setError(r?.status && r.status < 500 && typeof d === "string" ? d : "Couldn't save the outcome. Please try again.");
      return null;
    }
  };

  /**
   * Set a verdict straight from a list row. Wraps the same optimistic path the detail sheet
   * uses, so a decision made here and one made there behave identically; the only addition
   * is a per-row busy id, because a row's buttons sit under the cursor and are trivially
   * double-clickable while the write is still in flight.
   */
  const onQuickDecision = async (id: string, decision: BidDecision) => {
    if (decidingId) return;
    setDecidingId(id);
    try {
      await onSetDecision(id, decision);
    } finally {
      setDecidingId(null);
    }
  };

  const onApproveCapture = async (id: string) => {
    setCapturing(true);
    setError(null);
    try {
      await approveCapture(id);
      loadCounts(); // now 'processing'
      for (let i = 0; i < 90; i++) {
        await sleep(5000);
        const fresh = await fetchOpportunity(id);
        if (fresh.captured_at) {
          putOpp(fresh);
          break;
        }
      }
      loadCounts();
      void reload();
    } catch {
      setError("Capture failed. Try again in a minute.");
    } finally {
      setCapturing(false);
    }
  };

  const onRunOutreach = async (id: string) => {
    setOutreachBusy(id);
    setError(null);
    const before = selectedOpp?.id === id ? selectedOpp?.outreach_drafted_at ?? null : null;
    try {
      await runOutreach(id);
      for (let i = 0; i < 60; i++) {
        await sleep(5000);
        const fresh = await fetchOpportunity(id);
        if (fresh.outreach_drafted_at && fresh.outreach_drafted_at !== before) {
          putOpp(fresh);
          break;
        }
      }
    } catch {
      setError("Couldn't draft outreach. Try again in a minute.");
    } finally {
      setOutreachBusy(null);
    }
  };

  const onRunOutreachOne = async (id: string, email: string) => {
    setOutreachOne(email);
    setError(null);
    const draftBefore =
      selectedOpp?.id === id
        ? selectedOpp?.outreach_drafts?.find((d) => (d.to ?? "").toLowerCase() === email.toLowerCase())?.body
        : undefined;
    try {
      await runOutreachOne(id, email);
      for (let i = 0; i < 30; i++) {
        await sleep(4000);
        const fresh = await fetchOpportunity(id);
        const d = fresh.outreach_drafts?.find((x) => (x.to ?? "").toLowerCase() === email.toLowerCase());
        if (d && d.body !== draftBefore) {
          putOpp(fresh);
          break;
        }
      }
    } catch {
      setError("Couldn't regenerate this email. Try again in a minute.");
    } finally {
      setOutreachOne(null);
    }
  };

  // The server already applied the status filter + facets + search + calendar day, so the
  // loaded page IS the visible list. (`availableDates` and `counts` come from the server too.)
  //
  // Deferred, per plan 5.2: React paints the *previous* list while it renders the next one
  // at low priority, so a keystroke never blocks on reconciling 50 rows — and everything
  // derived below is derived from the same snapshot that is actually on screen, instead of
  // disagreeing with it for a frame.
  const deferredRows = useDeferredValue(rows);

  // Column sort for the pipeline TABLE. Client-side over the loaded window (the server
  // already applied filters/search); clicking a header cycles asc → desc, clicking another
  // column starts fresh. `null` key = server order (priority-ish), which is the default.
  type SortKey = "title" | "agency" | "response_deadline" | "priority_score";
  const [sortKey, setSortKey] = useState<SortKey | null>(null);
  const [sortDir, setSortDir] = useState<"asc" | "desc">("asc");
  /**
   * Click a column to sort it; click again to reverse; click a third time to drop back to
   * the server's default order.
   *
   * The third state is what let the separate "Sort" dropdown be deleted. That dropdown
   * offered exactly the four keys these headers already carry, so the surface had two
   * controls driving one piece of state — and the only thing it could express that a
   * header could not was "Default". Now the headers own it.
   */
  const onSort = useCallback((key: SortKey) => {
    setSortKey((prevKey) => {
      if (prevKey !== key) {
        setSortDir("asc");
        return key;
      }
      let cleared = false;
      setSortDir((prevDir) => {
        if (prevDir === "asc") return "desc";
        cleared = true;
        return "asc";
      });
      return cleared ? null : key;
    });
  }, []);

  const visible = useMemo(() => {
    if (!sortKey) return deferredRows;
    const dir = sortDir === "asc" ? 1 : -1;
    const val = (o: Opportunity): number | string => {
      if (sortKey === "response_deadline") {
        const d = o.response_deadline ? new Date(o.response_deadline).getTime() : NaN;
        return isNaN(d) ? 8.64e15 : d; // undated rows sort to the end
      }
      if (sortKey === "priority_score") return o.priority_score ?? -1;
      return ((o[sortKey] as string) ?? "").toLowerCase();
    };
    return [...deferredRows].sort((a, b) => {
      const av = val(a), bv = val(b);
      return av < bv ? -dir : av > bv ? dir : 0;
    });
  }, [deferredRows, sortKey, sortDir]);

  // Rows still awaiting a verdict — the "Select all / Analyze N" bar's population.
  const pickable = useMemo(() => visible.filter((o) => !o.bid_decision), [visible]);

  // A bigger window is in flight while the rendered page is still the smaller one. Note this
  // is NOT plain `isFetching`: a background poll refetch must not turn the button into a
  // progress state.
  const loadingMore = listQuery.isFetching && visible.length < limit && visible.length < total;

  // Infinite scroll: widen the window as the sentinel nears the viewport, so the pipeline
  // grows on scroll instead of a "Load more" click. Same `setListWindow` the button used.
  const loadMoreRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = loadMoreRef.current;
    if (!el) return;
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting && !loadingMore && visible.length < total) {
          setListWindow({ params, extra: extra + PAGE });
        }
      },
      { rootMargin: "400px" },
    );
    obs.observe(el);
    return () => obs.disconnect();
  // pipeMode: the sentinel unmounts on the board and remounts on the list — re-observe on switch.
  }, [loadingMore, visible.length, total, params, extra, pipeMode]);

  // The open opp's full record (enriched, lazy-loaded). Falls back to the slim list row while
  // the detail fetch is in flight, so the header/title don't flash empty.
  const selected = selectedOpp ?? rows.find((o) => o.id === selectedId) ?? null;
  return (
    <main className="console">
      <SideNav
        user={user}
        isAdmin={isAdmin}
        view={view}
        onNavigate={navigate}
        onSignOut={onSignOut}
      />
      <div className={`workspace ${view === "callplan" ? "" : "no-bidbar"}`}>
        {view === "callplan" && (
          <BidSidebar bids={bidOpps} selectedId={selectedId} onOpen={openOpp} />
        )}
        <div className="main">
        {/* Wraps ONLY the swapping content — not the shell — so the top bar and Bid sidebar
            stay put while the view morphs. Fired by switchView(); an unrouted update
            renders instantly. */}
        <PageTransition>
      {view === "today" ? (
        <section className="graph-pane">
          <TodayView
            onOpenOpportunity={openOpp}
            onOpenDocuments={openOppDocuments}
            onOpenRequirements={openOppRequirements}
            onPrepCall={prepCallFor}
            onOpenMail={() => navigate("dashboard")}
          />
        </section>
      ) : view === "dashboard" ? (
        <section className="graph-pane">
          {/* isPending, never isFetching: the 5s poll must not blank the agenda. */}
          <DashboardView
            opps={bidOpps}
            loading={bidsQ.isPending}
            onOpen={openOpp}
            // Every figure on the Dashboard is a population; handing the matching status to
            // the Pipeline is what turns "1,552 undecided" into somewhere to go.
            onNavigatePipeline={(status) => {
              setFilter(status);
              navigate("pipeline");
            }}
          />
        </section>
      ) : view === "callplan" ? (
        <section className="graph-pane">
          <CallPlanView />
        </section>
      ) : view === "contacts" ? (
        <section className="graph-pane">
          <ConnectBar
            connected={outlookConnected}
            connectedLabel="Contacts connected (Outlook)"
            connectLabel="Connect your Contacts (Outlook)"
            hint="Syncs your Outlook address book + email correspondents into your private contact graph."
            busy={connecting}
            resyncing={resyncing}
            onConnect={onConnectOutlook}
            onDisconnect={onDisconnectOutlook}
            onResync={onResyncContacts}
          />
          <ContactsGraph />
        </section>
      ) : view === "documents" ? (
        <section className="graph-pane">
          {/* A company's files are in one place, so once one is connected the other is hidden. */}
          {isAdmin && !driveConnected && (
            <ConnectBar
              connected={spConnected}
              connectedLabel="Library connected (SharePoint)"
              connectLabel="Connect your Library (SharePoint)"
              hint="Org-wide. Crawls your SharePoint document structure so agents can ground on your library. Microsoft will show two sign-in confirmations back-to-back (one click here starts both)."
              busy={spConnecting}
              resyncing={spResyncing}
              onConnect={onConnectSharePoint}
              onDisconnect={onDisconnectSharePoint}
              onResync={onResyncSharePoint}
              extraAction={{ label: "Select folders", onClick: () => setSpPickerOpen(true) }}
            />
          )}
          {isAdmin && !spConnected && (
            <ConnectBar
              connected={driveConnected}
              connectedLabel="Library connected (Google Drive)"
              connectLabel="Connect your Library (Google Drive)"
              hint="Org-wide. Reads this Google account's My Drive and shared drives so agents can ground on your library. Bids are saved in a Collecct Bids folder there."
              busy={driveConnecting}
              busyLabel="Opening Google…"
              resyncing={spResyncing}
              onConnect={onConnectGoogleDrive}
              onDisconnect={onDisconnectGoogleDrive}
              onResync={onResyncSharePoint}
              extraAction={{ label: "Select folders", onClick: () => setSpPickerOpen(true) }}
            />
          )}
          <SharePointGraph isAdmin={isAdmin} />
        </section>
      ) : view === "contracts" ? (
        <section className="graph-pane">
          <ContractsView />
        </section>
      ) : view === "upcoming" ? (
        <section className="graph-pane">
          <UpcomingView isAdmin={isAdmin} />
        </section>
      ) : view === "org" ? (
        <section className="graph-pane">
          <OrgPanel meEmail={user.email} isAdmin={isAdmin} />
        </section>
      ) : (
        <div className="pipeline">
          {/* The five groups the team sorts its work into. A push, not a replace, so the browser's
              Back returns to the group you came from. */}
          <div className="pipe-groups" role="tablist" aria-label="Pipeline groups">
            {GROUP_KEYS.map((g) => (
              <button
                key={g}
                type="button"
                role="tab"
                aria-selected={urlParams.group === g}
                className={`pipe-group${urlParams.group === g ? " on" : ""}`}
                onClick={() => void setUrlParams({ group: g }, { history: "push" })}
              >
                {GROUP_LABELS[g]}
                {g !== "all" && groupCounts[g] != null && <span className="c">{groupCounts[g]}</span>}
              </button>
            ))}
          </div>
          <FilterBar
            filters={FILTERS.map((f) => ({ key: f.key, label: f.label }))}
            filter={filter}
            onFilter={setFilter}
            counts={counts}
            facets={facets}
            onFacets={setFacets}
            options={facetOptions}
            onClear={() => setFacets(EMPTY_FACETS)}
          />
          <div className="pipeline-panes">
      {/* ---------------- master list ---------------- */}
      <section className="list">
        <div className="list-head">
          <div className="list-head-row">
            <h2>
              Opportunities
              <span className="c">{total}</span>
            </h2>
            <div className="list-head-actions">
              <div className="seg" role="group" aria-label="Pipeline layout">
                <button
                  className={`seg-btn ${pipeMode === "list" ? "on" : ""}`}
                  aria-pressed={pipeMode === "list"}
                  onClick={() => setPipeMode("list")}
                >
                  List
                </button>
                <button
                  className={`seg-btn ${pipeMode === "board" ? "on" : ""}`}
                  aria-pressed={pipeMode === "board"}
                  onClick={() => setPipeMode("board")}
                >
                  Board
                </button>
              </div>
              <button className="mini-btn" onClick={() => setAddOppOpen(true)}>
                + Add opportunity
              </button>
            </div>
          </div>
          <input
            className="search"
            placeholder="Search title, agency, solicitation #…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {(() => {
            if (pickable.length === 0) return null;
            const allOn = pickable.every((o) => picked.has(o.id));
            return (
              <div className="sel-bar">
                <button
                  className="sel-link"
                  onClick={() =>
                    setPicked((prev) => {
                      const next = new Set(prev);
                      if (allOn) pickable.forEach((o) => next.delete(o.id));
                      else pickable.forEach((o) => next.add(o.id));
                      return next;
                    })
                  }
                >
                  {allOn ? "Clear all" : `Select all ${pickable.length} loaded`}
                </button>
                <button
                  className="mini-btn"
                  disabled={picked.size === 0 || analyzingSel}
                  onClick={onAnalyzeSelected}
                >
                  {analyzingSel ? "Analyzing…" : `Analyze ${picked.size} selected →`}
                </button>
              </div>
            );
          })()}
        </div>
        {pipeMode === "board" && !BOARD_STATUSES.has(filter) && (
          <div className="board-note">
            The board groups by verdict, so this filter shows as a list.
          </div>
        )}
        {pipeMode === "board" && BOARD_STATUSES.has(filter) ? (
          <PipelineBoard
            params={boardParams}
            statusFilter={filter}
            counts={counts}
            selectedId={selectedId}
            decidingId={decidingId}
            busyLabel={(o) => activityChip(o)?.label ?? null}
            priColor={priColor}
            onHover={prefetchOpp}
            onOpen={(id) => {
              setSelectedId(id);
              setTab("info");
            }}
            onDecide={onQuickDecision}
          />
        ) : (
        <div className="rows">
          <table className="opp-table">
            <thead>
              <tr>
                <th className="col-chk" aria-hidden />
                {([
                  ["title", "Opportunity"],
                  ["agency", "Agency"],
                ] as [SortKey, string][]).map(([k, label]) => (
                  <th
                    key={k}
                    className={`sortable ${sortKey === k ? "sorted" : ""}`}
                    onClick={() => onSort(k)}
                  >
                    {label}
                    <span className="sort-caret">{sortKey === k ? (sortDir === "asc" ? "↑" : "↓") : ""}</span>
                  </th>
                ))}
                <th>Decision</th>
                {([
                  ["response_deadline", "Deadline"],
                  ["priority_score", "Priority"],
                ] as [SortKey, string][]).map(([k, label]) => (
                  <th
                    key={k}
                    className={`sortable num ${sortKey === k ? "sorted" : ""}`}
                    onClick={() => onSort(k)}
                  >
                    {label}
                    <span className="sort-caret">{sortKey === k ? (sortDir === "asc" ? "↑" : "↓") : ""}</span>
                  </th>
                ))}
                <th>Source</th>
              </tr>
            </thead>
            <tbody>
              {/* THE LOADING RULE. The single empty branch is reachable only when there is
                  nothing to show; a refetch keeps the rows it has and reports in the footer. */}
              {visible.length === 0 ? (
                <tr className="opp-empty">
                  <td colSpan={7}>
                    {listQuery.isFetching ? (
                      "Loading…"
                    ) : filter === "all" &&
                      activeFacetCount(facets) === 0 &&
                      !viewingDate &&
                      !debouncedQuery ? (
                      "No opportunities yet — pull from SAM.gov or upload an Excel to begin."
                    ) : viewingDate ? (
                      `No fresh opportunities posted on ${fmtDate(viewingDate)}.`
                    ) : activeFacetCount(facets) > 0 ? (
                      <>
                        No opportunities match your filters.{" "}
                        <button className="sel-link" onClick={() => setFacets(EMPTY_FACETS)}>
                          Clear filters
                        </button>
                      </>
                    ) : (
                      "Nothing in this view."
                    )}
                  </td>
                </tr>
              ) : (
                visible.map((o) => {
                  const chip = activityChip(o);
                  const overdue =
                    o.response_deadline && new Date(o.response_deadline).getTime() < Date.now();
                  const selectable = !o.bid_decision && !isIngesting(o);
                  return (
                    <tr
                      key={o.id}
                      className={`opp-row ${o.id === selectedId ? "sel" : ""}`}
                      tabIndex={0}
                      // Warm the full record before the click lands — hover AND focus, so
                      // keyboard users get the same instant open. prefetchQuery honours
                      // staleTime, so sweeping the list is not 50 requests.
                      onMouseEnter={() => prefetchOpp(o.id)}
                      onFocus={() => prefetchOpp(o.id)}
                      onClick={() => {
                        setSelectedId(o.id);
                        setTab("info");
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setSelectedId(o.id);
                          setTab("info");
                        }
                      }}
                    >
                      <td className="col-chk" onClick={(e) => e.stopPropagation()}>
                        {selectable && (
                          <span
                            className={`chk ${picked.has(o.id) ? "on" : ""}`}
                            role="checkbox"
                            aria-checked={picked.has(o.id)}
                            title="Select for analysis"
                            onClick={(e) => toggleSelect(o.id, e)}
                          >
                            {picked.has(o.id) ? "✓" : ""}
                          </span>
                        )}
                      </td>
                      <td className="col-title">
                        <div className="ot-title">{o.title}</div>
                        {o.solicitation_number && (
                          <div className="ot-sub">{o.solicitation_number}</div>
                        )}
                      </td>
                      <td className="col-agency">{o.agency || "—"}</td>
                      <td className="col-stage" onClick={(e) => e.stopPropagation()}>
                        <span className={`badge row-badge ${chip ? chip.cls : badgeClass(o.bid_decision)}`}>
                          {chip ? chip.label : o.bid_decision ?? "Not analysed"}
                        </span>
                        {/* An in-flight row (ingesting / capture running) has no verdict to
                            set yet, so it keeps the plain chip and no controls. */}
                        {!chip && (
                          <span className="row-dec">
                            {(["Bid", "Watch", "No-Bid"] as BidDecision[]).map((d) => (
                              <button
                                key={d}
                                type="button"
                                className={`rd-btn ${d === o.bid_decision ? `on ${badgeClass(d)}` : ""}`}
                                disabled={decidingId === o.id}
                                aria-pressed={d === o.bid_decision}
                                title={`Mark ${d}`}
                                onClick={() => onQuickDecision(o.id, d)}
                              >
                                {d === "No-Bid" ? "No-bid" : d}
                              </button>
                            ))}
                          </span>
                        )}
                      </td>
                      <td className={`col-deadline num ${overdue ? "overdue" : ""}`}>
                        {fmtDate(o.response_deadline)}
                        {/* A date in the past beside a "Bid" badge read as a live bid. */}
                        {overdue && <span className="dl-closed">Closed</span>}
                      </td>
                      <td className="col-pri num">
                        <span className="pri-dot" style={{ background: priColor(o.priority_score) }} />
                        {priorityName(o.priority_score) ?? "—"}
                      </td>
                      <td className="col-source">
                        {o.source === "sam.gov" ? (
                          <span className="src-tag">SAM.gov</span>
                        ) : o.source === "manual" ? (
                          <span className="src-tag manual">Manual</span>
                        ) : null}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
          {/* Infinite-scroll sentinel: the observer above widens the window as this nears the
              viewport. Only mounted while there's more to load. */}
          {visible.length > 0 && visible.length < total && (
            <div ref={loadMoreRef} className="load-sentinel" aria-hidden />
          )}
        </div>
        )}
        {/* The footer is the ONLY thing that moves during a refetch. It is always mounted at
            a fixed height so the rows above it never shift when a fetch starts or ends. */}
        {/* aria-hidden, not aria-live: the in-flight poll re-enters this state every 5s while
            anything is ingesting, and a screen reader announcing "Updating…" twelve times a
            minute is worse than silence. The rows themselves are the accessible signal. */}
        {!(pipeMode === "board" && BOARD_STATUSES.has(filter)) && (
        <div
          className="flex h-6 shrink-0 items-center justify-center gap-2 text-[11px] text-muted-foreground"
          aria-hidden
        >
          {loadingMore ? (
            <>
              <span className="size-3 animate-spin rounded-full border-2 border-current border-t-transparent" />
              Loading more…
            </>
          ) : listQuery.isFetching && visible.length > 0 ? (
            <>
              <span className="size-3 animate-spin rounded-full border-2 border-current border-t-transparent" />
              Updating…
            </>
          ) : total > 0 ? (
            `${visible.length} of ${total}`
          ) : null}
        </div>
        )}
      </section>

      {/* ---------------- detail (slide-over sheet) ---------------- */}
      {/* Scrim: click-away closes the sheet. Present only while a row is open, so it never
          eats clicks on the table behind it. */}
      <div
        className={`detail-scrim ${selectedId ? "open" : ""}`}
        onClick={() => setSelectedId(null)}
        aria-hidden
      />
      <section
        className={`detail ${selectedId ? "open" : ""}`}
        style={detailWidth ? { width: `${detailWidth}px` } : undefined}
        role="dialog"
        aria-modal="true"
      >
        {/* Drag the left edge to resize. */}
        <div
          className="detail-resize"
          onMouseDown={startDetailResize}
          role="separator"
          aria-orientation="vertical"
          title="Drag to resize"
        />
        <div className="sheet-actions">
          {/* The sheet now opens wide, so this narrows it for reading beside the list —
              the inverse of what it used to do. `null` means "the CSS default", which is
              the wide one. */}
          <button
            className="sheet-btn"
            onClick={() =>
              setDetailWidth(detailWidth ? null : Math.min(720, Math.round(window.innerWidth * 0.82)))
            }
            aria-label={detailWidth ? "Widen the panel" : "Narrow the panel"}
            title={detailWidth ? "Widen" : "Narrow"}
          >
            {detailWidth ? "⤢" : "⤡"}
          </button>
          <button
            className="sheet-btn"
            onClick={() => setSelectedId(null)}
            aria-label="Close"
            title="Close"
          >
            ✕
          </button>
        </div>
        {!selected ? (
          selectedId && detailLoading ? (
            <div className="empty-detail">
              <div className="big">Loading…</div>
            </div>
          ) : (
            <div className="empty-detail">
              <div className="big">Select an opportunity</div>
              <div>Pick one from the list to see its verdict, contacts, and documents.</div>
            </div>
          )
        ) : (
          <Detail
            opp={selected}
            capturing={capturing}
            isAdmin={isAdmin}
            members={members}
            onAssign={(ids) => onAssign(selected.id, ids)}
            onApproveCapture={() => onApproveCapture(selected.id)}
            onSetDecision={(d) => onSetDecision(selected.id, d)}
            onSetOutcome={(o) => onSetOutcome(selected.id, o)}
            outreachBusy={outreachBusy === selected.id}
            onRunOutreach={() => onRunOutreach(selected.id)}
            outreachOne={outreachOne}
            onRunOutreachOne={(email) => onRunOutreachOne(selected.id, email)}
            onContactsChange={(contacts) => onContactsChange(selected.id, contacts)}
          />
        )}
      </section>
          </div>
        </div>
      )}
        </PageTransition>
        </div>
      </div>

      {reviewOpen && (
        <ContactReviewModal
          contacts={reviewContacts}
          loading={reviewLoading}
          error={reviewError}
          onConfirm={onConfirmContacts}
          onClose={() => setReviewOpen(false)}
        />
      )}

      {spPickerOpen && (
        <SharePointFolderPicker
          onClose={() => setSpPickerOpen(false)}
          onSaved={() => {
            setSpPickerOpen(false);
            onResyncSharePoint(); // apply the new selection immediately
          }}
        />
      )}

      {addOppOpen && (
        <AddOpportunityModal
          onClose={() => setAddOppOpen(false)}
          onCreated={(r) => {
            setAddOppOpen(false);
            // The new manual opp starts "ingesting" → refresh the list + counts (which arms the
            // in-flight poll), then open it so its docs/verdict land as they finish.
            void reload();
            loadCounts();
            setSelectedId(r.opportunity_id);
          }}
        />
      )}

    </main>
  );
}

// A connect / disconnect / resync strip shown at the top of the Contacts and
// Library sections (the connection lives WHERE its data lives, not in the nav).
function ConnectBar({
  connected,
  connectedLabel,
  connectLabel,
  hint,
  busy,
  busyLabel = "Opening Microsoft…",
  resyncing,
  onConnect,
  onDisconnect,
  onResync,
  extraAction,
}: {
  connected: boolean;
  connectedLabel: string;
  connectLabel: string;
  hint: string;
  busy: boolean;
  busyLabel?: string;
  resyncing: boolean;
  onConnect: () => void;
  onDisconnect: () => void;
  onResync: () => void;
  extraAction?: { label: string; onClick: () => void };
}) {
  return (
    <div className={`connect-bar ${connected ? "on" : ""}`}>
      <span className="cb-dot" />
      <div className="cb-text">
        <div className="cb-title">{connected ? connectedLabel : connectLabel}</div>
        <div className="cb-hint">{hint}</div>
      </div>
      {connected ? (
        <div className="cb-actions">
          {extraAction && (
            <button className="mini-btn" onClick={extraAction.onClick}>
              {extraAction.label}
            </button>
          )}
          <button className="mini-btn" onClick={onResync} disabled={resyncing}>
            {resyncing ? "Refreshing…" : "Refresh"}
          </button>
          <button className="sel-link" onClick={onDisconnect} disabled={busy}>
            {busy ? "…" : "Disconnect"}
          </button>
        </div>
      ) : (
        <div className="cb-actions">
          <button className="mini-btn" onClick={onConnect} disabled={busy}>
            {busy ? busyLabel : "Connect"}
          </button>
        </div>
      )}
    </div>
  );
}

// The Dashboard: an at-a-glance view of the pipeline — what's pending, what's
// done, what's in pursuit — plus a due-date agenda (keyed on the response
// deadline, with human-relative labels like "Due tomorrow" / "Due Aug 2028").
function CallPlanView() {
  // A QUERY, not useState+useEffect+fetch. Every tab switch remounts this component, and the
  // old shape refetched the whole call sheet from zero behind a blank loading state each
  // time — five round trips across six navigations, on the app's slowest endpoint. Cached,
  // returning to the tab is instant and the refresh happens behind the rendered list.
  const qc = useQueryClient();
  const callsQ = useQuery(callPlanQuery());
  const calls = callsQ.data ?? NO_CALLS;
  const loading = callsQ.isPending;
  // Seeded from the store when Today's "Prep the call" navigated here, so the dialog is
  // already open on arrival. Read once at mount and cleared, so coming back to the Call Plan
  // later doesn't re-open a dialog the rep already closed.
  const prepCallFor = useUiStore((s) => s.prepCallFor);
  const setPrepCallFor = useUiStore((s) => s.setPrepCallFor);
  const [prepOpp, setPrepOpp] = useState<string | null>(prepCallFor);
  const [filters, setFilters] = useState<CallFilters>(EMPTY_CALL_FILTERS);
  const pushToast = useToastStore((s) => s.push);

  useEffect(() => {
    if (callsQ.isError) pushToast("Couldn't load the call plan — is the backend running?");
  }, [callsQ.isError, pushToast]);

  // Consume the hand-off exactly once. The local state above already picked it up on mount;
  // clearing it here stops a later visit re-opening the same dialog.
  useEffect(() => {
    if (prepCallFor) setPrepCallFor(null);
  }, [prepCallFor, setPrepCallFor]);

  const update = async (callId: string, status: string) => {
    // Optimistic against the CACHE now, so the row updates instantly and a background
    // refetch cannot resurrect the old status mid-flight.
    qc.setQueryData<CallPlanItem[]>(queryKeys.callPlan, (prev) =>
      (prev ?? []).map((c) => (c.call_id === callId ? { ...c, status } : c)),
    );
    try {
      await setCallStatus(callId, status);
    } catch {
      pushToast("Couldn't update the call — reverting.");
      void qc.invalidateQueries({ queryKey: queryKeys.callPlan });
    }
  };

  const active = calls.filter((c) => c.status === "Planned");
  // The pursuit whose call-prep dialog is open (one tab per contact).
  const prepping = calls.find((c) => c.opportunity_id === prepOpp) ?? null;

  // Every agency on the sheet, for the Agency picker.
  const agencyOptions = useMemo(
    () => Array.from(new Set(calls.map((c) => c.agency).filter(Boolean) as string[])).sort(),
    [calls],
  );

  const counts = useMemo(
    () => ({
      planned: calls.filter((c) => c.status === "Planned").length,
      done: calls.filter((c) => c.status === "Done").length,
      dismissed: calls.filter((c) => c.status === "Dismissed").length,
      all: calls.length,
    }),
    [calls],
  );

  const ordered = useMemo(() => {
    const needle = filters.q.trim().toLowerCase();
    const rows = calls.filter((c) => {
      if (filters.status !== "all") {
        const want = { planned: "Planned", done: "Done", dismissed: "Dismissed" }[filters.status];
        if (c.status !== want) return false;
      }
      if (filters.agencies.length && !filters.agencies.includes(c.agency ?? "")) return false;
      if (filters.due !== "any") {
        const { days } = dueLabel(c.response_deadline);
        if (days == null) return false;
        if (filters.due === "overdue" ? days >= 0 : days < 0 || days > Number(filters.due))
          return false;
      }
      if (needle) {
        const hay = [
          c.opportunity_title, c.agency, c.talking_point, c.poc_name, c.poc_email,
          ...(c.contacts ?? []).flatMap((p) => [p.name, p.email, p.company]),
        ]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });
    // Unresolved first within the current selection — a done call shouldn't sit above a
    // pursuit still waiting on a call.
    return [
      ...rows.filter((c) => c.status === "Planned"),
      ...rows.filter((c) => c.status !== "Planned"),
    ];
  }, [calls, filters]);

  return (
    <div className="callplan">
      <div className="cp-head">
        <h2>
          Calls{" "}
          <span className="c" title={`${active.length} still to call`}>
            {ordered.length}
          </span>
        </h2>
        <div className="cp-sub">
          The pursuits you&apos;ve marked <b>Bid</b>, and who to speak to on each — your
          consolidated call sheet.
        </div>
      </div>

      {calls.length > 0 && (
        <CallPlanFilters
          filters={filters}
          onChange={setFilters}
          agencyOptions={agencyOptions}
          counts={counts}
          onClear={() => setFilters(EMPTY_CALL_FILTERS)}
        />
      )}

      {loading ? (
        <div className="cp-empty">Loading…</div>
      ) : calls.length === 0 ? (
        <div className="cp-empty">
          Nothing to call on yet. A pursuit lands here once capture has run on it, or when the
          Analyst marks an opportunity <b>Bid</b> with a recommended outreach.
        </div>
      ) : ordered.length === 0 ? (
        <div className="cp-empty">
          No calls match these filters.{" "}
          <button className="sel-link" onClick={() => setFilters(EMPTY_CALL_FILTERS)}>
            Clear them
          </button>
        </div>
      ) : (
        <div className="cp-list">
          {ordered.map((c) => (
            <div
              className={`cp-card ${c.status !== "Planned" ? "muted" : ""}`}
              key={c.opportunity_id}
            >
              <div className="cp-top">
                <div style={{ minWidth: 0 }}>
                  <div className="cp-title">{c.opportunity_title ?? "Opportunity"}</div>
                  {c.agency && <div className="cp-agency">{c.agency}</div>}
                </div>
                <div className="cp-metric">
                  {c.priority_score != null && (
                    <span className="pscore">
                      <b>{priorityName(c.priority_score)}</b> priority
                    </span>
                  )}
                  {c.response_deadline && (
                    <span className="cp-due">due {fmtDate(c.response_deadline)}</span>
                  )}
                </div>
              </div>
              {c.talking_point && <div className="cp-talk">“{c.talking_point}”</div>}
              <div className="cp-foot">
                <span className="cp-contact">
                  {c.poc_name || c.poc_email || "Contracting office"}
                  {c.poc_email && c.poc_name ? ` · ${c.poc_email}` : ""}
                </span>
                <div className="cp-actions">
                  {(c.contacts?.length ?? 0) > 0 && (
                    <button
                      className="mini-btn"
                      onClick={() => setPrepOpp(c.opportunity_id)}
                      title="Open the call prep — one brief per person"
                    >
                      Prep calls
                      <span className="cp-ct">{c.contacts!.length}</span>
                    </button>
                  )}
                  {/* Done/Dismiss act on the Analyst's call row. A pursuit that reached
                      capture without one has nothing to mark — it just preps calls. */}
                  {!c.call_id ? (
                    c.captured && <span className="cp-status done">Captured</span>
                  ) : c.status === "Planned" ? (
                    <>
                      <button
                        className="mini-btn secondary"
                        onClick={() => update(c.call_id!, "Done")}
                      >
                        Mark done
                      </button>
                      <button className="sel-link" onClick={() => update(c.call_id!, "Dismissed")}>
                        Dismiss
                      </button>
                    </>
                  ) : (
                    <>
                      <span className={`cp-status ${c.status.toLowerCase()}`}>{c.status}</span>
                      <button className="sel-link" onClick={() => update(c.call_id!, "Planned")}>
                        Reopen
                      </button>
                    </>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {prepping && (
        <CallBriefDialog
          opportunityId={prepping.opportunity_id}
          title={prepping.opportunity_title ?? "Opportunity"}
          contacts={prepping.contacts ?? []}
          onClose={() => setPrepOpp(null)}
        />
      )}
    </div>
  );
}

function Detail({
  opp,
  capturing,
  isAdmin,
  members,
  onAssign,
  onApproveCapture,
  onSetDecision,
  onSetOutcome,
  outreachBusy,
  onRunOutreach,
  outreachOne,
  onRunOutreachOne,
  onContactsChange,
}: {
  opp: Opportunity;
  capturing: boolean;
  isAdmin: boolean;
  members: TeamMember[];
  onAssign: (userIds: string[]) => void;
  onApproveCapture: () => void;
  onSetDecision: (d: BidDecision) => void;
  onSetOutcome: (o: Outcome | null) => Promise<string | null>;
  outreachBusy: boolean;
  onRunOutreach: () => void;
  outreachOne: string | null;
  onRunOutreachOne: (email: string) => void;
  onContactsChange: (contacts: RecommendedContact[]) => Promise<void>;
}) {
  const tab = useUiStore((s) => s.tab);
  const setTab = useUiStore((s) => s.setTab);
  const captured = !!opp.captured_at;
  const docs = opp.documents ?? [];
  const calls = opp.calls ?? [];
  const tasks = opp.tasks ?? [];
  const canCapture = opp.bid_decision === "Bid";
  // A Quick quote (GSA RFQ) company answers an RFQ that is already out, so it has no capture
  // stage. One captured before the company switched flows keeps its footer (its mail button).
  const quickQuote = useQuery(organizationQuery()).data?.org?.workflow?.task_flow === "gsa_quote";
  // A bid someone added themselves is already their go-ahead, so it skips the capture approval
  // and its footer goes straight to the package. So does any bid once its capture is done.
  const ownBid = addedByPerson(opp);
  const pkg = useQuery(bidPackageQuery(opp.id)).data;
  const pkgBuilt = wasBuilt(pkg);
  const pkgBuilding = pkg?.status === "building";
  const askBuild = useUiStore((s) => s.setBuildPackageFor);
  const teamGate = useTeamGate(opp);
  // What the footer is doing about a build it was asked for: reading first, then starting.
  const autoStart = usePackageAutoStart(opp);
  // The footer button starts a build too, so it carries the same pricing-and-cost notice.
  const alsoPrices = useBuildAlsoPrices(opp.id, !!opp.id);
  const showCaptureFoot = captured || !quickQuote || ownBid;
  const [assignOpen, setAssignOpen] = useState(false);
  // Open the list of what to submit and bring a step's own part of it (the price line, the
  // send block) into view, so the button lands on the thing it names.
  const goToStep = (step: "price" | "send") => {
    setTab("requirements");
    window.setTimeout(() => {
      document.querySelector(`[data-step="${step}"]`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 350);
  };

  // Read live, not from `opp`: this pane holds its own copy of the opportunity, which a tick in
  // the checklist doesn't refresh.
  const reqItems = (useQuery(requirementsQuery(opp.id)).data?.items ?? []).filter((i) => !i.replaced_by_package);
  const capGaps = useQuery(capabilityQuery(opp.id)).data?.stats?.gaps;
  // What stands between the drafts and sending: the number worth seeing without opening the tab.
  const toFix = (pkg?.grades ?? []).reduce((n, g) => n + g.summary.could_disqualify, 0);

  // One line of truth for where this bid is; the step bar, the section badges and the footer
  // all read it, so they can no longer disagree.
  const progress = useBidProgress(opp, ownBid);

  // Four sections instead of eight tabs. The eight views still exist (and keep their keys, so
  // every link into one still works); related ones now sit together under one heading.
  type GroupKey = "overview" | "proposal" | "people" | "files";
  const groups: { key: GroupKey; label: string; count?: number | string; views: { key: TabKey; label: string; count?: number | string }[] }[] = [
    {
      key: "overview",
      label: "Overview",
      views: [
        { key: "info", label: "Summary" },
        // Who we are up against, beside whether to bid.
        { key: "market", label: "Market" },
        // What we offer and who with, beside the summary: decided before any document says it.
        { key: "solution", label: "Solution", count: pkg?.plan_status === "building" ? "building" : undefined },
        { key: "subcontractors", label: "Subcontractors" },
        { key: "capability", label: "Capability", count: capGaps ? `${capGaps} gaps` : undefined },
        // No count: the trail's length is not a to-do, and a number here would read as one.
        { key: "agent", label: "How it was decided" },
      ],
    },
    {
      key: "proposal",
      label: "Proposal",
      // What is written, not what is ticked: the number a person is actually waiting on.
      count: pkgBuilding ? "writing" : progress.toWrite ? `${progress.written}/${progress.toWrite}` : undefined,
      views: [
        { key: "requirements", label: "What to submit", count: reqItems.length || undefined },
        { key: "scorecard", label: "Review", count: pkgBuilding ? "writing" : toFix ? `${toFix} to fix` : undefined },
      ],
    },
    {
      key: "people",
      label: "People",
      count: opp.recommended_contacts?.length || undefined,
      views: [
        { key: "contacts", label: "Contacts", count: opp.recommended_contacts?.length || undefined },
        { key: "emails", label: "Emails" },
        { key: "activity", label: "Activity", count: tasks.length || undefined },
      ],
    },
    { key: "files", label: "Files", views: [{ key: "documents", label: "All files", count: docs.length || undefined }] },
  ];
  // The side buttons: every view is one click from the bid, grouped under a small heading.
  // (They used to be four sections with tabs inside, which was one level too many.)
  const sideItems = groups.flatMap((g) => g.views.map((v, i) => ({ ...v, heading: i === 0 ? g.label : undefined })));
  // The one step the bid is on now, said in a word next to its name.
  const phase = progress.sent ? "Sent" : progress.current?.label;

  const due = dueLabel(opp.response_deadline);
  const assigned = opp.assigned_to ?? [];

  return (
    <RecordLayout
      sections={sideItems}
      active={sideItems.some((v) => v.key === tab) ? tab : "info"}
      onSelect={setTab}
      header={
        <div className="detail-head record-head">
          {/* A bid is a page now, so it has a way back that says where it goes. */}
          <button type="button" className="sheet-back" onClick={() => useUiStore.getState().setSelectedId(null)}>
            <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
              <path d="M9.5 3.5L5 8l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            Back to the list
          </button>
          <div className="dh-top">
            <div>
              <h1>
                {opp.title}
                {phase && <span className="phase-pill">Phase: {phase}</span>}
              </h1>
              <div className="dh-sub">
                {opp.agency && <span>{opp.agency}</span>}
                {opp.solicitation_number && (
                  <>
                    <span className="sep">·</span>
                    <span className="sol">{opp.solicitation_number}</span>
                  </>
                )}
                {opp.set_aside && (
                  <>
                    <span className="sep">·</span>
                    <span>{opp.set_aside}</span>
                  </>
                )}
                {opp.response_deadline && (
                  <>
                    <span className="sep">·</span>
                    <span className={`dh-due ${due.tone === "overdue" ? "danger" : due.tone === "soon" ? "warn" : ""}`}>
                      Due {fmtDate(opp.response_deadline)}
                    </span>
                  </>
                )}
                {/* No verdict yet is the one state the Decision card can't express. */}
                {!opp.bid_decision && (
                  <>
                    <span className="sep">·</span>
                    <span className="badge none">{opp.ingesting ? "Being read and analysed…" : "Not analysed"}</span>
                  </>
                )}
              </div>
            </div>
            {opp.priority_score != null && (
              <div className="verdict-card">
                <div className="vp word" style={{ color: priInk(opp.priority_score) }}>
                  {priorityName(opp.priority_score)}
                </div>
                <div className="vl">Priority</div>
              </div>
            )}
          </div>
          <BidSteps progress={progress} onOpen={setTab} onReview={tab === "scorecard"} />
        </div>
      }
      rail={
        <>
          <RailDocuments opp={opp} onAll={() => setTab("documents")} />
        </>
      }
      footer={
        <>
      {showCaptureFoot && (
        <div className="detail-foot">
          {captured || ownBid ? (
            <>
              {/* One button, and it follows the steps to the end: write, review, price, send.
                  It used to stop at "View the scorecard", two steps short of a submitted bid. */}
              {!pkgBuilt ? (
                <button
                  className="btn primary"
                  disabled={pkgBuilding || autoStart !== "idle"}
                  onClick={() =>
                    // Who is on the team is asked first, once: the documents say who does the work.
                    teamGate(() => {
                      askBuild(opp.id);
                      setTab("requirements");
                    })
                  }
                >
                  {pkgBuilding || autoStart === "starting" ? (
                    <>
                      <span className="spin" />
                      Writing the documents…
                    </>
                  ) : autoStart === "reading" ? (
                    <>
                      <span className="spin" />
                      Reading the solicitation…
                    </>
                  ) : (
                    "Write the documents"
                  )}
                </button>
              ) : progress.current.key === "review" ? (
                <button className="btn primary" onClick={() => {
                  // Already on Review, or deep in another view: either way, land on the first finding.
                  setTab("scorecard");
                  requestAnimationFrame(() => requestAnimationFrame(() =>
                    document.querySelector("[data-review-top]")?.scrollIntoView({ behavior: "smooth", block: "start" })));
                }}>
                  {progress.toFix ? `Review ${progress.toFix} to fix` : "Review the drafts"}
                </button>
              ) : progress.current.key === "price" ? (
                <button className="btn primary" onClick={() => goToStep("price")} disabled={progress.current.state === "busy"}>
                  {progress.current.state === "busy" ? (
                    <>
                      <span className="spin" />
                      Pricing…
                    </>
                  ) : (
                    "Price this bid"
                  )}
                </button>
              ) : progress.sent ? (
                <button className="btn" onClick={() => setTab("documents")}>
                  Open the files
                </button>
              ) : (
                <button className="btn primary" onClick={() => goToStep("send")}>
                  Download and send
                </button>
              )}
              {captured && (
                <button
                  className="btn"
                  onClick={() => {
                    setTab("contacts");
                    onRunOutreach();
                  }}
                  disabled={outreachBusy || (opp.recommended_contacts ?? []).every((c) => !c.email)}
                  title="Draft an outreach email for each relevant contact"
                >
                  {outreachBusy ? (
                    <>
                      <span className="spin" />
                      Drafting mail…
                    </>
                  ) : opp.outreach_drafted_at ? (
                    "Redraft outreach emails"
                  ) : (
                    "Draft outreach emails"
                  )}
                </button>
              )}
            </>
          ) : (
            <button
              className="btn primary"
              onClick={onApproveCapture}
              disabled={capturing || !canCapture}
            >
              {capturing ? (
                <>
                  <span className="spin" />
                  Running capture…
                </>
              ) : (
                "Approve for capture"
              )}
            </button>
          )}
          {captured ? (
            <span className="foot-note">
              <b>{(opp.documents ?? []).filter((d) => d.agent_id !== "manual_upload").length} documents</b>{" "}
              generated · {fmtDate(opp.captured_at)}
            </span>
          ) : ownBid ? (
            <span className="foot-note">
              {pkgBuilt
                ? progress.sent
                  ? `${opp.stage}. Nothing left to do here.`
                  : progress.current.key === "review"
                    ? "The drafts are written. Check what could hold them back before they go out."
                    : progress.current.key === "price"
                      ? "The drafts are ready. The price is the last piece."
                      : progress.missing.length
                        ? `Not complete yet. No file for: ${progress.missing.join(", ")}. Add each one, or tick it if it isn't needed.`
                        : "Everything is ready. Download the files, send them yourself, then mark the bid Submitted."
                : autoStart === "reading"
                  ? "Writing starts by itself when the files are read. This takes a few minutes; you can leave this page open on any tab."
                  : pkgBuilding
                    ? "Writing every document takes 20 to 30 minutes. You can leave this page."
                    : `Writes every document this bid needs from one plan, then checks the drafts.${alsoPrices}`}
            </span>
          ) : !canCapture ? (
            <span className="foot-note">Only “Bid” opportunities advance to capture.</span>
          ) : (
            <span className="foot-note">Generates the capture plan + customer deliverables.</span>
          )}
        </div>
      )}
        </>
      }
    >
      <TeamQuestion opp={opp} onAdd={() => setTab("subcontractors")} />
      {tab === "info" && (
        <>
          {/* The bid's standing, on its first page: the right side is kept for the documents. */}
          <div className="bid-status">
          <RailCard title="Decision">
            {/* Manual override of the Analyst's verdict. */}
            <div className="rc-actions">
              {(["Bid", "Watch", "No-Bid"] as BidDecision[]).map((d) => (
                <button
                  key={d}
                  className={`dt-btn ${opp.bid_decision === d ? `on ${badgeClass(d)}` : ""}`}
                  onClick={() => onSetDecision(d)}
                  disabled={opp.bid_decision === d}
                  title={`Mark as ${d}`}
                >
                  {d}
                </button>
              ))}
            </div>
            {opp.decision_overridden && <div className="rc-note">Set by hand, not by the Analyst.</div>}
          </RailCard>

          <OutcomeCard opp={opp} onSetOutcome={onSetOutcome} />

          {isAdmin && (
            <RailCard title="Members">
              <div className="rc-actions">
                <button className="dt-btn" onClick={() => setAssignOpen(true)}>
                  {assigned.length > 0 ? `Assigned · ${assigned.length}` : "Assign…"}
                </button>
              </div>
              {assigned.length === 0 && <div className="rc-note">Unassigned, so open to everyone.</div>}
            </RailCard>
          )}
          {assignOpen && (
            <AssignModal
              oppTitle={opp.title}
              members={members}
              assigned={assigned}
              onSave={(ids) => onAssign(ids)}
              onClose={() => setAssignOpen(false)}
            />
          )}
          </div>
          <InfoTab opp={opp} />
        </>
      )}
      {tab === "solution" && <SolutionTab opp={opp} />}
      {tab === "subcontractors" && <SubcontractorsTab opp={opp} />}
      {tab === "requirements" && <RequirementsTab opp={opp} />}
      {tab === "scorecard" && <ScorecardTab opp={opp} />}
      {tab === "market" && <MarketTab opp={opp} />}
      {tab === "capability" && <CapabilityTab opp={opp} />}
      {tab === "contacts" && (
        <ContactsTab
          opp={opp}
          outreachBusy={outreachBusy}
          onRunOutreach={onRunOutreach}
          outreachOne={outreachOne}
          onRunOutreachOne={onRunOutreachOne}
          onContactsChange={onContactsChange}
        />
      )}
      {tab === "emails" && <EmailsTab opp={opp} />}
      {tab === "documents" && <DocumentsTab opp={opp} />}
      {tab === "activity" && <ActivityTab opp={opp} tasks={tasks} calls={calls} />}
      {/* What the agents did to this opportunity and WHY. Mounted only when selected, so its
          3s poll never runs behind another section. */}
      {tab === "agent" && <AgentTrail subjectId={opp.id} />}
    </RecordLayout>
  );
}

/**
 * What happened to the bid. Submitted / Won / Lost need the Bid verdict (the server refuses
 * them otherwise, so they're simply not offered); Cancelled can be recorded on anything.
 * A won bid links to its contract.
 */
function OutcomeCard({
  opp,
  onSetOutcome,
}: {
  opp: Opportunity;
  onSetOutcome: (o: Outcome | null) => Promise<string | null>;
}) {
  const [busy, setBusy] = useState(false);
  const setView = useUiStore((s) => s.setView);
  const setSelectedId = useUiStore((s) => s.setSelectedId);
  const setOpenContractId = useUiStore((s) => s.setOpenContractId);
  const current = (OUTCOMES as string[]).includes(opp.stage) ? (opp.stage as Outcome) : null;
  const won = current === "Won";
  const contract = useQuery({ ...contractForOpportunityQuery(opp.id), enabled: won }).data;
  const offered = opp.bid_decision === "Bid" ? OUTCOMES : (["Cancelled"] as Outcome[]);

  const go = async (o: Outcome | null) => {
    if (busy) return;
    setBusy(true);
    try {
      await onSetOutcome(o);
    } finally {
      setBusy(false);
    }
  };

  return (
    <RailCard title="Outcome">
      <div className="rc-actions">
        {offered.map((o) => (
          <button
            key={o}
            className={`dt-btn ${current === o ? `on ${o === "Won" ? "bid" : o === "Lost" ? "nobid" : "watch"}` : ""}`}
            onClick={() => go(current === o ? null : o)}
            disabled={busy}
            aria-pressed={current === o}
            title={current === o ? `Clear "${o}"` : `Mark ${o}`}
          >
            {o}
          </button>
        ))}
      </div>
      {won && contract ? (
        <button
          className="rc-link ct-open"
          onClick={() => {
            setSelectedId(null);
            setOpenContractId(contract.id);
            setView("contracts");
          }}
        >
          Open its contract →
        </button>
      ) : current ? (
        <div className="rc-note">Click {current} again to clear it.</div>
      ) : opp.bid_decision !== "Bid" ? (
        <div className="rc-note">Mark it Bid to record Submitted, Won or Lost.</div>
      ) : (
        <div className="rc-note">Marking it Won creates its contract.</div>
      )}
    </RailCard>
  );
}

// A notice the quick first look set aside: one press sends it to the Analyst for the full read.
function FullAnalysis({ id }: { id: string }) {
  const qc = useQueryClient();
  const [state, setState] = useState<"idle" | "busy" | "sent" | "failed">("idle");
  const run = async () => {
    setState("busy");
    try {
      await analyzeSelected([id]);
      setState("sent");
      // The Analyst takes about a minute; look again then so the new verdict shows by itself.
      window.setTimeout(() => void qc.invalidateQueries(), 60_000);
    } catch {
      setState("failed");
    }
  };
  if (state === "sent") return <p className="rationale">Sent to the Analyst. The full verdict shows here in about a minute.</p>;
  return (
    <p className="rationale">
      <button className="btn" onClick={run} disabled={state === "busy"}>
        {state === "busy" ? "Sending…" : "Run the full analysis"}
      </button>
      {state === "failed" && <span> That did not go through. Try again.</span>}
    </p>
  );
}

function InfoTab({ opp }: { opp: Opportunity }) {
  const rows: [string, string, boolean?][] = [
    ["Agency", opp.agency ?? "—"],
    ["Solicitation #", opp.solicitation_number ?? "—", true],
    // Only shown when set — they come from a hand-entered GSA RFQ, never from SAM.gov.
    ...(opp.contract_vehicle ? ([["Contract vehicle", opp.contract_vehicle]] as [string, string][]) : []),
    ...(opp.sin ? ([["SIN", opp.sin, true]] as [string, string, boolean][]) : []),
    ["NAICS", opp.naics ?? "—", true],
    ["PSC", opp.psc_code ?? "—", true],
    ["Set-aside", opp.set_aside ?? "—"],
    ["Type", opp.opp_type ?? "—"],
    ["Est. value", money(opp.estimated_value)],
    ["Response due", fmtDate(opp.response_deadline)],
    ["Place of performance", opp.place_of_performance ?? "—"],
    ["Posted", fmtDate(opp.posted_date)],
    ["Source", opp.source === "sam.gov" ? "SAM.gov" : opp.source === "manual" ? "Manual" : opp.source ?? "—"],
  ];
  return (
    <>
      {opp.analyst_rationale && (
        <>
          <div className="sec-title first">{opp.analyzed_by === "first_pass" ? "First look" : "Analyst verdict"}</div>
          <p className="rationale">{opp.analyst_rationale}</p>
          {opp.analyzed_by === "first_pass" && <FullAnalysis id={opp.id} />}
        </>
      )}
      {/* The same judgement the rationale explains in prose — as a meter plus each risk
          with its own reasoning, so it can be skimmed and sorted rather than read. */}
      <RiskMeter level={opp.risk_level} factors={opp.risk_factors} />
      <RestrictedDocs opp={opp} />
      <div className="sec-title">Opportunity details</div>
      <div className="kv-grid">
        {rows.map(([k, v, mono]) => (
          <div className="kv" key={k}>
            <div className="k">{k}</div>
            <div className={`v ${mono ? "mono" : ""}`}>{v}</div>
          </div>
        ))}
      </div>
      {opp.link && (
        <a className="sam-link" href={opp.link} target="_blank" rel="noreferrer">
          View on SAM.gov ↗
        </a>
      )}
      {opp.description && (
        <>
          <div className="sec-title">Description</div>
          <p style={{ color: "var(--muted)", lineHeight: 1.6, fontSize: 13.5 }}>
            {opp.description}
          </p>
        </>
      )}
    </>
  );
}

function ContactsTab({
  opp,
  outreachBusy,
  onRunOutreach,
  outreachOne,
  onRunOutreachOne,
  onContactsChange,
}: {
  opp: Opportunity;
  outreachBusy: boolean;
  onRunOutreach: () => void;
  outreachOne: string | null;
  onRunOutreachOne: (email: string) => void;
  onContactsChange: (contacts: RecommendedContact[]) => Promise<void>;
}) {
  const relevant = opp.recommended_contacts ?? [];
  const searched = !!opp.contacts_searched_at;
  const drafts = opp.outreach_drafts ?? [];
  const drafted = !!opp.outreach_drafted_at;
  const emailable = relevant.filter((c) => c.email).length;

  // Manual add/remove. `onContactsChange` persists the whole list; the two helpers just
  // build the next list and hand it over.
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: "", email: "", company: "", title: "" });
  const removeContact = (idx: number) =>
    onContactsChange(relevant.filter((_, i) => i !== idx));
  const submitAdd = () => {
    const name = form.name.trim();
    if (!name) return;
    const added: RecommendedContact = {
      name,
      email: form.email.trim() || null,
      company: form.company.trim() || null,
      title: form.title.trim() || null,
      source: "manual",
    };
    void onContactsChange([...relevant, added]);
    setForm({ name: "", email: "", company: "", title: "" });
    setAdding(false);
  };

  // Collision check: which contacts a teammate is already engaging. Keyed on the
  // actual contact emails (not just opp.id) so it refetches when a background reload
  // repopulates recommended_contacts for the same opportunity (e.g. during capture).
  const [collisions, setCollisions] = useState<Record<string, CollisionItem[]>>({});
  const contactEmailsKey = (opp.recommended_contacts ?? [])
    .map((c) => c.email)
    .filter(Boolean)
    .join(",");
  useEffect(() => {
    const emails = contactEmailsKey ? contactEmailsKey.split(",") : [];
    if (!emails.length) {
      setCollisions({});
      return;
    }
    let alive = true;
    fetchCollisions(emails)
      .then((d) => alive && setCollisions(d))
      .catch(() => alive && setCollisions({}));
    return () => {
      alive = false;
    };
  }, [contactEmailsKey]);
  return (
    <>
      <div className="sec-title first sec-row">
        <span>Relevant contacts · from your network</span>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="mini-btn" onClick={() => setAdding((v) => !v)}>
            {adding ? "Cancel" : "+ Add contact"}
          </button>
          {emailable > 0 && (
            <button className="mini-btn" onClick={onRunOutreach} disabled={outreachBusy}>
              {outreachBusy
                ? "Drafting…"
                : drafted
                  ? "Regenerate emails"
                  : `Draft ${emailable} email${emailable > 1 ? "s" : ""}`}
            </button>
          )}
        </div>
      </div>
      {adding && (
        <div className="rec add-contact">
          <div className="ac-grid">
            <input className="ac-in" placeholder="Name *" value={form.name}
              onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
              onKeyDown={(e) => e.key === "Enter" && submitAdd()} autoFocus />
            <input className="ac-in" placeholder="Email" value={form.email}
              onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))}
              onKeyDown={(e) => e.key === "Enter" && submitAdd()} />
            <input className="ac-in" placeholder="Company" value={form.company}
              onChange={(e) => setForm((f) => ({ ...f, company: e.target.value }))}
              onKeyDown={(e) => e.key === "Enter" && submitAdd()} />
            <input className="ac-in" placeholder="Title" value={form.title}
              onChange={(e) => setForm((f) => ({ ...f, title: e.target.value }))}
              onKeyDown={(e) => e.key === "Enter" && submitAdd()} />
          </div>
          <div style={{ marginTop: 8 }}>
            <button className="mini-btn" onClick={submitAdd} disabled={!form.name.trim()}>
              Add
            </button>
          </div>
        </div>
      )}
      {relevant.length > 0 ? (
        <div className="card-list">
          {relevant.map((c, i) => {
            const draft =
              c.email
                ? drafts.find((d) => (d.to ?? "").toLowerCase() === c.email!.toLowerCase())
                : undefined;
            return (
              <div className="rec" key={i}>
                <div className="rec-top">
                  <div>
                    <div className="rec-name">
                      {c.name}
                      {c.company && (
                        <span style={{ color: "var(--muted)", fontWeight: 400 }}> · {c.company}</span>
                      )}
                      {c.source === "manual" && <span className="rec-manual">added</span>}
                    </div>
                    {c.title && (
                      <div style={{ fontSize: 12, color: "var(--faint)", marginTop: 2 }}>{c.title}</div>
                    )}
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    {c.relevance_score != null && (
                      <span className="pscore">
                        P<b>{c.relevance_score}</b>
                      </span>
                    )}
                    <button
                      className="rec-remove"
                      title="Remove from this opportunity"
                      aria-label={`Remove ${c.name}`}
                      onClick={() => removeContact(i)}
                    >
                      ✕
                    </button>
                  </div>
                </div>
                {/* No enrichment SUGGESTIONS here: on an opportunity a rep wants the finished
                    picture, not "is this right?" prompts. Confirming guesses lives in the
                    Contacts view (Contacts → To review). */}
                {c.email && (collisions[c.email.toLowerCase()]?.length ?? 0) > 0 && (
                  <div className="collision-warn">
                    ⚠{" "}
                    {collisions[c.email.toLowerCase()]
                      .map(
                        (x) =>
                          `${x.employee_email.split("@")[0]} ${x.action} this contact` +
                          (x.opportunity_title ? ` (${x.opportunity_title})` : "") +
                          (x.created_at ? ` on ${fmtDate(x.created_at)}` : ""),
                      )
                      .join("; ")}
                    {" — coordinate before reaching out."}
                  </div>
                )}
                {c.reason && <div className="rec-body">{c.reason}</div>}
                {c.suggested_outreach && (
                  <div className="rec-body" style={{ color: "var(--bid-ink)" }}>
                    ↳ {c.suggested_outreach}
                  </div>
                )}
                {c.email && (
                  <div style={{ marginTop: 8 }}>
                    <a href={`mailto:${c.email}`}>{c.email}</a>
                  </div>
                )}
                {/* the outreach email for THIS contact, inline */}
                {c.email &&
                  (outreachBusy || (outreachOne === c.email && !draft) ? (
                    <div className="mail-drafting">Drafting email…</div>
                  ) : draft ? (
                    <MailArtifact
                      draft={draft}
                      inline
                      regenerating={outreachOne === c.email}
                      onRegenerate={() => onRunOutreachOne(c.email!)}
                    />
                  ) : null)}
              </div>
            );
          })}
        </div>
      ) : searched ? (
        <div className="empty-tab">
          <div className="et-t">No relevant contacts</div>
          The CRM agent searched your network and found no one relevant for this opportunity.
        </div>
      ) : (
        <div className="empty-tab">
          <div className="et-t">Not searched yet</div>
          The CRM agent searches your network for relevant contacts during capture.
        </div>
      )}

      <div className="sec-title">Point of contact</div>
      {opp.poc_name || opp.poc_email ? (
        <div className="rec">
          <div className="rec-top">
            <div className="rec-name">{opp.poc_name ?? "Contracting office"}</div>
            <span className="pill">POC</span>
          </div>
          {opp.poc_email && (
            <div className="rec-body">
              <a href={`mailto:${opp.poc_email}`}>{opp.poc_email}</a>
            </div>
          )}
        </div>
      ) : (
        <div className="empty-tab">
          <div className="et-t">No contact on file</div>
          No POC was provided for this opportunity.
        </div>
      )}

    </>
  );
}

function MailArtifact({
  draft,
  inline = false,
  regenerating = false,
  onRegenerate,
}: {
  draft: OutreachDraft;
  inline?: boolean;
  regenerating?: boolean;
  onRegenerate?: () => void;
}) {
  const [subject, setSubject] = useState(draft.subject);
  const [body, setBody] = useState(draft.body);
  const [status, setStatus] = useState<"idle" | "sending" | "sent" | "error">("idle");
  const [err, setErr] = useState<string | null>(null);
  const [showWhy, setShowWhy] = useState(false);
  const grounded = draft.grounded_on ?? [];

  // When the draft is regenerated (new content arrives), replace the editable fields.
  useEffect(() => {
    setSubject(draft.subject);
    setBody(draft.body);
    setStatus("idle");
    setErr(null);
  }, [draft.subject, draft.body]);

  const onSend = async () => {
    if (!draft.to) {
      setErr("No recipient email on this draft.");
      setStatus("error");
      return;
    }
    setStatus("sending");
    setErr(null);
    try {
      await sendMail({ ...draft, subject, body });
      setStatus("sent");
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Send failed.");
      setStatus("error");
    }
  };

  return (
    <div className={`mail-art ${inline ? "inline" : ""} ${status === "sent" ? "sent" : ""}`}>
      <div className="mail-head">
        <div className="mail-to">
          <span className="mail-label">To</span>
          <span className="mail-rcpt">
            {draft.to_name ? `${draft.to_name} ` : ""}
            <span className="mail-addr">&lt;{draft.to ?? "—"}&gt;</span>
          </span>
        </div>
        <div className="mail-actions">
          {onRegenerate && status !== "sent" && (
            <button
              className="mail-regen"
              onClick={onRegenerate}
              disabled={regenerating || status === "sending"}
              title="Regenerate just this email"
            >
              {regenerating ? "Regenerating…" : "↻ Regenerate"}
            </button>
          )}
          {status === "sent" ? (
            <span className="mail-sent">Sent ✓</span>
          ) : (
            <button
              className="mail-send"
              onClick={onSend}
              disabled={status === "sending" || regenerating}
            >
              {status === "sending" ? "Sending…" : "Send"}
            </button>
          )}
        </div>
      </div>

      <input
        className="mail-subject"
        value={subject}
        onChange={(e) => setSubject(e.target.value)}
        disabled={status === "sent"}
        placeholder="Subject"
      />
      <textarea
        className="mail-body"
        value={body}
        onChange={(e) => setBody(e.target.value)}
        disabled={status === "sent"}
        rows={Math.min(14, Math.max(6, body.split("\n").length + 1))}
      />

      {err && <div className="mail-err">{err}</div>}

      {grounded.length > 0 && (
        <div className="mail-why">
          <button className="mail-why-t" onClick={() => setShowWhy((v) => !v)}>
            {showWhy ? "▾" : "▸"} Grounded on {grounded.length} source
            {grounded.length > 1 ? "s" : ""}
          </button>
          {showWhy && (
            <ul className="mail-why-list">
              {grounded.map((g, i) => (
                <li key={i}>{g}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

// Fixed order for the Bid subfolders when grouping the live SharePoint listing.
const SP_SUBFOLDER_ORDER = ["Solicitation", "Capture Docs", "Resources", "Response"];
const fileSize = (n?: number) =>
  n == null ? "" : n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;

function DocumentsTab({ opp }: { opp: Opportunity }) {
  const docs = opp.documents ?? [];
  // Split user-uploaded source docs (manual ingestion) from agent-generated deliverables.
  const sourceDocs = docs.filter((d) => d.agent_id === "manual_upload");
  const generatedDocs = docs.filter((d) => d.agent_id !== "manual_upload");
  const sp = opp.sharepoint_folder ?? null;
  const [preview, setPreview] = useState<DocItem | null>(null);

  const renderDocList = (list: DocItem[]) => (
    <div className="card-list">
      {list.map((d, i) => (
        <button className="rec rec-doc" key={d.id ?? i} onClick={() => setPreview(d)} title="Preview">
          <div className="rec-top">
            <div>
              <span className="doc-type">{d.type.replace(/_/g, " ")}</span>
              <div className="rec-name" style={{ marginTop: 4 }}>
                {d.title}
              </div>
            </div>
            <div className="doc-actions">
              <span className="doc-preview-link">Preview</span>
              <a
                href="#"
                title={d.sharepoint_url ? `Open in ${storageName(d.sharepoint_url)}` : "Open the file"}
                onClick={async (e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  try {
                    // Prefer the SharePoint copy when the file has been filed there; otherwise
                    // fall back to a freshly-minted iDrive link.
                    if (d.sharepoint_url) {
                      window.open(d.sharepoint_url, "_blank", "noopener");
                      return;
                    }
                    window.open(await getDocUrl(d.id), "_blank", "noopener");
                  } catch {
                    /* ignore — preview still works */
                  }
                }}
              >
                {d.sharepoint_url ? `Open in ${storageName(d.sharepoint_url)} ↗` : "Open ↗"}
              </a>
            </div>
          </div>
        </button>
      ))}
    </div>
  );

  // The read half of two-way sync: pull the Bid folder's LIVE contents so a file a human
  // dropped into SharePoint appears here without any re-upload. Refetched per opportunity.
  const [spResp, setSpResp] = useState<SharePointFilesResponse | null>(null);
  const [spLoading, setSpLoading] = useState(false);
  useEffect(() => {
    if (!sp) {
      setSpResp(null);
      return;
    }
    let alive = true;
    setSpResp(null); // clear the previous bid's files immediately so they don't bleed across a switch
    setSpLoading(true);
    fetchOpportunitySharePointFiles(opp.id)
      .then((r) => alive && setSpResp(r))
      .catch(
        () =>
          alive &&
          setSpResp({ connected: true, files: [], error: "Couldn't read this folder just now." }),
      )
      .finally(() => alive && setSpLoading(false));
    return () => {
      alive = false;
    };
    // Keyed on the folder id (a primitive) — `sp` is a fresh object on every poll-driven
    // reload, so depending on it would refetch needlessly.
  }, [opp.id, sp?.folder_id]);
  const spFiles = spResp?.files ?? null;
  const spError = spResp?.error ?? null;

  // Group the live files by subfolder, in the canonical order.
  const grouped = (() => {
    const by: Record<string, SharePointFile[]> = {};
    for (const f of spFiles ?? []) (by[f.subfolder] ??= []).push(f);
    const names = [
      ...SP_SUBFOLDER_ORDER.filter((n) => by[n]),
      ...Object.keys(by).filter((n) => !SP_SUBFOLDER_ORDER.includes(n)),
    ];
    return names.map((n) => ({ name: n, files: by[n] }));
  })();

  const spCard = sp?.web_url ? (
    <>
      <div className="sec-title first">Bid workspace · {storageName(sp.web_url)}</div>
      <div className="sp-folder">
        <div className="sp-folder-top">
          <div className="sp-folder-name">📁 {sp.name}</div>
          <a className="sp-open" href={sp.web_url} target="_blank" rel="noreferrer">
            Open in {storageName(sp.web_url)} ↗
          </a>
        </div>
        {/* Live folder contents, grouped by subfolder. Includes agent-written deliverables
            AND anything a person dropped straight into SharePoint. */}
        {spLoading && spResp === null ? (
          <div className="sp-files-empty">Reading the folder…</div>
        ) : spError ? (
          <div className="sp-files-empty sp-files-error">{spError}</div>
        ) : grouped.length === 0 ? (
          <div className="sp-files-empty">
            Folder is empty. Files added here — by the capture agents or by anyone in {storageName(sp.web_url)} —
            show up automatically.
          </div>
        ) : (
          <div className="sp-groups">
            {grouped.map((g) => (
              <div className="sp-group" key={g.name}>
                <div className="sp-group-head">
                  <span className="sp-sub">{g.name}</span>
                  <span className="sp-group-ct">{g.files.length}</span>
                </div>
                <div className="sp-file-list">
                  {g.files.map((f) => (
                    <a
                      key={f.id ?? f.name}
                      className="sp-file"
                      // Files → open in Office-for-the-web edit mode (autosaves back to
                      // SharePoint); folders → just open in SharePoint.
                      href={
                        (f.is_folder ? f.web_url : f.edit_url ?? f.web_url) ?? sp.web_url ?? "#"
                      }
                      target="_blank"
                      rel="noreferrer"
                    >
                      <span className="sp-file-ico">{f.is_folder ? "📁" : "📄"}</span>
                      <span className="sp-file-name">{f.name}</span>
                      {!f.is_folder && f.size != null && (
                        <span className="sp-file-size">{fileSize(f.size)}</span>
                      )}
                      <span className="sp-file-open">{f.is_folder ? "Open ↗" : "Edit ↗"}</span>
                    </a>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  ) : null;

  return (
    <>
      {spCard}
      {docs.length === 0 ? (
        // With a SharePoint card already showing the live folder, skip the big empty block.
        spCard ? null : (
          <div className="empty-tab">
            <div className="et-t">No documents yet</div>
            Approve this opportunity for capture to generate the capture plan and customer
            deliverables.
          </div>
        )
      ) : (
        <>
          {/* Documents the user uploaded (manual ingestion) are SOURCE material, not agent
              output — keep them in their own section so they aren't mislabeled "Generated". */}
          {sourceDocs.length > 0 && (
            <>
              <div className={`sec-title ${spCard ? "" : "first"}`}>Uploaded documents · preview</div>
              {renderDocList(sourceDocs)}
            </>
          )}
          {generatedDocs.length > 0 && (
            <>
              <div className={`sec-title ${spCard || sourceDocs.length > 0 ? "" : "first"}`}>
                Generated documents · preview
              </div>
              {renderDocList(generatedDocs)}
            </>
          )}
        </>
      )}
      {preview && (
        <FilePreview
          documentId={preview.id}
          title={preview.title}
          onClose={() => setPreview(null)}
        />
      )}
    </>
  );
}

function ActivityTab({
  opp,
  tasks,
  calls,
}: {
  opp: Opportunity;
  tasks: NonNullable<Opportunity["tasks"]>;
  calls: NonNullable<Opportunity["calls"]>;
}) {
  // Build a simple event timeline from real timestamps.
  type Ev = { t: string; date?: string; s?: string };
  const events: Ev[] = [];
  if (opp.posted_date) events.push({ t: "Opportunity posted", date: opp.posted_date });
  if (opp.analyzed_at)
    events.push({
      t: `Analyst verdict: ${opp.bid_decision ?? "—"} (${priorityName(opp.priority_score) ? `${priorityName(opp.priority_score)} priority` : "no priority yet"})`,
      date: opp.analyzed_at,
      s: opp.analyst_rationale,
    });
  for (const c of calls)
    events.push({ t: c.name, date: c.created_at, s: c.talking_point });
  for (const tk of tasks)
    events.push({ t: tk.name, date: tk.created_at, s: tk.description });
  for (const d of opp.documents ?? [])
    events.push({ t: `Document: ${d.title}`, date: d.created_at, s: d.type.replace(/_/g, " ") });
  if (opp.captured_at) events.push({ t: "Capture complete", date: opp.captured_at });

  events.sort((a, b) => (a.date ?? "").localeCompare(b.date ?? ""));

  if (events.length === 0) {
    return (
      <div className="empty-tab">
        <div className="et-t">No activity yet</div>
        Activity appears as the analyst and capture agents work this opportunity.
      </div>
    );
  }

  return (
    <>
      {tasks.length > 0 && (
        <>
          <div className="sec-title first">Follow-up tasks</div>
          <div className="card-list" style={{ marginBottom: 8 }}>
            {tasks.map((tk, i) => (
              <div className="rec" key={i}>
                <div className="rec-top">
                  <div className="rec-name">{tk.name}</div>
                  <span className="pill">{tk.status ?? "Open"}</span>
                </div>
                {tk.description && <div className="rec-body">{tk.description}</div>}
              </div>
            ))}
          </div>
        </>
      )}
      <div className="sec-title first">Timeline</div>
      <div className="timeline">
        {events.map((e, i) => (
          <div className="tl" key={i}>
            <div className="tl-t">{e.t}</div>
            <div className="tl-d">{fmtDate(e.date)}</div>
            {e.s && <div className="tl-s">{e.s}</div>}
          </div>
        ))}
      </div>
    </>
  );
}

// ---------------- Organisation panel (admin only): org settings + UEI + team ----------------
const orgLabel: React.CSSProperties = {
  fontSize: 11,
  letterSpacing: "0.07em",
  textTransform: "uppercase",
  color: "var(--faint)",
};

function OrgPanel({ meEmail, isAdmin }: { meEmail: string; isAdmin: boolean }) {
  const qc = useQueryClient();
  const [orgName, setOrgName] = useState("");
  const [uei, setUei] = useState("");
  // Held as the raw comma-separated string the admin types; split server-side on save.
  const [keywords, setKeywords] = useState("");
  const [description, setDescription] = useState("");
  const [savingOrg, setSavingOrg] = useState(false);
  // Its own flag, not savingOrg: the SAM.gov re-pull is the slow path (live fetch + site
  // scrape + the research agent) and should say so rather than hide behind "Saving…".
  const [refreshingSam, setRefreshingSam] = useState(false);
  const [orgMsg, setOrgMsg] = useState<string | null>(null);
  const [subTab, setSubTab] = useState<"settings" | "team">("settings");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"user" | "admin">("user");
  const [inviting, setInviting] = useState(false);
  const [inviteMsg, setInviteMsg] = useState<string | null>(null);

  // Cached: the panel's three reads (org + members + pending invites) as one query, so
  // re-opening Organisation is instant instead of re-fetching all three every time.
  const orgQ = useQuery(organizationQuery());
  const org = orgQ.data?.org ?? null;
  const pricingAllowed: string[] = org?.workflow?.pricing_allowed ?? [];
  const members = orgQ.data?.members ?? [];
  const invites = orgQ.data?.invites ?? [];
  const loading = orgQ.isPending;

  // Mutations still say `load()`; it now invalidates the cache and lets the query refetch.
  const load = useCallback(
    () => qc.invalidateQueries({ queryKey: queryKeys.organization }),
    [qc],
  );

  // Seed the editable fields from the org — keyed on its id so a background refetch can
  // never overwrite what the user is currently typing.
  useEffect(() => {
    if (!org) return;
    setOrgName(org.name ?? "");
    setUei(org.uei ?? "");
    setKeywords((org.keywords ?? []).join(", "));
    setDescription(org.company_profile?.description ?? "");
  }, [org?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Single action: save the name, UEI and keywords — and re-pull the SAM.gov profile ONLY
  // when the UEI itself changed.
  //
  // This used to run the lookup on every save where a UEI was merely present, which made
  // editing the keywords one of the slowest actions in the product: /me/uei-lookup busts
  // the Redis profile cache, re-fetches SAM.gov live, scrapes the company's website and
  // runs the company-research LLM agent. None of that can be affected by a keyword edit —
  // keywords are a ranking signal the agents read straight off the org document.
  const saveOrg = async () => {
    setSavingOrg(true);
    setErr(null);
    setOrgMsg(null);
    try {
      const updated = await organizationsApi.updateOrganization({
        name: orgName.trim(),
        uei: uei.trim(),
        keywords: keywords, // raw comma-separated; the server splits + de-dupes
        description: description,
      });
      let merged = updated;
      const nextUei = uei.trim().toUpperCase();
      const prevUei = (org?.uei ?? "").trim().toUpperCase();
      if (nextUei && nextUei !== prevUei) {
        try {
          await organizationsApi.lookupUei();
          // The lookup also writes the description from the company's website (unless an
          // admin wrote their own), so read the organisation back and show it.
          merged = await organizationsApi.getMyOrganization();
          setDescription(merged.company_profile?.description ?? "");
          setOrgMsg("Saved — company details pulled from SAM.gov.");
        } catch (e) {
          setOrgMsg("Saved. SAM.gov lookup failed: " + errText(e, "try again."));
        }
      } else {
        setOrgMsg("Saved.");
      }
      // Write the saved org straight into the cache — no refetch needed, and members/invites
      // are untouched by this mutation.
      qc.setQueryData(queryKeys.organization, (prev: OrgBundle | undefined) =>
        prev ? { ...prev, org: merged } : prev,
      );
    } catch (e) {
      setErr(errText(e, "Couldn't save the organisation."));
    } finally {
      setSavingOrg(false);
    }
  };

  /** The SAM.gov re-pull, on purpose rather than as a side effect of every save. */
  const refreshSamProfile = async () => {
    setRefreshingSam(true);
    setErr(null);
    setOrgMsg(null);
    try {
      const details = await organizationsApi.lookupUei();
      // The lookup may also have written the description from the company's website.
      const fresh = await organizationsApi.getMyOrganization().catch(() => null);
      if (fresh) setDescription(fresh.company_profile?.description ?? "");
      qc.setQueryData(queryKeys.organization, (prev: OrgBundle | undefined) =>
        prev ? { ...prev, org: { ...(fresh ?? prev.org), company_details: details } } : prev,
      );
      setOrgMsg("Company details re-pulled from SAM.gov.");
    } catch (e) {
      setErr(errText(e, "Couldn't reach SAM.gov."));
    } finally {
      setRefreshingSam(false);
    }
  };

  const onInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    const email = inviteEmail.trim();
    if (!email) return;
    setInviting(true);
    setErr(null);
    setInviteMsg(null);
    try {
      await invitationsApi.sendInvitation({ email, role: inviteRole });
      setInviteMsg(`Invitation sent to ${email}.`);
      setInviteEmail("");
      await load();
    } catch (e) {
      setErr(errText(e, "Couldn't send the invitation."));
    } finally {
      setInviting(false);
    }
  };

  const act = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key);
    setErr(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setErr(errText(e, "Action failed."));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div style={{ maxWidth: 820, margin: "0 auto", padding: "28px 24px", width: "100%", overflowY: "auto" }}>
      <h1 style={{ fontFamily: "var(--font-display)", fontSize: 24, fontWeight: 500, letterSpacing: "-0.015em", color: "var(--ink)" }}>
        Settings
      </h1>
      <div style={{ fontSize: 13, color: "var(--muted)", marginTop: 4 }}>
        Your company profile, your team, and what Collecct is connected to.
      </div>

      <div className="tabs" style={{ marginTop: 18 }}>
        <button className={`tab ${subTab === "settings" ? "on" : ""}`} onClick={() => setSubTab("settings")}>
          Settings
        </button>
        <button className={`tab ${subTab === "team" ? "on" : ""}`} onClick={() => setSubTab("team")}>
          Team{members.length ? <span className="tct">{members.length}</span> : null}
        </button>
      </div>

      {err && <div className="mail-err" style={{ marginTop: 12 }}>{err}</div>}

      <div className="tab-body" key={subTab}>
        {subTab === "settings" ? (
          <>
            <div className="sec-title first">Company information</div>
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <label style={orgLabel}>Company name</label>
                <input
                  className="search"
                  value={orgName}
                  onChange={(e) => setOrgName(e.target.value)}
                  placeholder="Your company name"
                />
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <label style={orgLabel}>UEI · SAM.gov Unique Entity ID</label>
                <input
                  className="search"
                  value={uei}
                  onChange={(e) => setUei(e.target.value.toUpperCase())}
                  placeholder="e.g. UFZCFEVTJG77"
                  style={{ fontFamily: "var(--font-mono)" }}
                />
                <div style={{ fontSize: 11.5, color: "var(--faint)" }}>
                  Change it and we pull your registration (legal name, CAGE, NAICS, status) from
                  SAM.gov on save. Already correct? Use Refresh to re-pull it.
                </div>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <label style={orgLabel}>Focus areas · what you&apos;re actively pursuing</label>
                <input
                  className="search"
                  value={keywords}
                  onChange={(e) => setKeywords(e.target.value)}
                  placeholder="DevSecOps, AI engineering, zero trust, cloud migration"
                />
                <div style={{ fontSize: 11.5, color: "var(--faint)" }}>
                  Comma-separated. Your SAM.gov registration says what you&apos;re <i>eligible</i> for;
                  this says what you&apos;re <i>good at</i>. The agents rank matching opportunities
                  higher — nothing is ever filtered out for not matching, and they match on meaning
                  (&ldquo;secure software factory&rdquo; counts as DevSecOps).
                </div>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <label style={orgLabel}>Description · what the company actually does</label>
                <textarea
                  className="search"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  maxLength={2000}
                  rows={4}
                  placeholder="e.g. Systems engineering and IT services for defense agencies: networks, cybersecurity, cloud and software. We do not make or resell parts."
                  style={{ height: "auto", padding: "8px 12px", lineHeight: 1.5, resize: "vertical" }}
                />
                <div style={{ fontSize: 11.5, color: "var(--faint)" }}>
                  {description.trim()
                    ? "Every agent judges fit against this, so keep it true. It was first written from your website when the UEI was saved; your edits are kept."
                    : "Empty. Without it the agents judge fit from your NAICS codes alone and will recommend work you do not do. Write a few sentences, or use Refresh to write it from your website."}
                </div>
              </div>
              <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                <button className="btn primary" onClick={saveOrg} disabled={savingOrg}>
                  {savingOrg ? (
                    <>
                      <span className="spin" /> Saving…
                    </>
                  ) : (
                    "Save"
                  )}
                </button>
                <button
                  className="btn ghost"
                  onClick={refreshSamProfile}
                  disabled={savingOrg || refreshingSam || !uei.trim()}
                  title="Re-pull this company's SAM.gov registration and regenerate its profile"
                >
                  {refreshingSam ? (
                    <>
                      <span className="spin" /> Refreshing…
                    </>
                  ) : (
                    "Refresh from SAM.gov"
                  )}
                </button>
                {orgMsg && <span style={{ color: "var(--bid-ink)", fontSize: 13 }}>{orgMsg}</span>}
              </div>
            </div>

            <VoiceSettings isAdmin={isAdmin} />

            <PriceIQSettings isAdmin={isAdmin} />

            {org?.workflow && (
              <WorkflowSettings
                key={org.id ?? org._id}
                workflow={org.workflow}
                isAdmin={isAdmin}
                onSaved={(updated) =>
                  qc.setQueryData(queryKeys.organization, (prev: OrgBundle | undefined) =>
                    prev ? { ...prev, org: { ...prev.org, ...updated } } : prev,
                  )
                }
              />
            )}

            {org?.company_details && (
              <>
                <div className="sec-title">Company details · SAM.gov</div>
                <div className="kv-grid">
                  {([
                    ["Legal name", org.company_details.legal_business_name],
                    ["CAGE", org.company_details.cage_code],
                    ["Registration", org.company_details.registration_status],
                    ["Expires", org.company_details.registration_expiration],
                    ["Set-asides", (org.company_details.business_types ?? []).join(", ")],
                    [
                      "Location",
                      [
                        org.company_details.physical_address?.city,
                        org.company_details.physical_address?.state,
                        org.company_details.physical_address?.zip,
                      ]
                        .filter(Boolean)
                        .join(", "),
                    ],
                    ["NAICS", (org.company_details.naics ?? []).join(", ")],
                  ] as [string, string | null | undefined][])
                    .filter(([, v]) => v)
                    .map(([k, v]) => (
                      <div className="kv" key={k}>
                        <div className="k">{k}</div>
                        <div className="v">{v}</div>
                      </div>
                    ))}
                </div>
              </>
            )}
          </>
        ) : (
          <>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 12, marginTop: 4 }}>
              {([
                ["Members + invitations", members.length + invites.length],
                ["Active members", members.length],
                ["Pending", invites.length],
              ] as [string, number][]).map(([label, value]) => (
                <div
                  key={label}
                  style={{ background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 12, padding: "16px 18px" }}
                >
                  <div style={{ fontFamily: "var(--font-display)", fontSize: 26, fontWeight: 500, color: "var(--ink)" }}>
                    {value}
                  </div>
                  <div style={{ fontSize: 11.5, color: "var(--muted)", marginTop: 2 }}>{label}</div>
                </div>
              ))}
            </div>

            <div className="sec-title">Invite a teammate</div>
            <form onSubmit={onInvite} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <input
                className="search"
                type="email"
                placeholder="name@company.com"
                value={inviteEmail}
                onChange={(e) => setInviteEmail(e.target.value)}
                required
                style={{ flex: 1, minWidth: 220 }}
              />
              <select
                value={inviteRole}
                onChange={(e) => setInviteRole(e.target.value as "user" | "admin")}
                className="search"
                style={{ width: 130 }}
              >
                <option value="user">Member</option>
                <option value="admin">Admin</option>
              </select>
              <button className="btn primary" type="submit" disabled={inviting}>
                {inviting ? "Sending…" : "Send invite"}
              </button>
            </form>
            {inviteMsg && <div style={{ color: "var(--bid-ink)", fontSize: 13, marginTop: 8 }}>{inviteMsg}</div>}

            <div className="sec-title">Members{members.length ? ` · ${members.length}` : ""}</div>
            {loading ? (
              <div style={{ color: "var(--faint)", fontSize: 13 }}>Loading…</div>
            ) : (
              <div className="card-list">
                {members.map((m) => {
                  const isSelf = (m.email || "").toLowerCase() === meEmail.toLowerCase();
                  return (
                    <div className="rec" key={m.id}>
                      <div className="rec-top">
                        <div>
                          <div className="rec-name">
                            {m.firstName} {m.lastName}
                            {isSelf && <span style={{ color: "var(--faint)", fontWeight: 400 }}> · you</span>}
                          </div>
                          <div style={{ fontSize: 12, color: "var(--faint)", marginTop: 2 }}>{m.email}</div>
                        </div>
                        <span className="pill">{m.role === "admin" ? "Admin" : "Member"}</span>
                      </div>
                      {m.role === "admin" ? (
                        <div style={{ fontSize: 12, color: "var(--faint)", marginTop: 8 }}>Sees pricing (every admin does)</div>
                      ) : (
                        <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, marginTop: 8, cursor: "pointer" }}>
                          <input
                            type="checkbox"
                            checked={pricingAllowed.some((e) => e.toLowerCase() === (m.email || "").toLowerCase())}
                            disabled={busy === `price-${m.id}`}
                            onChange={(e) => {
                              const mail = (m.email || "").toLowerCase();
                              const next = e.target.checked
                                ? [...pricingAllowed.filter((x) => x.toLowerCase() !== mail), mail]
                                : pricingAllowed.filter((x) => x.toLowerCase() !== mail);
                              act(`price-${m.id}`, () => organizationsApi.updateOrganization({ pricing_allowed: next }));
                            }}
                          />
                          Can see pricing
                          <span style={{ color: "var(--faint)", fontSize: 12 }}>
                            (off: only the total price, no breakdown or price files)
                          </span>
                        </label>
                      )}
                      {!isSelf && (
                        <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
                          {m.role === "admin" ? (
                            <button
                              className="mini-btn"
                              disabled={busy === m.id}
                              onClick={() => act(m.id, () => organizationsApi.demoteMember(m.id))}
                            >
                              {busy === m.id ? "…" : "Demote to member"}
                            </button>
                          ) : (
                            <button
                              className="mini-btn"
                              disabled={busy === m.id}
                              onClick={() => act(m.id, () => organizationsApi.promoteMember(m.id))}
                            >
                              {busy === m.id ? "…" : "Make admin"}
                            </button>
                          )}
                          <button
                            className="mini-btn"
                            disabled={busy === m.id}
                            onClick={() => act(m.id, () => organizationsApi.removeMember(m.id))}
                            style={{ color: "var(--nobid)" }}
                          >
                            Remove
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {invites.length > 0 && (
              <>
                <div className="sec-title">Pending invitations · {invites.length}</div>
                <div className="card-list">
                  {invites.map((inv) => {
                    const id = (inv.id ?? inv._id) as string;
                    return (
                      <div className="rec" key={id}>
                        <div className="rec-top">
                          <div>
                            <div className="rec-name">{inv.email}</div>
                            <div style={{ fontSize: 12, color: "var(--faint)", marginTop: 2 }}>
                              Invited as {inv.role === "admin" ? "Admin" : "Member"}
                            </div>
                          </div>
                          <div style={{ display: "flex", gap: 8 }}>
                            <button
                              className="mini-btn"
                              disabled={busy === id}
                              onClick={() => act(id, () => invitationsApi.resendInvitation(id))}
                            >
                              {busy === id ? "…" : "Resend"}
                            </button>
                            <button
                              className="mini-btn"
                              disabled={busy === id}
                              onClick={() => act(id, () => invitationsApi.revokeInvitation(id))}
                              style={{ color: "var(--nobid)" }}
                            >
                              {busy === id ? "…" : "Revoke"}
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}

// Pull a human message out of an axios error (or anything else).
function errText(e: unknown, fallback: string): string {
  const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
  return detail || (e instanceof Error ? e.message : fallback) || fallback;
}
