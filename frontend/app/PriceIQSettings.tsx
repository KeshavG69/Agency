"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient from "@/lib/api/client";
import { priceiqQuery, type PriceIQConnection } from "@/lib/priceiq";

/**
 * Connect this organisation's own PriceIQ account, so pricing lines on a bid can be priced
 * there. An admin pastes a key made in PriceIQ's settings. The key is checked with PriceIQ,
 * kept encrypted on the server, and never shown again here.
 */
function errText(e: unknown, fallback: string): string {
  const r = (e as { response?: { status?: number; data?: { detail?: unknown } } })?.response;
  const d = r?.data?.detail;
  return r?.status && r.status < 500 && typeof d === "string" ? d : fallback;
}

export default function PriceIQSettings({ isAdmin }: { isAdmin: boolean }) {
  const qc = useQueryClient();
  const q = useQuery(priceiqQuery());
  const [key, setKey] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const set = (c: PriceIQConnection) => qc.setQueryData(priceiqQuery().queryKey, c);

  const connect = useMutation({
    mutationFn: async () => (await apiClient.put("/api/organizations/me/priceiq", { api_key: key.trim() })).data as PriceIQConnection,
    onSuccess: (c) => {
      set(c);
      setKey("");
      setMsg(null);
    },
    onError: (e) => setMsg(errText(e, "Couldn't connect PriceIQ. Try again.")),
  });
  const disconnect = useMutation({
    mutationFn: async () => (await apiClient.delete("/api/organizations/me/priceiq")).data as PriceIQConnection,
    onSuccess: (c) => {
      set(c);
      setMsg(null);
    },
    onError: (e) => setMsg(errText(e, "Couldn't disconnect PriceIQ. Try again.")),
  });

  const c = q.data;
  return (
    <div className="org-section">
      <div className="sec-title">PriceIQ pricing</div>
      {q.isLoading ? (
        <p className="req-muted">Loading…</p>
      ) : !c ? (
        <div className="mail-err">Couldn&apos;t load this. Refresh the page to try again.</div>
      ) : !c.available ? (
        <p className="req-muted">PriceIQ isn&apos;t set up on this server yet.</p>
      ) : c.connected ? (
        <div className="voice-card">
          <p>
            Connected to <b>{c.organization_name || "your PriceIQ organisation"}</b>
            {c.email ? ` as ${c.email}` : ""}. Key <code>{c.hint}</code>.
          </p>
          <p className="req-muted">
            Pricing lines on a bid can now be priced with PriceIQ. Each pricing is billed to that PriceIQ
            organisation, and Collecct asks before it starts one.
          </p>
          {isAdmin && (
            <button
              className="mini-btn"
              disabled={disconnect.isPending}
              onClick={() => {
                if (window.confirm("Disconnect PriceIQ? Bids already priced keep their price and workbook.")) disconnect.mutate();
              }}
            >
              {disconnect.isPending ? "Disconnecting…" : "Disconnect"}
            </button>
          )}
        </div>
      ) : isAdmin ? (
        <div className="voice-card">
          {c.reconnect && (
            <p className="req-warn">
              PriceIQ was connected{c.organization_name ? ` to ${c.organization_name}` : ""}, but the saved key can no
              longer be used here. Create a key in PriceIQ and paste it again.
            </p>
          )}
          <p className="req-muted">
            Price bids with your own PriceIQ account. In PriceIQ, open Settings, create an API key, and paste it
            here. It is checked with PriceIQ, stored encrypted, and not shown again.
          </p>
          <form
            className="req-add"
            onSubmit={(e) => {
              e.preventDefault();
              if (key.trim()) connect.mutate();
            }}
          >
            <input
              type="password"
              autoComplete="off"
              placeholder="piq_…"
              aria-label="PriceIQ API key"
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
            <button className="btn primary" disabled={connect.isPending || !key.trim()}>
              {connect.isPending ? "Checking…" : "Connect PriceIQ"}
            </button>
          </form>
        </div>
      ) : (
        <p className="req-muted">Not connected. An admin of your organisation can connect PriceIQ here.</p>
      )}
      {msg && <div className="mail-err">{msg}</div>}
    </div>
  );
}
