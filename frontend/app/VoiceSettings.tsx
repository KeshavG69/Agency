"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient from "@/lib/api/client";

/**
 * "How we write" (Parth, 2026-12-08): the company's own voice, learned from proposals it wrote
 * (backend agent/voice_profile.py), shown in plain words with the quotes it was learned from, plus
 * the admin's own notes, which win over what was learned. The writers use both.
 */
interface Trait {
  trait: string;
  examples: string[];
}
interface Voice {
  profile: {
    summary: string;
    self_reference?: string;
    traits: Trait[];
    terms?: string[];
    avoid?: string[];
  } | null;
  samples: { item_id: string; name: string; category: string }[];
  built_at: string | null;
  notes: string;
  min_samples: number;
}

const getVoice = async (): Promise<Voice> => (await apiClient.get("/api/organizations/me/voice")).data;

function errText(e: unknown, fallback: string): string {
  const r = (e as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
  const d = r?.data?.detail;
  return r?.status && r.status < 500 && typeof d === "string" ? d : fallback;
}

export default function VoiceSettings({ isAdmin }: { isAdmin: boolean }) {
  const qc = useQueryClient();
  const voice = useQuery({ queryKey: ["org-voice"], queryFn: getVoice });
  const [notes, setNotes] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);

  const rebuild = useMutation({
    mutationFn: async () => (await apiClient.post("/api/organizations/me/voice/rebuild")).data as Voice,
    onSuccess: (v) => {
      qc.setQueryData(["org-voice"], v);
      setMsg("Learned again from your documents.");
    },
    onError: (e) => setMsg(errText(e, "Couldn't learn your voice just now. Try again in a minute.")),
  });
  const saveNotes = useMutation({
    mutationFn: async (text: string) => apiClient.patch("/api/organizations/me", { voice_notes: text }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["org-voice"] });
      setNotes(null);
      setMsg("Saved. The writers use it from the next draft.");
    },
    onError: (e) => setMsg(errText(e, "Couldn't save your notes.")),
  });

  const v = voice.data;
  const p = v?.profile;
  const traits = p?.traits ?? [];
  const text = notes ?? v?.notes ?? "";

  return (
    <>
      <div className="sec-title">How we write</div>
      <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div style={{ fontSize: 12.5, color: "var(--muted)", lineHeight: 1.55 }}>
          The writers sound like your company, learned from proposals and write-ups it wrote itself in
          the Library (never from drafts Collecct wrote). This is style only: facts still come from
          your documents and are checked.
        </div>

        {voice.isPending ? (
          <div style={{ fontSize: 13, color: "var(--muted)" }}>
            <span className="spin" /> Loading…
          </div>
        ) : voice.isError ? (
          <div className="mail-err">Couldn&apos;t load this. Refresh the page to try again.</div>
        ) : !p ? (
          <div style={{ fontSize: 13, color: "var(--muted)" }}>
            Not learned yet. It is learned the first time a document is written, once the Library holds at
            least {v?.min_samples ?? 2} proposals or technical write-ups your company wrote.
          </div>
        ) : (
          <div className="voice-card">
            <div style={{ fontSize: 13.5, lineHeight: 1.55, color: "var(--ink)" }}>{p.summary}</div>
            {p.self_reference && (
              <div style={{ fontSize: 12.5, color: "var(--muted)", marginTop: 6 }}>{p.self_reference}</div>
            )}
            <ul style={{ margin: "10px 0 0", paddingLeft: 18, display: "flex", flexDirection: "column", gap: 8 }}>
              {(showAll ? traits : traits.slice(0, 5)).map((t, i) => (
                <li key={i} style={{ fontSize: 13, lineHeight: 1.5 }}>
                  {t.trait}
                  {t.examples[0] && (
                    <div style={{ fontSize: 12, color: "var(--muted)", fontStyle: "italic", marginTop: 2 }}>
                      &ldquo;{t.examples[0]}&rdquo;
                    </div>
                  )}
                </li>
              ))}
            </ul>
            {traits.length > 5 && (
              <button className="sel-link" style={{ marginTop: 6 }} onClick={() => setShowAll((s) => !s)}>
                {showAll ? "Show less" : `Show all ${traits.length}`}
              </button>
            )}
            {!!p.terms?.length && (
              <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 10 }}>
                <b style={{ fontWeight: 600 }}>Its own terms:</b> {p.terms.slice(0, 14).join(", ")}
              </div>
            )}
            <div style={{ fontSize: 11.5, color: "var(--faint)", marginTop: 10 }}>
              Learned from {v?.samples.length} of your documents
              {v?.built_at ? ` · ${new Date(v.built_at).toLocaleDateString()}` : ""}:{" "}
              {v?.samples.slice(0, 6).map((s) => s.name).join(", ")}
              {(v?.samples.length ?? 0) > 6 ? "…" : ""}
            </div>
          </div>
        )}

        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <label style={{ fontSize: 12, fontWeight: 600, color: "var(--muted)" }}>
            In your own words · this wins over what was learned
          </label>
          <textarea
            className="search"
            rows={3}
            maxLength={4000}
            value={text}
            disabled={!isAdmin}
            onChange={(e) => {
              setNotes(e.target.value);
              setMsg(null);
            }}
            placeholder={'e.g. Call us "Team Nexagen". Open every RFI answer with "Nexagen Response:". Never say "leverage".'}
            style={{ resize: "vertical", minHeight: 70, padding: "8px 10px", lineHeight: 1.5 }}
          />
        </div>
        {isAdmin && (
          <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
            <button
              className="btn primary"
              disabled={notes === null || saveNotes.isPending}
              onClick={() => saveNotes.mutate(text)}
            >
              {saveNotes.isPending ? "Saving…" : "Save notes"}
            </button>
            <button className="btn ghost" disabled={rebuild.isPending} onClick={() => rebuild.mutate()}>
              {rebuild.isPending ? (
                <>
                  <span className="spin" /> Learning…
                </>
              ) : p ? (
                "Learn again"
              ) : (
                "Learn it now"
              )}
            </button>
            {msg && <span style={{ fontSize: 13, color: "var(--muted)" }}>{msg}</span>}
          </div>
        )}
      </div>
    </>
  );
}
