import { create } from "zustand";

/**
 * App-shell UI state — the "what am I looking at" that used to live as a dozen useState
 * hooks inside the 3000-line Console component and get prop-drilled down.
 *
 * SCOPE: purely client-side view state. Server data stays in TanStack Query; URL-synced
 * filters/search stay in nuqs (lib/pipeline-params). Only put something here when more than
 * one component needs it, or it's a genuine app-wide mode — otherwise keep it local.
 *
 * This is the canonical home for ViewKey/TabKey so the store never has to import from a
 * component (which would risk an import cycle once those components read the store).
 */
export type ViewKey =
  | "today"
  | "dashboard"
  | "pipeline"
  | "upcoming"
  | "callplan"
  | "contracts"
  | "contacts"
  | "documents"
  | "org";
export type TabKey = "info" | "market" | "solution" | "subcontractors" | "requirements" | "scorecard" | "capability" | "contacts" | "emails" | "documents" | "activity" | "agent";

interface UiStore {
  // Which top-bar section is showing. The animated swap (switchView) is still the caller's
  // job — this just holds the destination.
  view: ViewKey;
  setView: (v: ViewKey) => void;

  // The opportunity detail slide-over.
  selectedId: string | null; // the opp whose detail sheet is open; null = closed
  tab: TabKey; // active tab inside the sheet
  // Sheet width: null = the CSS default. The expand button sets a wide preset; dragging the
  // sheet's left edge sets a custom px width. Both write here so there's one source of truth.
  detailWidth: number | null;
  setSelectedId: (id: string | null) => void;
  setTab: (t: TabKey) => void;
  setDetailWidth: (w: number | null) => void;

  // A pursuit whose call-brief dialog should open on arrival in the Call Plan. Today's
  // "Prep the call" sets it and navigates; the Call Plan consumes it and clears it. It lives
  // here because the dialog belongs to the Call Plan view, and the button that opens it is in
  // a different view entirely.
  prepCallFor: string | null;
  setPrepCallFor: (id: string | null) => void;

  // A bid whose whole-package build should start as soon as its Requirements tab can start it.
  // The sheet's footer button sets it and opens that tab; the tab's build bar consumes it.
  buildPackageFor: string | null;
  setBuildPackageFor: (id: string | null) => void;
  /** "Are you teaming with anyone?" is being asked for this bid; `then` runs once it is answered no. */
  teamAsk: { oppId: string; then: () => void } | null;
  setTeamAsk: (ask: { oppId: string; then: () => void } | null) => void;
  /** Answers given in this visit, by bid: the bid page holds its record in state, so a saved
      answer would not show until the bid was opened again. */
  teamSolo: Record<string, boolean>;
  setTeamSolo: (oppId: string, solo: boolean) => void;

  // The contract open in the Contracts view (null = the list). Here, not local state, so a
  // won bid's page can send you straight to its contract.
  openContractId: string | null;
  // The pursuit (a contract being chased before its RFP) open in Upcoming; null = the lists.
  openPursuitKey: string | null;
  setOpenContractId: (id: string | null) => void;
  setOpenPursuitKey: (key: string | null) => void;

  // One-off modals mounted at the shell level.
  spPickerOpen: boolean; // SharePoint folder picker
  addOppOpen: boolean; // add-opportunity modal
  reviewOpen: boolean; // Outlook contact-review dialog
  setSpPickerOpen: (o: boolean) => void;
  setAddOppOpen: (o: boolean) => void;
  setReviewOpen: (o: boolean) => void;

  // Fire-and-forget "go refetch" signals to the graph views, which live far from the actions
  // that invalidate them (a sync finishing, or a disconnect that purges the graph
  // server-side). A caller bumps the counter; the graph's effect depends on it and refetches.
  // A monotonic counter (not a boolean) so back-to-back bumps each register as a change.
  contactsRefresh: number;
  sharePointRefresh: number;
  bumpContactsRefresh: () => void;
  bumpSharePointRefresh: () => void;

  // Back to a clean slate. Called on logout so one user's open view / selected opportunity
  // never carries into the next session on the same browser (mirrors connectionStore.reset).
  reset: () => void;
}

const INITIAL = {
  // Today, not Dashboard. The point of the landing view is to say "here is what you do",
  // and a dashboard — however good — lands you back in the data it exists to summarise.
  view: "today" as ViewKey,
  selectedId: null,
  tab: "info" as TabKey,
  detailWidth: null,
  prepCallFor: null,
  buildPackageFor: null,
  teamAsk: null,
  teamSolo: {},
  openContractId: null,
  openPursuitKey: null,
  spPickerOpen: false,
  addOppOpen: false,
  reviewOpen: false,
  contactsRefresh: 0,
  sharePointRefresh: 0,
};

export const useUiStore = create<UiStore>((set) => ({
  ...INITIAL,
  setView: (view) => set({ view }),

  setSelectedId: (selectedId) => set({ selectedId }),
  setTab: (tab) => set({ tab }),
  setDetailWidth: (detailWidth) => set({ detailWidth }),

  setPrepCallFor: (prepCallFor) => set({ prepCallFor }),
  setBuildPackageFor: (buildPackageFor) => set({ buildPackageFor }),
  setTeamAsk: (teamAsk) => set({ teamAsk }),
  setTeamSolo: (oppId, solo) => set((s) => ({ teamSolo: { ...s.teamSolo, [oppId]: solo } })),
  setOpenContractId: (openContractId) => set({ openContractId }),
  setOpenPursuitKey: (openPursuitKey) => set({ openPursuitKey }),

  setSpPickerOpen: (spPickerOpen) => set({ spPickerOpen }),
  setAddOppOpen: (addOppOpen) => set({ addOppOpen }),
  setReviewOpen: (reviewOpen) => set({ reviewOpen }),

  bumpContactsRefresh: () => set((s) => ({ contactsRefresh: s.contactsRefresh + 1 })),
  bumpSharePointRefresh: () => set((s) => ({ sharePointRefresh: s.sharePointRefresh + 1 })),

  reset: () => set({ ...INITIAL }),
}));
