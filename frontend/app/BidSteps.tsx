"use client";

import { useTeam } from "./TeamQuestion";
import { useQuery } from "@tanstack/react-query";
import type { BidPackage, Opportunity, RequirementItem } from "@/lib/data";
import { bidPackageQuery, requirementsQuery } from "@/lib/queries";
import type { TabKey } from "@/lib/stores/uiStore";

/**
 * Where a bid is, as one line. A bid is a sequence (decide, read, write, review, price, send)
 * but its screens are organised by kind of thing, so "where am I" used to be told in six
 * places that could disagree. Everything that states progress reads it from here.
 */
export type StepKey = "decide" | "read" | "team" | "write" | "review" | "price" | "send";
export type StepState = "done" | "now" | "busy" | "todo";

export type BidStep = {
  key: StepKey;
  label: string;
  state: StepState;
  /** One short phrase under the label: the fact that makes this step done or not. */
  note: string;
  /** The tab that holds this step's work. */
  tab: TabKey;
};

export type BidProgress = {
  steps: BidStep[];
  current: BidStep;
  /** Documents Collecct writes, and how many are written. */
  written: number;
  toWrite: number;
  /** Things that could get the offer rejected, from the review. */
  toFix: number;
  notWritten: string[];
  /** Lines due now with no file and no tick: the offer is not complete without them. */
  missing: string[];
  priced: boolean;
  priceLine: boolean;
  sent: boolean;
  /** The one thing to say above everything else, or null. */
  blocker: { tone: "danger" | "warn"; text: string } | null;
};

const SENT = ["Submitted", "Won", "Lost"];

const day = (iso?: string | null) => {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
};

/** Whether the package was built. A bid that asks only for forms and a price is built with nothing
 *  to grade, so the grades alone would leave it looking unwritten for ever. */
export const wasBuilt = (p?: BidPackage | null): boolean => (p?.grades ?? []).length > 0 || !!p?.built_at;

/** What goes to the government now and has neither a file nor a person's tick. */
export const linesWithoutFile = (items: RequirementItem[]): string[] =>
  items
    .filter((i) => !i.replaced_by_package && i.due_now !== false && i.output !== "email" && !i.pricing_hidden && !i.done && !i.files.length)
    .map((i) => i.title);

export function useBidProgress(opp: Opportunity, ownBid: boolean): BidProgress {
  const items = (useQuery(requirementsQuery(opp.id)).data?.items ?? []).filter((i) => !i.replaced_by_package);
  const pkg = useQuery(bidPackageQuery(opp.id)).data;
  const team = useTeam(opp);

  const writes = items.filter(
    (i) => (i.production ?? "write") === "write" || (i.production === "sign" && !!i.gen_status),
  );
  const written = writes.filter((i) => i.gen_status === "written").length;
  const priceLines = items.filter((i) => i.production === "price");
  const priced = priceLines.some((i) => i.pricing?.status === "priced");
  const pricing = priceLines.some((i) => i.pricing?.status === "queued" || i.pricing?.status === "pricing");
  const built = wasBuilt(pkg);
  const building = pkg?.status === "building";
  const toFix = (pkg?.grades ?? []).reduce((n, g) => n + (g.summary?.could_disqualify ?? 0), 0);
  const notWritten = pkg?.not_written ?? [];
  const missing = linesWithoutFile(items);
  const sent = SENT.includes(opp.stage);
  const decided = ownBid || opp.bid_decision === "Bid" || !!opp.captured_at;
  const read = items.length > 0;
  const reviewed = built && toFix === 0 && notWritten.length === 0;

  const raw: Omit<BidStep, "state">[] = [
    {
      key: "decide",
      label: "Decide",
      tab: "info",
      // A bid a person added is going ahead whatever the Analyst called it, so don't say "Bidding"
      // beside a Watch or No-Bid verdict.
      note: !decided
        ? opp.bid_decision ? `Marked ${opp.bid_decision}` : "Not analysed yet"
        : opp.bid_decision === "Bid" || !opp.bid_decision ? "Bidding" : "Going ahead",
    },
    {
      key: "read",
      label: "Read",
      tab: "requirements",
      note: read ? `${items.length} requirements` : "Solicitation not read",
    },
    {
      // Who does the work is settled before anything is written, because every document says it.
      key: "team",
      label: "Team",
      tab: "subcontractors",
      note: team.count
        ? `${team.count} subcontractor${team.count === 1 ? "" : "s"}`
        : team.solo ? "Just us" : "Any subcontractors?",
    },
    {
      key: "write",
      label: "Write",
      tab: "requirements",
      note: building
        ? "Writing now"
        : writes.length
          ? `${written} of ${writes.length} written`
          : "Nothing written",
    },
    {
      key: "review",
      label: "Review",
      tab: "scorecard",
      note: !built
        ? "After writing"
        : toFix
          ? `${toFix} to fix`
          : notWritten.length
            ? `${notWritten.length} missing`
            : "Nothing blocking",
    },
    {
      key: "price",
      label: "Price",
      tab: "requirements",
      note: priced ? "Priced" : pricing ? "Pricing now" : priceLines.length ? "Not priced" : "No price asked for",
    },
    { key: "send", label: "Send", tab: "requirements", note: sent ? opp.stage : "Not sent" },
  ];

  const done: Record<StepKey, boolean> = {
    decide: decided,
    read,
    // Documents already written are from before this was asked: don't send that bid backwards.
    team: team.answered || built,
    write: built && !building,
    review: reviewed,
    // A solicitation that asks for no price has nothing to do here.
    price: priced || (built && priceLines.length === 0),
    send: sent,
  };
  const busy: Partial<Record<StepKey, boolean>> = { write: building, price: pricing };

  // Once it is sent, every step before it is behind you, whatever was left undone.
  const firstOpen = sent ? -1 : raw.findIndex((s) => !done[s.key]);
  const steps: BidStep[] = raw.map((s, n) => ({
    ...s,
    state: sent || done[s.key] ? "done" : busy[s.key] ? "busy" : n === firstOpen ? "now" : "todo",
  }));
  const current = steps.find((s) => s.state === "now" || s.state === "busy") ?? steps[steps.length - 1];

  const due = day(opp.response_deadline);
  const daysLeft = due ? Math.ceil((due.getTime() - Date.now()) / 86_400_000) : null;
  let blocker: BidProgress["blocker"] = null;
  if (!sent && daysLeft !== null && daysLeft < 0) {
    blocker = {
      tone: "danger",
      text: `The response was due ${due!.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}. Check for an extension before spending more time on this bid.`,
    };
  } else if (!sent && toFix > 0) {
    blocker = {
      tone: "danger",
      text: `${toFix} ${toFix === 1 ? "thing" : "things"} in the drafts could get this offer rejected. Fix ${toFix === 1 ? "it" : "them"} before sending.`,
    };
  } else if (!sent && built && notWritten.length > 0) {
    blocker = {
      tone: "warn",
      text: `${notWritten.length} ${notWritten.length === 1 ? "document was" : "documents were"} not written: ${notWritten.join(", ")}.`,
    };
  } else if (!sent && daysLeft !== null && daysLeft <= 3 && !reviewed) {
    blocker = {
      tone: "warn",
      text: daysLeft === 0 ? "The response is due today." : `The response is due in ${daysLeft} ${daysLeft === 1 ? "day" : "days"}.`,
    };
  }

  return {
    steps,
    current,
    written,
    toWrite: writes.length,
    toFix,
    notWritten,
    missing,
    priced,
    priceLine: priceLines.length > 0,
    sent,
    blocker,
  };
}

/** The step line under a bid's title. Each step opens the place its work is done. */
export function BidSteps({ progress, onOpen, onReview }: { progress: BidProgress; onOpen: (tab: TabKey) => void; onReview?: boolean }) {
  // On the Review view the page itself opens with the same sentence: saying it twice costs a
  // fifth of the window. Any other warning (a passed deadline) still shows there.
  const repeats = onReview && progress.toFix > 0 && !!progress.blocker?.text.includes("could get this offer rejected");
  return (
    <>
      <ol className="bid-steps" aria-label="Where this bid is">
        {progress.steps.map((s) => (
          <li key={s.key} className={`bs ${s.state}`}>
            <button
              type="button"
              onClick={() => onOpen(s.tab)}
              aria-current={s.state === "now" || s.state === "busy" ? "step" : undefined}
              title={`${s.label}: ${s.note}`}
            >
              <span className="bs-mark" aria-hidden="true">
                {s.state === "done" ? (
                  <svg viewBox="0 0 12 12" width="10" height="10">
                    <path d="M2.5 6.2l2.3 2.3 4.7-5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                ) : s.state === "busy" ? (
                  <span className="bs-spin" />
                ) : null}
              </span>
              <span className="bs-text">
                <span className="bs-label">{s.label}</span>
                <span className="bs-note">{s.note}</span>
              </span>
            </button>
          </li>
        ))}
      </ol>
      {progress.blocker && !repeats && (
        <p className={`bid-blocker ${progress.blocker.tone}`} role="status">
          {progress.blocker.text}
        </p>
      )}
    </>
  );
}

/** The views inside one section, when it has more than one. */
export function SubNav<K extends string>({
  items,
  active,
  onSelect,
  label,
}: {
  items: { key: K; label: string; count?: string | number }[];
  active: K;
  onSelect: (k: K) => void;
  label: string;
}) {
  if (items.length < 2) return null;
  return (
    <div className="sub-nav" role="tablist" aria-label={label}>
      {items.map((i) => (
        <button
          key={i.key}
          type="button"
          role="tab"
          aria-selected={active === i.key}
          className={active === i.key ? "on" : ""}
          onClick={() => onSelect(i.key)}
        >
          {i.label}
          {i.count ? <span className="sn-count">{i.count}</span> : null}
        </button>
      ))}
    </div>
  );
}
