// Types + live API calls. No sample/fake data — everything comes from the backend.
// All calls go through the shared axios client (apiClient), which injects the
// auth Bearer token and transparently refreshes it on 401. The only exception is
// the Excel upload (multipart), which uses fetch with a manual auth header.

import apiClient from "@/lib/api/client";
import { API_BASE } from "@/lib/api/base";

export { API_BASE };

function authHeader(): Record<string, string> {
  const t = typeof window !== "undefined" ? localStorage.getItem("access_token") : null;
  return t ? { Authorization: `Bearer ${t}` } : {};
}

export type BidDecision = "Bid" | "No-Bid" | "Watch";

export interface DocItem {
  id: string;
  title: string;
  type: string;
  url: string;
  status: string;
  created_at?: string;
  agent_id?: string; // "manual_upload" = user-uploaded source doc; "capture_agent" = generated
  sharepoint_url?: string | null; // set once the file is filed into the Bid's SharePoint folder
}
export interface CallItem {
  name: string;
  talking_point: string;
  status?: string;
  created_at?: string;
}
export interface TaskItem {
  name: string;
  description?: string;
  status?: string;
  due_date?: string | null;
  created_at?: string;
}
export interface RecommendedContact {
  name: string;
  email?: string | null;
  company?: string | null;
  title?: string | null;
  relevance_score?: number | null;
  reason?: string;
  suggested_outreach?: string;
  source?: string | null; // "manual" when a rep added the contact from the Contacts tab
}
// One outreach email the Mail Agent drafted — shaped for the artifact + send tool.
export interface OutreachDraft {
  to?: string | null;
  to_name?: string | null;
  cc?: string[];
  subject: string;
  body: string;
  is_html?: boolean;
  grounded_on?: string[];
}

// ---- Analyst risk assessment ----
// `blocker` is a HARD DISQUALIFIER (forces No-Bid). Everything else is a risk to weigh or a
// gate for the rep to confirm — never a reason to reject on its own.
export type RiskSeverity = "blocker" | "high" | "medium" | "low";
export type RiskLevel = "Low" | "Medium" | "High";
export type RiskFactorKind =
  | "capability"
  | "eligibility"
  | "competition"
  | "past_performance"
  | "scope_clarity"
  | "schedule"
  | "contract_type"
  | "teaming";
export interface RiskFactor {
  factor: RiskFactorKind;
  severity: RiskSeverity;
  note: string;
}

export interface Opportunity {
  /** A person said this bid has no subcontractors. Unset means nobody has been asked yet. */
  team_solo?: boolean;
  id: string;
  title: string;
  agency?: string;
  contract_vehicle?: string | null; // GSA MAS, OASIS+ … (manual uploads)
  sin?: string | null;
  requirements_status?: ProposalRequirements["status"];
  requirements_done?: number;
  requirements_total?: number;
  naics?: string;
  set_aside?: string;
  estimated_value?: number | null;
  response_deadline?: string;
  stage: string;
  bid_decision?: BidDecision;
  decision_overridden?: boolean; // true when a human set the verdict manually
  assigned_to?: string[]; // member user-ids this opportunity is assigned to (empty = unassigned)
  priority_score?: number;
  analyst_rationale?: string;
  // Structured risk from the Analyst — the same judgement its rationale explains in prose,
  // kept as fields so the UI can show a meter and name each risk with its reasoning.
  risk_level?: RiskLevel | null;
  risk_factors?: RiskFactor[];
  // Solicitation documents SAM.gov doesn't post (CUI, by request), with the drafted request.
  restricted_documents?: RestrictedDocuments | null;
  poc_name?: string;
  capture_approved?: boolean;
  captured_at?: string | null; // set when the Capture agent finishes its deliverables
  capture_error?: string | null; // why a capture run terminally failed
  // Set when a capture run terminally failed. A first-class state — NOT captured_at — so a
  // dead run leaves "Processing" without masquerading as "Capture complete".
  capture_failed_at?: string | null;
  ingesting?: boolean; // manual upload -> parse -> digest -> Analyst pipeline still running
  ingest_error?: string | null; // set when the ingest pipeline terminally failed
  // raw opportunity fields surfaced in the detail view
  source?: string; // "sam.gov" | "excel" — where this opportunity was ingested from
  added_by?: string | null; // set when a person pasted its link or uploaded it themselves
  solicitation_number?: string;
  notice_id?: string;
  psc_code?: string;
  opp_type?: string;
  posted_date?: string;
  place_of_performance?: string;
  poc_email?: string;
  description?: string;
  link?: string | null;
  analyzed_at?: string;
  // "first_pass" = sorted by the quick first look only; the Analyst has not read it.
  analyzed_by?: string;
  calls?: CallItem[];
  tasks?: TaskItem[];
  documents?: DocItem[];
  recommended_contacts?: RecommendedContact[]; // CRM agent's graph search results
  contacts_searched_at?: string | null;
  outreach_drafts?: OutreachDraft[]; // Mail agent's per-contact drafts
  outreach_drafted_at?: string | null;
  sharepoint_folder?: SharePointFolder | null; // Bid workspace auto-created in SharePoint
  sharepoint_folder_at?: string | null;
}

// Pointer to the per-Bid folder tree created in SharePoint (Shared Documents library).
export interface SharePointFolder {
  drive_id?: string;
  folder_id?: string;
  name?: string;
  web_url?: string;
  library?: string;
  subfolders?: Record<string, { id?: string; web_url?: string }>;
}

// One item currently living in a Bid folder (read LIVE from SharePoint).
export interface SharePointFile {
  subfolder: string;
  id?: string;
  name?: string;
  web_url?: string;
  edit_url?: string | null; // opens the file in Office-for-the-web edit mode (files only)
  size?: number;
  is_folder?: boolean;
  modified?: string | null;
}
export interface SharePointFilesResponse {
  connected: boolean;
  folder?: SharePointFolder | null;
  files: SharePointFile[];
  error?: string;
}

// The Documents tab's LIVE read of the Bid folder — a file a human drops into SharePoint
// shows up here automatically (the "read" half of two-way sync).
export async function fetchOpportunitySharePointFiles(id: string): Promise<SharePointFilesResponse> {
  const { data } = await apiClient.get(`/api/opportunities/${id}/sharepoint-files`);
  return data;
}

// One relevant incoming mail (from a known contact on an active Bid), surfaced on the
// Dashboard. DRAFT-ONLY: `suggested_reply` is text only until the user explicitly asks to
// create a real Outlook draft — nothing here ever gets sent by the app.
export interface MailTriageCard {
  id: string;
  organization_id: string;
  employee_email: string;
  opportunity_id: string;
  message_id: string;
  sender_email: string;
  sender_name?: string | null;
  subject: string;
  snippet: string;
  received_at?: string | null;
  conversation_id?: string | null;
  web_link?: string | null; // opens the original mail in Outlook
  status: "unread" | "read" | "dismissed" | "replied";
  suggested_reply?: string | null;
  reply_error?: string | null; // set if reply generation exhausted its retries
}

export async function fetchMailTriage(): Promise<{ cards: MailTriageCard[] }> {
  const { data } = await apiClient.get("/api/mail-triage");
  return data;
}

export async function markMailTriageRead(id: string): Promise<void> {
  await apiClient.post(`/api/mail-triage/${id}/read`);
}

export async function dismissMailTriage(id: string): Promise<void> {
  await apiClient.post(`/api/mail-triage/${id}/dismiss`);
}

export async function draftMailTriageReply(id: string): Promise<{ drafting_started: boolean; task_id: string }> {
  const { data } = await apiClient.post(`/api/mail-triage/${id}/draft-reply`);
  return data;
}

export type RestrictedDocuments = {
  documents: string[];
  request_to?: string | null;
  subject: string;
  body: string;
  who_may_request?: string | null;
  quote?: string;
  status: "drafted" | "draft_created";
  // Listed by the notice after the person's request (an amendment): not in their email yet.
  new_documents?: string[];
};

export async function checkRestrictedDocuments(id: string): Promise<{ restricted_documents: RestrictedDocuments | null }> {
  const { data } = await apiClient.post(`/api/opportunities/${id}/restricted-documents/check`);
  return data;
}

export async function draftRestrictedRequest(
  id: string,
  email: { to: string[]; subject: string; body: string },
): Promise<{ created: boolean; web_link?: string | null }> {
  const { data } = await apiClient.post(`/api/opportunities/${id}/restricted-documents/outlook`, email);
  return data;
}

export async function createOutlookDraft(
  id: string,
  comment: string,
): Promise<{ created: boolean; web_link?: string | null }> {
  const { data } = await apiClient.post(`/api/mail-triage/${id}/create-outlook-draft`, { comment });
  return data;
}

// The pipeline board columns.
export const STAGES = ["Discover", "Qualify", "Capture", "Pursue", "Submitted"];

// REMOVED: fetchOpportunities() — it hit GET /api/opportunities, which returned the whole
// org enriched in one payload (~10 MB / 9.5 s on a large org). It had no callers left; the
// pipeline uses fetchOpportunityPage() and the detail pane fetches one record at a time.

// ---- Paginated pipeline (server-side filter/search/calendar + slim rows) ----
// List rows are SLIM: no documents/calls/tasks/recommended_contacts/outreach_drafts/
// analyst_rationale/description. Those come only from fetchOpportunity(id).
export interface PipelineParams {
  status?: string; // "all" | "Bid" | "Watch" | "No-Bid" | "captured" | "ingesting" | "processing" | "new"
  agencies?: string[];
  naics?: string[];
  setAsides?: string[];
  source?: string;
  value?: string; // "any" | "lt1m" | "1to10m" | "gt10m"
  due?: string; // "any" | "7" | "30" | "90"
  q?: string;
  postedDate?: string | null;
  group?: string; // "all" | one of the five pipeline groups
}

function pipelineQuery(p: PipelineParams): URLSearchParams {
  const qs = new URLSearchParams();
  if (p.status && p.status !== "all") qs.set("status", p.status);
  (p.agencies ?? []).forEach((a) => qs.append("agency", a));
  (p.naics ?? []).forEach((n) => qs.append("naics", n));
  (p.setAsides ?? []).forEach((s) => qs.append("set_aside", s));
  if (p.source) qs.set("source", p.source);
  if (p.value && p.value !== "any") qs.set("value", p.value);
  if (p.due && p.due !== "any") qs.set("due", p.due);
  if (p.q && p.q.trim()) qs.set("q", p.q.trim());
  if (p.postedDate) qs.set("posted_date", p.postedDate);
  if (p.group && p.group !== "all") qs.set("group", p.group);
  return qs;
}

export interface OpportunityPage {
  items: Opportunity[];
  total: number;
  offset: number;
  limit: number;
  // Present unless the caller asked for withCounts: false — see fetchOpportunityPage.
  counts?: Record<string, number>;
  in_flight?: number;
  /** How many opportunities are in each pipeline group, for the current search and filters. */
  groups?: Record<string, number> | null;
}
export async function fetchOpportunityPage(
  p: PipelineParams & { offset?: number; limit?: number; withCounts?: boolean },
): Promise<OpportunityPage> {
  const qs = pipelineQuery(p);
  qs.set("offset", String(p.offset ?? 0));
  qs.set("limit", String(p.limit ?? 50));
  // The status pill counts now ride along with the page — rows, total and counts are
  // fetched concurrently server-side, so one request replaces two. Pass false where the
  // caller does not render the pills (e.g. the Bid sidebar).
  if (p.withCounts === false) qs.set("with_counts", "false");
  const { data } = await apiClient.get(`/api/opportunities/page?${qs.toString()}`);
  return data;
}

export async function fetchOpportunityCounts(
  p: PipelineParams,
): Promise<{ counts: Record<string, number>; in_flight: number; groups?: Record<string, number> }> {
  const { data } = await apiClient.get(`/api/opportunities/counts?${pipelineQuery(p).toString()}`);
  return data;
}

export async function fetchFacets(): Promise<{ agencies: string[]; naics: string[]; set_asides: string[] }> {
  const { data } = await apiClient.get("/api/opportunities/facets");
  return data;
}

export async function fetchPostedDates(p: PipelineParams): Promise<string[]> {
  const { data } = await apiClient.get(`/api/opportunities/posted-dates?${pipelineQuery(p).toString()}`);
  return data.dates ?? [];
}

// The FULL enriched opportunity (documents/calls/tasks + heavy fields) for the detail pane.
export async function fetchOpportunity(id: string): Promise<Opportunity> {
  const { data } = await apiClient.get(`/api/opportunities/${id}`);
  return data;
}

// The org's Bid set (few) for the left sidebar + dashboard — independent of the paged list.
//
// Pages through rather than asking for one huge response. The API caps a page at 100, and
// the previous single `limit: 500` call had two problems: it would now be rejected, and it
// SILENTLY TRUNCATED at 500 — an org with more active pursuits than that simply lost the
// rest from its sidebar with no error anywhere. Looping is both correct and bounded: it
// stops as soon as a short page comes back.
export async function fetchBids(): Promise<Opportunity[]> {
  const PAGE_SIZE = 100; // the server's hard ceiling — see MAX_PAGE_SIZE in crm_store
  const MAX_PAGES = 20; // 2,000 active bids is far beyond real; a guard against a bad total

  // ONE round trip to learn the size, then the remainder CONCURRENTLY.
  //
  // This used to walk the pages in a `for await` loop, so an org with 272 Bids paid three
  // round trips end-to-end before the Dashboard could draw anything. Against a cluster
  // ~400ms away that is over a second of pure waiting for pages the browser could have
  // asked for at the same time. The first page still has to come back alone, because its
  // `total` is what says how many more there are.
  const first = await fetchOpportunityPage({
    status: "Bid",
    offset: 0,
    limit: PAGE_SIZE,
    // The sidebar never renders the status pills, so skip computing them per page.
    withCounts: false,
  });
  if (first.items.length < PAGE_SIZE || first.items.length >= first.total) return first.items;

  const pages = Math.min(Math.ceil(first.total / PAGE_SIZE), MAX_PAGES);
  const rest = await Promise.all(
    Array.from({ length: pages - 1 }, (_, i) =>
      fetchOpportunityPage({
        status: "Bid",
        offset: (i + 1) * PAGE_SIZE,
        limit: PAGE_SIZE,
        withCounts: false,
      }),
    ),
  );
  return [...first.items, ...rest.flatMap((p) => p.items)];
}

// Trigger an on-demand SAM.gov pull for this org (NAICS-filtered, still-open notices).
// Runs in the background (download + ingest + Analyst); the UI polls fetchOpportunityPage.
export interface SamScanResult {
  scan_started?: boolean;
  task_id?: string;
  organization_id?: string;
}
export async function pullFromSam(lookbackDays = 1): Promise<SamScanResult> {
  const { data } = await apiClient.post(`/api/ingestion/sam/scan?lookback_days=${lookbackDays}`);
  return data;
}

export async function uploadExcel(file: File): Promise<void> {
  const form = new FormData();
  form.append("file", file);
  // Multipart — let the browser set the boundary; just add the auth header.
  const res = await fetch(`${API_BASE}/api/ingestion/excel`, {
    method: "POST",
    headers: authHeader(),
    body: form,
  });
  if (!res.ok) throw new Error(`Upload failed: ${res.status}`);
}

export interface ManualOpportunityResult {
  opportunity_id: string;
  created: boolean;
  files: number;
  processing: boolean;
}

// Add an opportunity from its SAM.gov link: the backend reads the notice, then pulls its files,
// page text and the Analyst's verdict in the background (it shows under Ingesting meanwhile).
export async function importFromSamLink(url: string): Promise<ManualOpportunityResult & { title?: string; warning?: string | null }> {
  try {
    const { data } = await apiClient.post("/api/opportunities/from-sam", { url });
    return { files: 0, ...data };
  } catch (e) {
    const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
    throw new Error(typeof detail === "string" ? detail : "Couldn't import that notice. Please try again.");
  }
}

// Manually add an opportunity: title + solicitation number + description + files.
// Multipart (files) → raw fetch + auth header, like uploadExcel. The backend uploads
// the files, parses + digests them (small model), and runs the Analyst in the background.
export async function createManualOpportunity(
  fields: {
    title: string;
    number?: string;
    description?: string;
    agency?: string;
    dueDate?: string; // YYYY-MM-DD
    contractVehicle?: string;
    sin?: string;
  },
  files: File[],
): Promise<ManualOpportunityResult> {
  const form = new FormData();
  form.append("title", fields.title);
  if (fields.number) form.append("number", fields.number);
  if (fields.description) form.append("description", fields.description);
  if (fields.agency) form.append("agency", fields.agency);
  if (fields.dueDate) form.append("due_date", fields.dueDate);
  if (fields.contractVehicle) form.append("contract_vehicle", fields.contractVehicle);
  if (fields.sin) form.append("sin", fields.sin);
  for (const f of files) form.append("files", f); // repeated key → FastAPI list[UploadFile]
  const res = await fetch(`${API_BASE}/api/opportunities/manual`, {
    method: "POST",
    headers: authHeader(),
    body: form,
  });
  if (!res.ok) {
    // The server's own words when it gives them (e.g. a solicitation number already in use).
    const detail = await res.json().then((b) => b?.detail, () => null);
    throw new Error(typeof detail === "string" ? detail : "Couldn't add the opportunity. Please try again.");
  }
  return res.json();
}

// ---- Contact knowledge graph ----
export interface GraphNode {
  id: string;
  label: string;
  type: "Person" | "Company";
  email?: string;
  title?: string | null;
  company?: string | null;
  external?: boolean;
  enriched?: boolean;
  weight?: number;
}
export interface GraphEdge {
  source: string;
  target: string;
  type: string;
}
export interface ContactGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export async function fetchContactGraph(): Promise<ContactGraph> {
  const { data } = await apiClient.get("/api/contacts/graph");
  return data;
}

// ---- Contacts LIST (the graph is too heavy at ~3k nodes) ----
export interface ContactRow {
  name: string;
  email?: string | null;
  company?: string | null;
  title?: string | null;
  corr_count?: number;
  industry?: string | null;
  last_contact?: string | null;
}
// `total` is present only on the first page (offset 0); the client keeps it and pages the rest.
export interface ContactsPage {
  items: ContactRow[];
  total: number | null;
}
export async function fetchContactsPage(
  offset: number,
  limit: number,
  q: string,
): Promise<ContactsPage> {
  const { data } = await apiClient.get("/api/contacts", { params: { offset, limit, q } });
  return data;
}

// ---- SharePoint document structure graph ----
export interface SPNode {
  id: string;
  type: "site" | "library" | "folder" | "file" | "list";
  name: string;
  path?: string;
  ext?: string | null;
  web_url?: string | null;
  item_count?: number | null;
}
export interface SPGraph {
  nodes: SPNode[];
  edges: GraphEdge[];
  stats?: { sites: number; libraries: number; folders: number; files: number };
}

export async function fetchSharePointGraph(): Promise<SPGraph> {
  const { data } = await apiClient.get("/api/sharepoint/graph");
  return data;
}

// ---- required documents (what one solicitation says must be submitted) ----------------

export type RequirementKind =
  | "volume" | "plan" | "resume" | "form" | "certification" | "pricing"
  | "past_performance" | "letter" | "attachment" | "other";

export interface RequirementItem {
  id: string;
  title: string;
  kind: RequirementKind;
  detail?: string;
  page_limit?: string | null;
  page_limit_quote?: string;
  format?: string | null;
  source_ref?: string | null;
  quote?: string;
  verified: boolean; // false = the quote couldn't be confirmed in the files; a person should check
  // Who produces it: Collecct drafts it / a person signs it / PriceIQ / the company supplies it.
  production?: "write" | "sign" | "price" | "provide";
  gen_status?: "queued" | "writing" | "written" | "failed" | null;
  gen_error?: string | null;
  chat_status?: "answering" | "editing" | null; // the writer is answering, or changing one paragraph
  gaps?: string[]; // what a person must fill in or check in the draft
  pages?: number;
  done: boolean;
  note?: string;
  writer_notes?: { text: string; by?: string; at?: string }[]; // what people told the writer
  /** `working`: our own file behind the government's (PriceIQ's workbook), kept but not sent. */
  files: { id: string; title: string; size?: number; generated?: boolean; working?: boolean; edit_url?: string | null }[];
  added_by_person?: boolean;
  /** The server left this line's price detail and files out: this person may not see pricing. */
  pricing_hidden?: boolean;
  // A pricing line priced with PriceIQ: where the run stands, then the draft price it returned.
  pricing?: {
    status?: "queued" | "pricing" | "priced" | "failed";
    stage?: string | null;
    error?: string | null;
    total?: number | null;
    periods?: { label: string; total: number | null }[];
    positions?: number | null;
    estimated_staffing?: number;
    review_url?: string | null;
    file_note?: string | null;
    /** The subcontractors PriceIQ gave a sheet to, by name. */
    subcontractors?: string[] | null;
    /** The bid has subcontractors but this PriceIQ could not take them. */
    subcontractors_missed?: boolean;
    priced_at?: string;
    /** Set while the price is being put in the government's file. */
    placing_at?: string | null;
    /** Where the price was put: the government's own file(s) when it supplied one. */
    placed?: { files?: string[]; how?: string; total?: number | null; gaps?: string[]; error?: string | null } | null;
  };
  replaced_by_package?: boolean; // the package wrote this as separate sections: set aside, not counted
  dropped_by_reread?: boolean; // a re-read no longer lists this, but someone had worked on it
  // Set when the whole package was built: the round this document belongs to.
  phase?: string | null;
  phase_order?: number | null;
  due_now?: boolean; // false = a draft prepared for a later round, not part of what goes out now
  output?: string | null; // "slides" for a deck
  needs_restricted?: boolean; // can't be finished from the public files alone
}

type Evidence = { evidence?: Record<string, string>; unverified?: string[] };

export interface ProposalRequirements {
  status: "none" | "reading" | "ready" | "approved" | "failed";
  error?: string | null;
  solicitation_type?: "rfp" | "rfq" | "rfi" | "other";
  found_instructions?: boolean;
  summary?: string;
  submission?: Evidence & { due?: string | null; method?: string | null; address?: string | null;
    file_rules?: string | null; questions_due?: string | null };
  format_rules?: Evidence & { font?: string | null; margins?: string | null; page_size?: string | null;
    page_counting?: string | null };
  evaluation?: Evidence & { basis?: string | null; factors?: { name: string; importance?: string | null }[] };
  past_performance?: Evidence & { references?: string | null; recency?: string | null;
    relevancy?: string | null; prime_rule?: string | null; form?: string | null };
  pass_fail_rules?: { rule: string; source_ref?: string | null; quote?: string; verified: boolean }[];
  prohibited?: string[];
  items: RequirementItem[];
  // `older`: superseded versions set aside, each with the file that replaced it
  files?: { read: string[]; not_read: string[]; older?: string[]; from_summary: boolean; truncated: boolean;
    number_missing?: string; numbers_found?: string[] }; // typed number not in the attached files
  approved_by?: string | null;
  approved_at?: string | null;
  email?: SubmissionEmail | null;
}

export interface SubmissionEmail {
  to: string[];
  subject: string;
  body: string;
}

// ---- capability matrix ----------------------------------------------------------------------
export interface CapEvidence {
  kind: "contract" | "person" | "document";
  name: string;
  quote: string;
  claim: string;
  match: "same" | "related";
  verified: boolean;
  file?: string | null;
  web_url?: string | null;
}
export interface CapRequirement {
  id: string;
  text: string;
  source_ref?: string | null;
  quote: string;
  verified: boolean;
  score: number;
  model_score?: number | null;
  rationale: string;
  evidence: CapEvidence[];
  gap?: string | null;
  action?: string | null;
  partner?: string | null; // a subcontractor on this bid that covers the gap; the score is still the company's own
  partner_why?: string | null;
}
export interface CapabilityMatrix {
  status: "building" | "ready" | "failed" | null;
  error?: string | null;
  areas?: { name: string; requirements: CapRequirement[] }[];
  contacts?: { name: string; role?: string | null; email?: string | null; phone?: string | null; verified: boolean }[];
  stats?: { requirements: number; gaps: number; strong: number; average: number | null; library_files?: number; covered_by_partner?: number };
  file?: { title: string; edit_url?: string | null } | null;
  file_error?: string | null;
  built_at?: string;
  rubric: Record<string, string>;
}
// ---- whole bid package: the scorecard and what the company must supply ------------------------
export interface GradeCheck { check: string; ok: boolean | null; detail: string }
export interface PhaseGrade {
  phase: string;
  summary: {
    readiness: string;
    compliance: { passed: number; of: number; percent: number | null; failed_rules: string[] };
    score: {
      lines_checked: number; answered: number; thin: number; missing: number; percent: number | null;
      factors: { name: string; rating: "strong" | "adequate" | "weak"; why: string }[];
    };
    could_disqualify: number;
    unsupported_claims?: number;
  };
  documents: { document: string; checks: GradeCheck[] }[];
  judgement: {
    elements: { document: string; name: string; present: boolean; quote: string }[];
    points: { id: string; status: "answered" | "thin" | "missing"; quote: string; note: string }[];
    flags: { kind: "banned_content" | "attested_as_fact" | "promise_for_others" | "unsupported_claim"; document: string; quote: string; why: string; in_library?: string }[];
    fixes: string[];
  };
  note?: string;
}
/** A fact about the company with the library file and the exact words it came from. */
export interface PlanSource {
  text: string;
  file_id: string;
  quote: string;
  verified: boolean;
}
/**
 * The bid's solution: the one plan every document is written from. Rows carry `_i` (their place
 * in the saved plan) only while being edited, so the server can keep each row's own proof.
 */
export interface SolutionPlan {
  offer: string;
  themes: string[];
  areas: { name: string; approach: string }[];
  products: { name: string; does: string; fits: boolean; requirement: string; role: string; why_not: string; maturity: PlanMaturity; source?: PlanSource | null }[];
  innovations: { name: string; problem: string; how: string; different: string; government_sees: string; live_by: string; fallback: string; measure: string; maturity: PlanMaturity; source?: PlanSource | null }[];
  targets: { outcome: string; target: string; by_when: string; measured_by: string; basis: "solicitation" | "company" | "proposed"; reasoning: string }[];
  savings: { what: string; arithmetic: string; assumptions: string[] }[];
  schedule: string[];
  people: { role: string; name?: string | null; why: string; source?: PlanSource | null }[];
  references: { name: string; contract_number?: string | null; customer: string; value?: string | null; period?: string | null; rating?: string | null; why_relevant: string; facts: PlanSource[] }[];
  methods: { name: string; meaning: string; source: PlanSource }[];
  company_facts: PlanSource[];
  doubt: string;
  risks: string[];
  decisions: string[];
  never_say: string[];
}
export type PlanMaturity = "fielded" | "proposed" | "new";

export interface BidPackage {
  /** The solution, once settled: by a build, or on its own from the Solution tab. */
  plan?: SolutionPlan;
  plan_dropped?: string[]; // what was left out because the library did not prove it
  plan_status?: "building" | "ready" | "failed" | null; // a solution being settled on its own
  plan_stage?: string | null;
  plan_error?: string | null;
  plan_edited_at?: string | null;
  plan_built_at?: string | null; // when the current plan was settled
  rewritten?: number; // documents the last build wrote again (0 = it only checked them)
  plan_edited_by?: string | null;
  not_written?: string[]; // documents the last build could not write, by title
  status: "building" | "ready" | "failed" | null;
  stage?: string | null;
  error?: string | null;
  built_at?: string;
  written?: number;
  planned?: number;
  timings_seconds?: Record<string, number>;
  bid?: {
    summary?: string;
    phases?: { order: number; name: string; due?: string | null; due_now: boolean }[];
    scored_points?: { id: string; text: string; group?: string | null }[];
  };
  grades?: PhaseGrade[];
  clashes?: { what: string; first: string; first_quote: string; second: string; second_quote: string }[] | null;
  needs_input?: {
    decisions: string[];
    company_supplies: string[];
    restricted: string[];
    eligibility: string[];
    ai_rules: string;
    unproven_left_out: string[];
  };
}
/** A bid someone added themselves is already their decision to pursue it: no capture approval. */
export const addedByPerson = (o: Pick<Opportunity, "added_by" | "source">) => !!o.added_by || o.source === "manual";

const pkgUrl = (id: string) => `/api/opportunities/${id}/package`;
export async function fetchBidPackage(id: string): Promise<BidPackage> {
  const { data } = await apiClient.get(pkgUrl(id));
  return data;
}
/** Builds what changed and keeps the rest; `fresh` settles a new plan and rewrites every document. */
export async function buildBidPackage(id: string, fresh = false): Promise<BidPackage> {
  const { data } = await apiClient.post(`${pkgUrl(id)}/build`, null, { params: fresh ? { fresh: true } : undefined });
  return data;
}
/** Settles the solution without writing a document; `fresh` replaces one already settled. */
export async function buildSolution(id: string, fresh = false): Promise<BidPackage> {
  const { data } = await apiClient.post(`${pkgUrl(id)}/plan`, null, { params: fresh ? { fresh: true } : undefined });
  return data;
}
/** Saves changes to the solution. Only the parts sent change; rows keep their proof by `_i`. */
export async function saveSolution(id: string, plan: Record<string, unknown>): Promise<BidPackage> {
  const { data } = await apiClient.patch(`${pkgUrl(id)}/plan`, { plan });
  return data;
}

/** A mail from the signed-in person's own mailbox that belongs to a bid. */
export interface BidEmail {
  message_id: string;
  sender_email?: string | null;
  sender_name?: string | null;
  recipients?: string[];
  subject: string;
  snippet: string;
  received_at?: string | null;
  web_link?: string | null;
  reason: "number" | "thread" | "contact" | "subcontractor";
  sure: boolean;
  subcontractor_id?: string | null;
}
export interface BidEmails { emails: BidEmail[]; looking: boolean; looked_at?: string | null; note?: string | null; connected: boolean }
const mailUrl = (id: string) => `/api/opportunities/${id}/emails`;
export async function fetchBidEmails(id: string): Promise<BidEmails> {
  const { data } = await apiClient.get(mailUrl(id));
  return data;
}
export async function findBidEmails(id: string): Promise<BidEmails> {
  const { data } = await apiClient.post(`${mailUrl(id)}/find`);
  return data;
}
export async function removeBidEmail(id: string, messageId: string): Promise<void> {
  await apiClient.post(`${mailUrl(id)}/remove`, { message_id: messageId });
}
export async function keepBidEmail(id: string, messageId: string): Promise<void> {
  await apiClient.post(`${mailUrl(id)}/keep`, { message_id: messageId });
}

export type AgreementStatus = "not_started" | "sent" | "in_review" | "signed";
export interface SubRole { title: string; people: number }
/** A company teaming with us on a bid. Typed in by a person; nothing here is proven by the library. */
export interface Subcontractor {
  id: string;
  name: string;
  work: string;
  contact_name: string;
  contact_email: string;
  roles: SubRole[];
  agreement: AgreementStatus;
  notes: string;
  folder?: { id?: string; web_url?: string; name?: string } | null;
  folder_note?: string | null;
  created_at?: string;
  /** Their SAM.gov Unique Entity ID: what says which registered company this is. */
  uei?: string;
  /** Their SAM.gov registration, once it is known which company they are. */
  sam?: { legal_business_name?: string; uei?: string; cage_code?: string; registration_status?: string;
          business_types?: string[]; naics?: string[]; physical_address?: { city?: string; state?: string } } | null;
  /** Companies SAM.gov has under this name, for a person to pick the right one from. */
  sam_matches?: { uei: string; legal_business_name?: string; cage_code?: string; city?: string; state?: string }[];
  sam_note?: string | null;
  /** Prime contracts the government awarded them (USAspending). */
  awards?: { award_id?: string; agency?: string; sub_agency?: string; obligated?: number; start_date?: string; end_date?: string; description?: string; url?: string }[];
  /** What their own uploaded files say; every fact was checked against the file it names. */
  profile?: { summary?: string; facts: { kind: string; text: string; file: string; quote: string; verified: boolean }[] } | null;
  profile_dropped?: number;
  research?: "running" | "done" | "failed" | null;
  researched_at?: string | null;
  research_note?: string | null;
}
/** A file a person uploaded for a subcontractor. */
export interface SubDocument { item_id: string; name: string; size?: number; url?: string | null; chars?: number; read_note?: string | null }
export type SubcontractorInput = Partial<Pick<Subcontractor, "name" | "work" | "contact_name" | "contact_email" | "roles" | "agreement" | "notes" | "uei">>;
const subUrl = (id: string) => `/api/opportunities/${id}/subcontractors`;
export async function fetchSubcontractors(id: string): Promise<Subcontractor[]> {
  const { data } = await apiClient.get(subUrl(id));
  return data.subcontractors ?? [];
}
export async function addSubcontractor(id: string, body: SubcontractorInput): Promise<Subcontractor> {
  const { data } = await apiClient.post(subUrl(id), body);
  return data;
}
export async function editSubcontractor(id: string, subId: string, body: SubcontractorInput): Promise<Subcontractor> {
  const { data } = await apiClient.patch(`${subUrl(id)}/${subId}`, body);
  return data;
}
export async function removeSubcontractor(id: string, subId: string): Promise<void> {
  await apiClient.delete(`${subUrl(id)}/${subId}`);
}
export async function retrySubcontractorFolder(id: string, subId: string): Promise<Subcontractor> {
  const { data } = await apiClient.post(`${subUrl(id)}/${subId}/folder`);
  return data;
}
/** Puts the subcontractor's own documents in its folder in the company's storage, then reads them. */
export async function uploadSubcontractorDocs(id: string, subId: string, files: File[]): Promise<{ saved: string[]; refused: string[] }> {
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  const { data } = await apiClient.post(`${subUrl(id)}/${subId}/documents`, form);
  return data;
}
export async function fetchSubcontractorDocs(id: string, subId: string): Promise<SubDocument[]> {
  const { data } = await apiClient.get(`${subUrl(id)}/${subId}/documents`);
  return data.documents ?? [];
}
/** Looks the company up again and reads its files again. */
export async function researchSubcontractor(id: string, subId: string): Promise<Subcontractor> {
  const { data } = await apiClient.post(`${subUrl(id)}/${subId}/research`);
  return data;
}
/** The answer to "are you teaming with anyone on this bid?" when it is no (or, with false, takes it back). */
export async function answerTeam(id: string, solo: boolean): Promise<void> {
  await apiClient.post(`${subUrl(id)}/answer`, { solo });
}
export async function fetchSubcontractorFiles(id: string, subId: string): Promise<{ folder: Subcontractor["folder"]; files: SharePointFile[]; note?: string | null }> {
  const { data } = await apiClient.get(`${subUrl(id)}/${subId}/files`);
  return data;
}

const capUrl = (id: string) => `/api/opportunities/${id}/capability`;
export async function fetchCapability(id: string): Promise<CapabilityMatrix> {
  const { data } = await apiClient.get(capUrl(id));
  return data;
}
export async function buildCapability(id: string): Promise<CapabilityMatrix> {
  const { data } = await apiClient.post(`${capUrl(id)}/build`);
  return data;
}

// ---- market intelligence: who the company is up against on this bid ---------------------------
export interface MarketAward {
  key: string; award_id?: string | null; recipient?: string | null; obligated?: number | null;
  start_date?: string | null; end_date?: string | null; agency?: string | null; url?: string | null;
  description?: string | null; offers?: number | null; competition?: string | null;
  set_aside?: string | null; ceiling?: number | null; potential_end_date?: string | null;
}
export interface MarketPoint { text: string; url?: string | null; verified: boolean }
export interface MarketIntel {
  status: "building" | "ready" | "failed" | null;
  error?: string | null;
  summary?: string;
  /** found/likely carry the award record; none = new work; unknown = could not tell. */
  holder?: { status: "found" | "likely" | "none" | "unknown"; why: string; award?: MarketAward | null; ours?: boolean };
  competitors?: { name: string; awards: MarketAward[]; why: string; strength: string; weakness: string;
    url?: string | null; verified: boolean; holder: boolean }[];
  comparable?: MarketAward[];
  price?: { count: number; low: number; median: number; high: number } | null;
  customer?: MarketPoint[];
  win?: MarketPoint[];
  agency?: string | null;
  awards_looked_at?: number;
  note?: string | null;
  built_at?: string;
}
export async function fetchMarket(id: string): Promise<MarketIntel> {
  return (await apiClient.get(`/api/opportunities/${id}/market`)).data;
}
export async function buildMarket(id: string): Promise<MarketIntel> {
  return (await apiClient.post(`/api/opportunities/${id}/market/build`)).data;
}

const reqUrl = (id: string) => `/api/opportunities/${id}/requirements`;

export async function fetchRequirements(id: string): Promise<ProposalRequirements> {
  const { data } = await apiClient.get(reqUrl(id));
  return data;
}

/** What this person can do with the bid's files, and where they live. */
export interface BidAccess {
  can_download: boolean;
  /** May see the rate build-up, the price files and PriceIQ; everyone sees the total. */
  can_see_pricing?: boolean;
  sharepoint_connected: boolean; // true for either storage
  storage_name?: string | null; // "SharePoint" or "Google Drive"
  folder_url?: string | null;
}

export async function fetchBidAccess(id: string): Promise<BidAccess> {
  const { data } = await apiClient.get(`${reqUrl(id)}/access`);
  return data;
}

/** Add amendment files: they join the solicitation and the requirements are read again. */
export async function addAmendment(id: string, files: File[]): Promise<void> {
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  await apiClient.post(`${reqUrl(id)}/amendment`, form);
}

export async function readRequirements(id: string, onlyIfNew = false): Promise<void> {
  await apiClient.post(`${reqUrl(id)}/read`, null, { params: { only_if_new: onlyIfNew } });
}

export async function editRequirementItem(
  id: string, itemId: string, fields: Partial<Pick<RequirementItem, "title" | "detail" | "page_limit" | "done" | "note">>,
): Promise<ProposalRequirements> {
  const { data } = await apiClient.patch(`${reqUrl(id)}/items/${itemId}`, fields);
  return data;
}

export async function addRequirementItem(id: string, title: string): Promise<ProposalRequirements> {
  const { data } = await apiClient.post(`${reqUrl(id)}/items`, { title });
  return data;
}

export async function removeRequirementItem(id: string, itemId: string): Promise<ProposalRequirements> {
  const { data } = await apiClient.delete(`${reqUrl(id)}/items/${itemId}`);
  return data;
}

export async function attachRequirementFile(id: string, itemId: string, file: File): Promise<ProposalRequirements> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await apiClient.post(`${reqUrl(id)}/items/${itemId}/file`, form);
  return data;
}

export async function generatePackage(id: string): Promise<ProposalRequirements> {
  const { data } = await apiClient.post(`${reqUrl(id)}/generate`);
  return data;
}

/** Write or rewrite one document. `note` is what the person wants the writer to know (an answer
 *  from the contracting officer, a correction); it stays on the line for every later rewrite. */
// ---- the chat beside each drafted document ----
// step = something the writer did; thinking = why it chose something; ai = what it said.
export type WriterChatRole = "user" | "step" | "thinking" | "ai";
export interface WriterChatMessage {
  id: string;
  role: WriterChatRole;
  text: string;
  by?: string | null;
  at?: string | null;
}
export interface WriterChat {
  messages: WriterChatMessage[];
  gen_status?: RequirementItem["gen_status"];
  chat_status?: "answering" | "editing" | null;
  written: boolean;
}

/** One piece of the drafted document as it is in the bid folder now (read from the file). */
export interface PreviewSpan {
  text: string;
  flag: boolean; // a [NEEDS: …] / [CHECK: …] review marker
}
export type PreviewBlock =
  | { id: string; kind: "heading"; level: number; text: string; spans: PreviewSpan[]; editable: false }
  | { id: string; kind: "para" | "bullet"; text: string; spans: PreviewSpan[]; bold_lead: number; editable: boolean }
  | { id: string; kind: "table"; rows: PreviewSpan[][][]; editable: false };
export interface WriterPreview {
  blocks: PreviewBlock[];
  note?: string; // why nothing is shown (the file is a government PDF form)
  title: string | null;
  edit_url: string | null;
}

export async function getWriterPreview(id: string, itemId: string): Promise<WriterPreview> {
  const { data } = await apiClient.get(`${reqUrl(id)}/items/${itemId}/preview`);
  return data;
}

/** A paragraph picked in the preview: its block id and the words the person saw there. */
export interface PickedParagraph {
  block_id: string;
  text: string;
}

export async function getWriterChat(id: string, itemId: string): Promise<WriterChat> {
  const { data } = await apiClient.get(`${reqUrl(id)}/items/${itemId}/chat`);
  return data;
}

/** Send one message. The server decides: a question is answered (file untouched), a change
 *  rewrites the document. Before the first draft every message is an instruction. */
export async function sendWriterChat(
  id: string,
  itemId: string,
  message: string,
  target?: PickedParagraph | null,
): Promise<{ intent: "question" | "change" | "edit" }> {
  const { data } = await apiClient.post(`${reqUrl(id)}/items/${itemId}/chat`, target ? { message, target } : { message });
  return data;
}

export async function writeRequirementItem(id: string, itemId: string, note?: string): Promise<ProposalRequirements> {
  const { data } = await apiClient.post(`${reqUrl(id)}/items/${itemId}/write`, note ? { note } : {});
  return data;
}

/** All the bid's files as one zip, saved by the browser. */
export async function downloadPackage(id: string, name: string): Promise<void> {
  const res = await fetch(`${API_BASE}${reqUrl(id)}/package.zip`, { headers: authHeader() });
  if (!res.ok) throw new Error(`Download failed: ${res.status}`);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = `${name.replace(/[^\w.-]+/g, "_")}.zip`;
  a.click();
  URL.revokeObjectURL(url);
}

export async function writeSubmissionEmail(id: string): Promise<ProposalRequirements> {
  const { data } = await apiClient.post(`${reqUrl(id)}/email`);
  return data;
}

export async function fetchOutstanding(id: string): Promise<{ outstanding: string[] }> {
  const { data } = await apiClient.get(`${reqUrl(id)}/email/check`);
  return data;
}

export async function createPackageDraft(
  id: string, email: SubmissionEmail,
): Promise<{ created: boolean; web_link?: string | null; attachments: number; warning?: string | null }> {
  const { data } = await apiClient.post(`${reqUrl(id)}/email/outlook`, email);
  return data;
}

export async function approveRequirements(id: string): Promise<ProposalRequirements> {
  const { data } = await apiClient.post(`${reqUrl(id)}/approve`);
  return data;
}

// ---- library analysis (what's IN each SharePoint file) -------------------------------

export type LibraryCategory =
  | "active_contract"
  | "past_performance"
  | "cpars"
  | "resume"
  | "past_proposal"
  | "capture_plan"
  | "capability_statement"
  | "technical_approach"
  | "management_plan"
  | "pricing"
  | "certification"
  | "contract_legal"
  | "solicitation"
  | "other";

export type LibraryStatus = "pending" | "analysing" | "done" | "needs_review" | "failed" | "skipped";

/** Every fact sheet carries `evidence`: field -> the exact words it was read from. */
type Grounded = { evidence?: Record<string, string> };
export type LibraryContract = Grounded & {
  title?: string | null;
  customer?: string | null;
  agency?: string | null;
  contract_number?: string | null;
  role?: string | null;
  value_usd?: number | null;
  start_date?: string | null;
  end_date?: string | null;
  naics?: string | null;
  scope?: string | null;
  customer_poc?: string | null;
  rating?: string | null;
};
export type LibraryPerson = Grounded & {
  name?: string | null;
  current_role?: string | null;
  years_experience?: number | null;
  clearance?: string | null;
  certifications?: string[];
  education?: string | null;
  skills?: string[];
};
export type LibraryProposal = Grounded & {
  agency?: string | null;
  solicitation_number?: string | null;
  title?: string | null;
  volume?: string | null;
  submitted_date?: string | null;
  outcome?: string | null;
};
export type LibraryCertification = Grounded & {
  name?: string | null;
  issuer?: string | null;
  number?: string | null;
  expires?: string | null;
};
export type LibraryLegal = Grounded & {
  kind?: string | null;
  parties?: string[];
  effective_date?: string | null;
  expires?: string | null;
};

export interface LibraryDocument {
  item_id: string;
  source?: "upload"; // uploaded straight into Collecct; absent = from SharePoint
  // "output": inside a bid's folder. "subcontractor": inside a subcontractor's folder on a bid.
  // Both are listed here and never searched by the agents as the company's own proof.
  shelf?: "output" | "subcontractor" | null;
  subcontractor?: string | null; // whose file it is, on the subcontractor shelf
  name: string;
  path?: string | null;
  web_url?: string | null;
  ext?: string | null;
  size?: number | null;
  status: LibraryStatus;
  skip_reason?: string | null;
  error?: string | null;
  category?: LibraryCategory | null;
  confidence?: number | null;
  summary?: string | null;
  contracts?: LibraryContract[];
  people?: LibraryPerson[];
  proposal?: LibraryProposal | null;
  certifications?: LibraryCertification[];
  legal?: LibraryLegal | null;
  category_override?: LibraryCategory | null;
  corrected_by?: string | null;
  analysed_at?: string | null;
}

export interface LibraryCounts {
  status: Partial<Record<LibraryStatus, number>>;
  category: Partial<Record<LibraryCategory, number>>;
}

export async function fetchLibraryDocuments(): Promise<{ documents: LibraryDocument[]; counts: LibraryCounts }> {
  const { data } = await apiClient.get("/api/library/documents");
  return data;
}

export async function fixLibraryCategory(itemId: string, category: LibraryCategory): Promise<void> {
  await apiClient.post(`/api/library/documents/${encodeURIComponent(itemId)}/category`, { category });
}

/** `onProgress` gets the share of the whole upload sent so far, from 0 to 1. */
export async function uploadLibraryDocuments(files: File[], onProgress?: (share: number) => void): Promise<void> {
  const form = new FormData();
  for (const f of files) form.append("files", f);
  await apiClient.post("/api/library/upload", form, {
    onUploadProgress: (e) => e.total && onProgress?.(e.loaded / e.total),
  });
}

export async function deleteLibraryDocument(itemId: string): Promise<void> {
  await apiClient.delete(`/api/library/documents/${encodeURIComponent(itemId)}`);
}

export async function libraryDocumentUrl(itemId: string): Promise<string> {
  const { data } = await apiClient.get(`/api/library/documents/${encodeURIComponent(itemId)}/url`);
  return data.url;
}

export async function rerunLibraryAnalysis(): Promise<{ retried_failed: number }> {
  const { data } = await apiClient.post("/api/library/analyse");
  return data;
}

// ---- Composio / Outlook connection ----
export interface OutlookStatus {
  connected: boolean;
  status: string | null;
  connected_account_id: string | null;
}

export async function getOutlookStatus(): Promise<OutlookStatus> {
  const { data } = await apiClient.get("/api/composio/status?provider=outlook");
  return data;
}

// Start OAuth — returns the Microsoft consent URL to send the user to.
export async function connectOutlook(callbackUrl: string): Promise<{ auth_url: string }> {
  const { data } = await apiClient.post("/api/composio/connect", {
    provider: "outlook",
    callback_url: callbackUrl,
  });
  return data;
}

// Disconnect a connected account so the user can connect a different one.
export async function disconnectOutlook(connectedAccountId: string): Promise<void> {
  await apiClient.post("/api/composio/disconnect", { connected_account_id: connectedAccountId });
}

// Kick off the contacts download (called after the user returns from OAuth).
export async function syncOutlookContacts(): Promise<void> {
  await apiClient.post("/api/composio/outlook/sync-contacts");
}

// ---- Outlook contact review (pick which contacts to ingest) ----
export interface ContactCandidate {
  email: string;
  name?: string | null;
  company?: string | null;
  title?: string | null;
  count?: number;
  last_seen?: string | null;
  domain?: string;
  external?: boolean;
  category: "work" | "personal";
}
export interface ContactPreview {
  contacts: ContactCandidate[];
  count: number;
  work: number;
  personal: number;
}

// Fetch the candidate contacts (classified work/personal) WITHOUT graphing them —
// powers the review dialog. Synchronous on the backend; can take a few seconds.
export async function previewOutlookContacts(): Promise<ContactPreview> {
  const { data } = await apiClient.get("/api/composio/outlook/contacts/preview");
  return data;
}

// Enrich + graph ONLY the contacts the user ticked in the review dialog.
export async function ingestOutlookContacts(
  contacts: ContactCandidate[],
): Promise<{ selected: number; task_id: string }> {
  const { data } = await apiClient.post("/api/composio/outlook/contacts/ingest", { contacts });
  return data;
}

// ---- Composio / SharePoint connection (mirrors Outlook; provider-generic backend) ----
export async function getConnStatus(provider: string): Promise<OutlookStatus> {
  const { data } = await apiClient.get(`/api/composio/status?provider=${provider}`);
  return data;
}

export async function getSharePointStatus(): Promise<OutlookStatus> {
  return getConnStatus("sharepoint");
}

// SharePoint is TWO chained Composio connections under one "Connect Library" click:
// Graph (structure/ACL/write) first, then REST (exact site-group member emails — Graph
// can't resolve those). connectSharePoint starts stage 1; connectSharePointRest starts
// stage 2 once stage 1 is ACTIVE (see the oauth-callback page, which drives the chain).
export async function connectSharePoint(callbackUrl: string): Promise<{ auth_url: string }> {
  const { data } = await apiClient.post("/api/composio/connect", {
    provider: "sharepoint",
    callback_url: callbackUrl,
  });
  return data;
}

export async function connectSharePointRest(callbackUrl: string): Promise<{ auth_url: string }> {
  const { data } = await apiClient.post("/api/composio/connect", {
    provider: "sharepoint_rest",
    callback_url: callbackUrl,
  });
  return data;
}

// Google Drive is one connection, so it needs no chain and disconnects through the plain
// endpoint, which also clears the library it produced.
export async function connectGoogleDrive(callbackUrl: string): Promise<{ auth_url: string }> {
  const { data } = await apiClient.post("/api/composio/connect", {
    provider: "googledrive",
    callback_url: callbackUrl,
  });
  return data;
}

// Disconnects BOTH SharePoint connections (Graph + REST) in one action. `failed` lists any
// stage whose delete call itself errored (still connected) — the caller should surface that
// rather than assuming full success.
export async function disconnectSharePoint(): Promise<{
  disconnected: string[];
  failed: string[];
  library_cleared: boolean;
}> {
  const { data } = await apiClient.post("/api/composio/sharepoint/disconnect");
  return data;
}

// Kick off the SharePoint structure crawl (called after the user returns from OAuth).
export async function syncSharePointStructure(): Promise<void> {
  await apiClient.post("/api/composio/sharepoint/sync-structure");
}

// ---- SharePoint folder picker (which folders to actually ingest) ----
// Ingestion is opt-OUT: `excluded_paths` is the org's saved exclusion list — everything
// NOT in it is ingested. A cheap shallow browse (sites -> libraries -> top-level folders,
// no ACL) powers the checkbox tree; the real crawl (syncSharePointStructure) applies it.
export interface SPBrowseNode {
  id: string;
  type: "site" | "library" | "folder" | "file";
  name: string;
  path: string;
  parent_id: string | null;
}
export interface SPBrowseResponse {
  nodes: SPBrowseNode[];
  excluded_paths: string[];
  // Google Drive only: "Shared with me" is opt-IN — `shared_root` is its path, `shared_paths`
  // the items ticked under it. Everything else stays opt-out.
  shared_paths?: string[];
  shared_root?: string | null;
}

export async function browseSharePointFolders(): Promise<SPBrowseResponse> {
  const { data } = await apiClient.get("/api/composio/sharepoint/browse-folders");
  return data;
}

export async function saveSharePointExcludedFolders(
  excludedPaths: string[],
  sharedPaths?: string[],
): Promise<void> {
  await apiClient.post("/api/composio/sharepoint/excluded-folders", {
    excluded_paths: excludedPaths,
    ...(sharedPaths ? { shared_paths: sharedPaths } : {}),
  });
}

export async function runAnalyst(): Promise<void> {
  await apiClient.post("/api/opportunities/analyze/run");
}

// Analyze only the opportunities the user hand-picked from the SAM.gov pull.
export async function analyzeSelected(ids: string[]): Promise<{ started: number }> {
  const { data } = await apiClient.post("/api/opportunities/analyze/selected", { ids });
  return data;
}

// Human override of the Analyst verdict — flip Bid / Watch / No-Bid.
export async function setDecision(id: string, decision: BidDecision): Promise<void> {
  await apiClient.post(`/api/opportunities/${id}/decision`, { decision });
}

// Assign an opportunity to members (by user id). Admin only. Empty list = unassign.
export async function assignOpportunity(id: string, userIds: string[]): Promise<void> {
  await apiClient.post(`/api/opportunities/${id}/assign`, { user_ids: userIds });
}

// Replace an opportunity's contact list (manual add/remove from the Contacts tab). The UI
// sends the whole list it wants to keep, so add and remove are the same call. Returns the
// stored list echoed back by the server.
export async function updateOpportunityContacts(
  id: string,
  contacts: RecommendedContact[],
): Promise<RecommendedContact[]> {
  const { data } = await apiClient.put(`/api/opportunities/${id}/contacts`, { contacts });
  return data.recommended_contacts ?? contacts;
}

// Mint a FRESH presigned URL for a generated document (the stored one expires).
export async function getDocUrl(documentId: string): Promise<string> {
  const { data } = await apiClient.get(`/api/documents/${documentId}/url`);
  return data.url;
}

// ---- Today (the daily action plan) ----
// The Pipeline shows records; this shows the VERB. One row per thing a human owes a pursuit,
// scheduled backwards from its response deadline — so a bid closing in three days puts its
// whole remaining chain on today, and one closing in a month contributes only its first step.
// See docs/daily-action-plan.md.
export type ActionKind =
  | "analyze"
  | "decide"
  | "approve_capture"
  | "retry_capture"
  | "call"
  | "review_docs"
  // The proposal, in the order the bid page shows it.
  | "read_solicitation"
  | "write_documents"
  | "fix_review"
  | "price_bid"
  | "submit"
  // GSA quote flow (Organisation settings → Task flow): ticked off in order.
  | "check_requirements"
  | "get_pricing"
  | "write_quote"
  | "final_check"
  | "reply_mail"
  // Relationship engine — not tied to a pursuit. `ref_id` is the RelationshipNudge id.
  | "relationship_touch"
  | "relationship_personal"
  // Contracts (post-award) — not tied to a pursuit. `ref_id` / `contract_id` is the contract.
  | "deliverable_due"
  | "contract_ending"
  // Upcoming — a contract being pursued before its RFP. `ref_id` is that contract's key.
  | "pursuit_step"
  | "pursuit_notice";
export type ActionUrgency = "critical" | "high" | "normal";

export interface ActionItem {
  id: string;
  kind: ActionKind;
  title: string; // imperative, rendered server-side: "Call Donna Scandaliato at U.S. COAST GUARD"
  reason: string; // why this, why now
  due_on: string; // YYYY-MM-DD (UTC)
  hard_deadline?: string | null; // the pursuit's response deadline
  // Days to that deadline, computed server-side against the SAME UTC day the planner
  // scheduled against. Not derived in the browser: a rep whose local date has rolled over
  // would otherwise see "Overdue" on a card whose own reason line says "closes today".
  closes_in_days?: number | null;
  urgency: ActionUrgency;
  infeasible?: boolean; // not enough runway left — leads with Dismiss, not Done
  opportunity_id?: string | null;
  contact_email?: string | null;
  ref_id?: string | null; // mail-triage card id for `reply_mail`; the contract for contract kinds
  contract_id?: string | null;
  // Folded on server-side so a card renders without a second fetch.
  opportunity_title?: string | null;
  agency?: string | null; // shortened for a headline; `agency_full` keeps the breadcrumb
  agency_full?: string | null;
  solicitation_number?: string | null;
  priority_score?: number | null;
  bid_decision?: BidDecision | null;
  risk_level?: RiskLevel | null;
  link?: string | null;
}

export interface TodayPlan {
  date: string; // the UTC day the buckets were computed against
  scope: "mine" | "org";
  overdue: ActionItem[];
  today: ActionItem[];
  upcoming: { day: string; count: number }[]; // collapsed on purpose — counts, not cards
  counts: { overdue: number; today: number; upcoming: number; critical: number };
}

export async function fetchTodayPlan(scope: "mine" | "org" = "mine"): Promise<TodayPlan> {
  const { data } = await apiClient.get("/api/actions/today", { params: { scope } });
  return data;
}

/** Tick it off / push it to a later day / decide not to do it. */
export async function closeAction(
  actionId: string,
  outcome: "done" | "dismiss",
): Promise<void> {
  await apiClient.post(`/api/actions/${actionId}/${outcome}`);
}

export async function snoozeAction(actionId: string, days: number): Promise<void> {
  await apiClient.post(`/api/actions/${actionId}/snooze`, { days });
}

/** Rebuild the plan now rather than waiting for the daily run. */
export async function replanActions(): Promise<void> {
  await apiClient.post("/api/actions/replan");
}

// ---- Call plan (consolidated BD call sheet across the pipeline) ----
export interface CallPlanItem {
  // null for a pursuit that reached capture but has no Analyst call row — it still appears
  // (and preps calls), it just has nothing to mark Done/Dismiss.
  call_id: string | null;
  captured?: boolean;
  opportunity_id: string;
  opportunity_title?: string;
  agency?: string;
  priority_score?: number;
  bid_decision?: BidDecision;
  response_deadline?: string;
  poc_name?: string;
  poc_email?: string;
  name?: string;
  talking_point?: string;
  status: string; // "Planned" | "Done" | "Dismissed"
  created_at?: string;
  contacts?: CallContact[]; // everyone worth calling — the dialog's per-person tabs
}

export async function fetchCallPlan(): Promise<CallPlanItem[]> {
  const { data } = await apiClient.get("/api/calls/plan");
  return data.calls ?? [];
}

export async function setCallStatus(callId: string, status: string): Promise<void> {
  await apiClient.post(`/api/calls/${callId}/status`, { status });
}

// ---- Per-contact call briefs ("how do I talk to THIS person?") ----
// The Call Plan dialog has one tab per contact on a pursuit; each tab is its own brief, run
// on demand when the rep opens it. Every brief is grounded in that contact's WHOLE ORG — the
// agent reads every thread in the rep's mailbox with anyone at their email domain.
export interface CallContact {
  name?: string | null;
  email: string;
  title?: string | null;
  company?: string | null;
  source?: string; // "poc" | "recommended" | "manual"
}
// No contact name/email here — the caller already knows who the brief is for (the tab they
// clicked), and the stored doc carries `contact_email`.
export interface CallBriefBody {
  org_name: string;
  summary: string;
  relationship?: string | null;
  org_context?: string | null;
  approach: string; // THE line: how to talk to this person
  talking_points: string[];
  open_threads: string[];
  suggested_ask: string;
}
export interface CallBriefDoc {
  opportunity_id: string;
  contact_email: string;
  org_domain: string;
  brief: CallBriefBody;
  mail_count?: number;
  refreshed_at?: string;
}
export interface CallBriefsResponse {
  opportunity_id: string;
  briefs: CallBriefDoc[];
  pending: string[]; // contact emails currently being prepared in the background
}

// Kick off the brief for ONE contact (runs in the background). `queued` is false when one is
// already being prepared — either way a brief is on its way.
export async function prepCall(
  opportunityId: string,
  contactEmail: string,
): Promise<{ opportunity_id: string; contact_email: string; queued: boolean; pending: boolean }> {
  const { data } = await apiClient.post("/api/calls/brief", {
    opportunity_id: opportunityId,
    contact_email: contactEmail,
  });
  return data;
}

// Every contact-brief for one pursuit + which are still being prepared — one payload for the
// whole dialog, so the tabs don't each poll separately.
export async function fetchCallBriefs(opportunityId: string): Promise<CallBriefsResponse> {
  const { data } = await apiClient.get(
    `/api/calls/brief/${encodeURIComponent(opportunityId)}`,
  );
  return data;
}

// ---- Outreach collision ("someone's already talking to this contact") ----
export interface CollisionItem {
  employee_email: string;
  action: string; // "drafted" | "sent"
  opportunity_title?: string | null;
  created_at?: string;
}

// For each contact email, which OTHER teammates have drafted/sent to them.
export async function fetchCollisions(
  emails: string[],
): Promise<Record<string, CollisionItem[]>> {
  if (emails.length === 0) return {};
  const { data } = await apiClient.post("/api/mail/collisions", { emails });
  return data.collisions ?? {};
}

// Approve ONE opportunity for capture — immediately runs the capture agents on it.
export async function approveCapture(id: string): Promise<void> {
  await apiClient.post(`/api/opportunities/${id}/approve-capture`);
}

// Run the Mail Agent over an opportunity's recommended contacts (one draft each).
export async function runOutreach(id: string): Promise<void> {
  await apiClient.post(`/api/opportunities/${id}/outreach`);
}

// Regenerate the outreach draft for ONE contact (by email) on an opportunity.
export async function runOutreachOne(id: string, email: string): Promise<void> {
  await apiClient.post(`/api/opportunities/${id}/outreach/one`, { email });
}

// Send ONE drafted email via Outlook — the human-approved 'Send' click.
export async function sendMail(draft: OutreachDraft): Promise<void> {
  try {
    await apiClient.post("/api/mail/send", draft);
  } catch (e: any) {
    throw new Error(e?.response?.data?.detail || `Send failed: ${e?.response?.status ?? ""}`);
  }
}

/** True while the price agent is putting the price in the government's file (a run older than 20 minutes died). */
export const isPlacing = (p?: { placing_at?: string | null } | null): boolean =>
  !!p?.placing_at && Date.now() - new Date(p.placing_at).getTime() < 20 * 60 * 1000;
