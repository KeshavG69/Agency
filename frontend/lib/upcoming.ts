/**
 * Upcoming bids: other firms' contracts that end in the next 24 months, scored against the
 * company's own past awards. The server is `backend/routers/upcoming.py`.
 *
 * Every value comes from the public award record. One the record does not hold is null here,
 * and the screen says "Not on record" for it.
 */
import { queryOptions } from "@tanstack/react-query";
import apiClient from "@/lib/api/client";

export interface UpcomingSignal {
  id: string;
  title?: string | null;
  type?: string | null;
  response_deadline?: string | null;
}

export interface VehicleInfo {
  piid: string;
  solicitation?: string | null;
  name?: string | null;
  end_date?: string | null;
  multiple?: boolean | null;
  /** true: the company holds this vehicle. false: it does not. null: the record does not say. */
  held?: boolean | null;
  held_via?: string | null;
}

export interface UpcomingContract {
  key: string;
  award_id: string;
  /** The description in readable case, for display. */
  title?: string | null;
  recipient_name?: string | null;
  vehicle_info?: VehicleInfo | null;
  url?: string | null;
  recipient?: string | null;
  obligated?: number | null;
  ceiling?: number | null;
  start_date?: string | null;
  end_date?: string | null;
  potential_end_date?: string | null;
  agency?: string | null;
  sub_agency?: string | null;
  office?: string | null;
  naics?: string | null;
  psc?: string | null;
  description?: string | null;
  set_aside?: string | null;
  offers?: number | null;
  competition?: string | null;
  vehicle?: string | null;
  ours?: boolean;
  same_office?: boolean;
  size_fit?: "fits" | "stretch" | "too large" | "unknown";
  score?: number | null;
  why?: string | null;
  missing?: string | null;
  signals?: UpcomingSignal[];
  likely_recompete?: boolean;
}

export interface UpcomingScan {
  status: "never" | "running" | "done" | "failed";
  step?: string | null;
  message?: string | null;
  finished_at?: string | null;
  counts?: { found: number; read?: number; shown: number; ours: number; likely_recompete: number };
}

export interface UpcomingData {
  contracts: UpcomingContract[];
  ours: UpcomingContract[];
  profile: {
    agencies: string[];
    size?: { min: number; max: number; from_past_awards?: boolean } | null;
    naics: string[];
    past_awards: number;
    built_at?: string | null;
  };
  scan: UpcomingScan;
  /** How many contracts are being pursued (shown on the Pursuing tab). */
  pursuing: number;
}

export interface UpcomingSettings {
  agencies: string[];
  min_value: number | null;
  max_value: number | null;
}

export async function fetchUpcoming(): Promise<UpcomingData> {
  const { data } = await apiClient.get("/api/upcoming");
  return data;
}

export async function startUpcomingScan(): Promise<{ started: boolean; running: boolean }> {
  const { data } = await apiClient.post("/api/upcoming/scan");
  return data;
}

export async function dismissUpcoming(key: string): Promise<void> {
  await apiClient.post(`/api/upcoming/${encodeURIComponent(key)}/dismiss`);
}

export async function saveUpcomingSettings(body: UpcomingSettings): Promise<void> {
  await apiClient.put("/api/upcoming/settings", body);
}

export const upcomingKey = ["upcoming"] as const;

export function upcomingQuery() {
  return queryOptions({
    queryKey: upcomingKey,
    queryFn: fetchUpcoming,
    // A scan takes several minutes; check back while one is running.
    refetchInterval: (q) => (q.state.data?.scan?.status === "running" ? 5000 : false),
  });
}

// ---- pursuits: contracts the company has decided to go after ------------------------------

export type PursuitStatus = "pursuing" | "rfp_out" | "dropped";
export type PursuitRole = "prime" | "sub";
export type StepId = "qualify" | "meet_office" | "team" | "past_performance" | "find_rfp";

export interface PursuitStep {
  id: StepId;
  title: string;
  why: string;
  due_on: string;
  /** Its own date has already passed (the contract was found late). */
  behind: boolean;
  done: boolean;
  done_at?: string | null;
  done_by?: string | null;
  next: boolean;
}

export interface BidFact {
  label: string;
  tone: "ok" | "check" | "warn";
  text: string;
  evidence?: string;
}

export interface KnownBy {
  owner?: string | null;
  owner_email?: string | null;
  messages: number;
  last_contact?: string | null;
}

export interface OfficePerson {
  name?: string | null;
  email: string;
  notices: number;
  latest_notice?: string | null;
  latest_on?: string | null;
  known_by: KnownBy[];
}

export interface IncumbentPerson {
  name?: string | null;
  email: string;
  title?: string | null;
  company?: string | null;
  known_by: KnownBy[];
}

/** A notice the contract's office published, found by the re-bid check. */
export interface PursuitNotice {
  id: string;
  title?: string | null;
  type?: string | null;
  /** award: someone won it. rebid: a solicitation. sole_source: a justification. early: before the RFP. */
  kind: "award" | "rebid" | "sole_source" | "early";
  active: boolean;
  posted_date?: string | null;
  response_deadline?: string | null;
  solicitation_number?: string | null;
  awardee?: string | null;
  link?: string | null;
  /** Its name resembles the contract's. */
  similar: boolean;
  /** The bid in the Pipeline for this notice, when there is one. */
  opportunity_id?: string | null;
}

/** A contract the same office started since, found by the re-bid check. */
export interface NewAward {
  id: string;
  award_id: string;
  recipient?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  obligated?: number | null;
  title?: string | null;
  url?: string | null;
  similar: boolean;
  /** Enough like the old contract, in name or size, to be its replacement. */
  likely: boolean;
}

export interface RebidCheck {
  status: "never" | "running" | "done" | "failed";
  at?: string | null;
  since?: string | null;
  summary?: string | null;
  notices: PursuitNotice[];
  incumbent: NewAward[];
  others: NewAward[];
  extended?: { from: string; to: string } | null;
  errors: string[];
}

export interface PursuitNote {
  id: string;
  text: string;
  by: string;
  at: string;
}

export interface PastContract {
  award_id: string;
  description?: string | null;
  office?: string | null;
  obligated?: number | null;
  end_date?: string | null;
  url?: string | null;
  same_office: boolean;
}

export interface Pursuit {
  key: string;
  status: PursuitStatus;
  role: PursuitRole | null;
  contract: UpcomingContract & { pricing_type?: string | null };
  days_left: number | null;
  steps: PursuitStep[];
  facts: BidFact[];
  people: { office: OfficePerson[]; incumbent: IncumbentPerson[]; checked: boolean };
  past: PastContract[];
  check: RebidCheck;
  linked: { id: string; title?: string | null; stage?: string | null; response_deadline?: string | null } | null;
  notes: PursuitNote[];
  owner_email?: string | null;
}

export interface PursuitSummary {
  key: string;
  status: PursuitStatus;
  role: PursuitRole | null;
  title: string;
  award_id: string;
  office?: string | null;
  sub_agency?: string | null;
  recipient?: string | null;
  obligated?: number | null;
  end_date?: string | null;
  days_left: number | null;
  next: { id: StepId; title: string; due_on: string; behind: boolean } | null;
  notices: number;
  linked_opportunity_id?: string | null;
}

export interface BidHit {
  id: string;
  title?: string | null;
  solicitation_number?: string | null;
  agency?: string | null;
  response_deadline?: string | null;
  type?: string | null;
}

const P = (key: string) => `/api/upcoming/pursuits/${encodeURIComponent(key)}`;

export async function pursueContract(key: string): Promise<Pursuit> {
  return (await apiClient.post(`/api/upcoming/${encodeURIComponent(key)}/pursue`)).data;
}
export async function fetchPursuits(): Promise<{ pursuing: PursuitSummary[]; stopped: PursuitSummary[] }> {
  return (await apiClient.get("/api/upcoming/pursuits")).data;
}
export async function fetchPursuit(key: string): Promise<Pursuit> {
  return (await apiClient.get(P(key))).data;
}
/** What a change returns: only the parts of the page it can alter, merged into the cached page. */
export type PursuitPatch = Pick<Pursuit, "key" | "status" | "role" | "steps" | "notes"> &
  Partial<Pick<Pursuit, "check" | "linked">>;

export async function setPursuitStep(key: string, step: StepId, done: boolean): Promise<PursuitPatch> {
  return (await apiClient.post(`${P(key)}/steps/${step}`, { done })).data;
}
export async function setPursuitRole(key: string, role: PursuitRole | null): Promise<PursuitPatch> {
  return (await apiClient.post(`${P(key)}/role`, { role })).data;
}
export async function addPursuitNote(key: string, text: string): Promise<PursuitPatch> {
  return (await apiClient.post(`${P(key)}/notes`, { text })).data;
}
export async function deletePursuitNote(key: string, noteId: string): Promise<PursuitPatch> {
  return (await apiClient.delete(`${P(key)}/notes/${noteId}`)).data;
}
export async function dismissPursuitNotice(key: string, opportunityId: string): Promise<PursuitPatch> {
  return (await apiClient.post(`${P(key)}/notices/${opportunityId}/dismiss`)).data;
}
export async function linkPursuitBid(key: string, opportunityId: string | null): Promise<PursuitPatch> {
  return (await apiClient.post(`${P(key)}/link`, { opportunity_id: opportunityId })).data;
}
export async function checkPursuitNow(key: string): Promise<PursuitPatch> {
  return (await apiClient.post(`${P(key)}/check`)).data;
}
/** Bring a SAM.gov notice into the Pipeline (the same call as "Add opportunity" by link). */
export async function addNoticeToPipeline(link: string): Promise<string> {
  return (await apiClient.post("/api/opportunities/from-sam", { url: link })).data.opportunity_id;
}
export async function searchPipelineBids(key: string, q: string): Promise<BidHit[]> {
  return (await apiClient.get(`${P(key)}/bids`, { params: { q } })).data.bids;
}
export async function stopPursuit(key: string): Promise<void> {
  await apiClient.post(`${P(key)}/stop`);
}

export const pursuitKeys = {
  list: ["upcoming", "pursuits"] as const,
  one: (key: string) => ["upcoming", "pursuit", key] as const,
};

export function pursuitsQuery() {
  return queryOptions({ queryKey: pursuitKeys.list, queryFn: fetchPursuits });
}
export function pursuitQuery(key: string) {
  return queryOptions({
    queryKey: pursuitKeys.one(key),
    queryFn: () => fetchPursuit(key),
    // The re-bid check takes several seconds; look again until it has finished.
    refetchInterval: (q) => (q.state.data?.check?.status === "running" ? 3000 : false),
  });
}
