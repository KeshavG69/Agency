/**
 * Contracts (post-award): API shapes, calls, queries and the small derivations the screens
 * share. The server is `backend/routers/contracts.py`; field names are its snake_case.
 *
 * Model (mirrors how contracts teams track CDRLs):
 *   Deliverable  = what the contract requires: title, CDRL number, who receives it, how often.
 *   Submission   = ONE delivery of it: a period, a due date, a status, the files sent.
 *
 * A contract created from a won bid starts SPARSE — a solicitation has no contract number,
 * period of performance, obligated or ceiling value — so every one of those is optional here
 * and every screen has to read "Not set" rather than assume it.
 */
import { queryOptions } from "@tanstack/react-query";
import apiClient from "@/lib/api/client";

export type SubmissionStatus =
  | "not_started"
  | "in_progress"
  | "submitted"
  | "under_review"
  | "accepted"
  | "rejected"
  | "canceled";

export const STATUS_LABEL: Record<SubmissionStatus, string> = {
  not_started: "Not started",
  in_progress: "Working",
  submitted: "Sent",
  under_review: "Under review",
  accepted: "Accepted",
  rejected: "Rejected",
  canceled: "Skipped",
};

/** The one button that moves a submission forward, per status (none once it's done). */
export const NEXT_STEP: Partial<Record<SubmissionStatus, { label: string; to: SubmissionStatus }>> = {
  not_started: { label: "Start working", to: "in_progress" },
  in_progress: { label: "Mark as sent", to: "submitted" },
  submitted: { label: "Mark under review", to: "under_review" },
  under_review: { label: "Mark accepted", to: "accepted" },
  rejected: { label: "Start revision", to: "in_progress" },
};

/** Done = no longer owed: accepted, or skipped (canceled) for that period. */
export const isDone = (s: SubmissionStatus) => s === "accepted" || s === "canceled";
/** With the government: sent, waiting for them. */
export const isWaiting = (s: SubmissionStatus) => s === "submitted" || s === "under_review";

export interface Submission {
  id: string;
  period_key: string;
  period: string;
  due: string; // YYYY-MM-DD
  status: SubmissionStatus;
  submitted_at?: string | null;
  /** An agent drafted this delivery; it waits for a person to review and send it. */
  ai_draft?: boolean;
  files?: string[];
}

export type Frequency = "monthly" | "quarterly" | "once" | "as_required";

export interface Deliverable {
  id: string;
  title: string;
  cdrl?: string | null;
  recipient: string;
  frequency: Frequency;
  due_day?: number | null;
  submissions: Submission[];
}

export interface PointOfContact {
  role: string;
  side: "ours" | "government";
  name?: string | null;
}

export interface ContractValue {
  obligated?: number | null;
  current?: number | null;
  ceiling?: number | null;
}

export interface ContractPop {
  start?: string | null;
  end?: string | null;
  potential_end?: string | null;
}

export interface SharePointFolderRef {
  name?: string;
  web_url?: string;
}

export interface SuggestedDeliverable {
  id: string;
  title: string;
  cdrl?: string | null;
  recipient?: string | null;
  frequency: Frequency;
  due_day?: number | null;
  due_rule?: string | null;
  /** The exact words in the bid's files this came from. */
  quote: string;
  /** Code found the quote in the files. False = shown as "check this", never hidden. */
  verified: boolean;
  state: "pending" | "accepted" | "dismissed";
}

/** The AI's read of the won bid's files (suggested deliverables). */
export interface ContractReading {
  status: "reading" | "ready" | "failed";
  message?: string | null;
  summary?: string | null;
  from_summary?: boolean;
  items?: SuggestedDeliverable[];
}

export interface Contract {
  id: string;
  reading?: ContractReading | null;
  title: string;
  number?: string | null;
  agency?: string | null;
  role?: "prime" | "sub" | null;
  contract_type?: string | null;
  naics?: string | null;
  value?: ContractValue;
  pop?: ContractPop;
  opportunity_id?: string | null;
  created_from?: "won" | "manual";
  sharepoint_folder?: SharePointFolderRef | null;
  contacts?: PointOfContact[];
  deliverables: Deliverable[];
  updated_at?: string;
}

export type ContractFields = Partial<
  Pick<Contract, "title" | "number" | "agency" | "role" | "contract_type" | "naics" | "value" | "pop" | "contacts">
>;

export interface NewDeliverableInput {
  title: string;
  cdrl?: string;
  recipient: string;
  frequency: Frequency;
  due_day?: number;
  due?: string;
}

// ---- API ---------------------------------------------------------------------------------

export async function fetchContracts(opportunityId?: string): Promise<Contract[]> {
  const { data } = await apiClient.get("/api/contracts", {
    params: opportunityId ? { opportunity_id: opportunityId } : undefined,
  });
  return data.items;
}

export async function fetchContract(id: string): Promise<Contract> {
  const { data } = await apiClient.get(`/api/contracts/${id}`);
  return data;
}

export async function createContract(fields: ContractFields & { title: string }): Promise<Contract> {
  const { data } = await apiClient.post("/api/contracts", fields);
  return data;
}

export async function updateContract(id: string, fields: ContractFields): Promise<Contract> {
  const { data } = await apiClient.patch(`/api/contracts/${id}`, fields);
  return data;
}

export async function addDeliverable(id: string, d: NewDeliverableInput): Promise<Contract> {
  const { data } = await apiClient.post(`/api/contracts/${id}/deliverables`, d);
  return data;
}

export async function deleteDeliverable(id: string, deliverableId: string): Promise<Contract> {
  const { data } = await apiClient.delete(`/api/contracts/${id}/deliverables/${deliverableId}`);
  return data;
}

export async function setSubmissionStatus(
  id: string,
  deliverableId: string,
  submissionId: string,
  status: SubmissionStatus,
): Promise<Contract> {
  const { data } = await apiClient.patch(
    `/api/contracts/${id}/deliverables/${deliverableId}/submissions/${submissionId}`,
    { status },
  );
  return data;
}

/** Ask the AI to (re)read the won bid's files for this contract's deliverables. */
export async function readContract(id: string): Promise<Contract> {
  const { data } = await apiClient.post(`/api/contracts/${id}/read`);
  return data;
}

export async function resolveSuggestion(
  id: string,
  suggestionId: string,
  decision: "accept" | "dismiss",
): Promise<Contract> {
  const { data } = await apiClient.post(`/api/contracts/${id}/suggestions/${suggestionId}/${decision}`);
  return data;
}

export type Outcome = "Submitted" | "Won" | "Lost" | "Cancelled";
export const OUTCOMES: Outcome[] = ["Submitted", "Won", "Lost", "Cancelled"];

export async function setOpportunityOutcome(
  opportunityId: string,
  outcome: Outcome | null,
): Promise<{ stage: string; contract_id: string | null }> {
  const { data } = await apiClient.post(`/api/opportunities/${opportunityId}/outcome`, { outcome });
  return data;
}

// ---- queries -----------------------------------------------------------------------------

export const contractKeys = {
  all: ["contracts"] as const,
  list: ["contracts", "list"] as const,
  forOpportunity: (oppId: string) => ["contracts", "for-opportunity", oppId] as const,
  one: (id: string) => ["contracts", "one", id] as const,
};

export function contractsQuery() {
  return queryOptions({ queryKey: contractKeys.list, queryFn: () => fetchContracts() });
}

export function contractQuery(id: string) {
  return queryOptions({
    queryKey: contractKeys.one(id),
    queryFn: () => fetchContract(id),
    // While the AI is reading the bid's files, check back every few seconds.
    refetchInterval: (q) => (q.state.data?.reading?.status === "reading" ? 4000 : false),
  });
}

export function contractForOpportunityQuery(oppId: string) {
  return queryOptions({
    queryKey: contractKeys.forOpportunity(oppId),
    queryFn: async () => (await fetchContracts(oppId))[0] ?? null,
  });
}

// ---- derivations -------------------------------------------------------------------------

export function scheduleText(d: Pick<Deliverable, "frequency" | "due_day">): string {
  const day = d.due_day ? ordinal(d.due_day) : null;
  switch (d.frequency) {
    case "monthly":
      return day ? `Monthly, due on the ${day}` : "Monthly";
    case "quarterly":
      return day ? `Quarterly, due on the ${day}` : "Quarterly";
    case "once":
      return "Once";
    case "as_required":
      return "As required";
  }
}

function ordinal(n: number): string {
  const s = ["th", "st", "nd", "rd"];
  const v = n % 100;
  return `${n}${s[(v - 20) % 10] || s[v] || s[0]}`;
}

/** Whole days from today to a YYYY-MM-DD date (negative = past). Local calendar days. */
export function daysUntil(isoDate: string, from = new Date()): number {
  const t = new Date(from.getFullYear(), from.getMonth(), from.getDate());
  const [y, m, d] = isoDate.split("-").map(Number);
  return Math.round((new Date(y, m - 1, d).getTime() - t.getTime()) / 86_400_000);
}

/**
 * The earliest submission WE still owe. Sent ones waiting on the government are excluded:
 * their due date has passed by design, and counting them read as "35 days overdue" for a
 * report that went in on time.
 */
export function nextDue(d: Deliverable): Submission | null {
  return (
    [...d.submissions]
      .filter((s) => !isDone(s.status) && !isWaiting(s.status))
      .sort((a, b) => a.due.localeCompare(b.due))[0] ?? null
  );
}

export function deliverableHealth(ds: Deliverable[], today = new Date()) {
  let due30 = 0;
  let overdue = 0;
  let waiting = 0;
  let accepted = 0;
  let rejected = 0;
  for (const d of ds)
    for (const s of d.submissions) {
      if (s.status === "accepted") accepted++;
      else if (s.status === "rejected") rejected++;
      else if (isWaiting(s.status)) waiting++;
      else if (s.status !== "canceled") {
        const n = daysUntil(s.due, today);
        if (n < 0) overdue++;
        else if (n <= 30) due30++;
      }
    }
  return { due30, overdue, waiting, accepted, rejected };
}

/** "Recompete opens …": 16 months before the last possible end date. Null without dates. */
export function recompeteDate(c: Contract): string | null {
  const end = c.pop?.potential_end || c.pop?.end;
  if (!end) return null;
  const [y, m, d] = end.split("-").map(Number);
  const r = new Date(y, m - 1 - 16, d);
  return `${r.getFullYear()}-${String(r.getMonth() + 1).padStart(2, "0")}-${String(r.getDate()).padStart(2, "0")}`;
}

export const roleLabel = (r?: Contract["role"]) => (r === "prime" ? "Prime" : r === "sub" ? "Subcontract" : null);
