"use client";

import { useCallback, useEffect } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { answerTeam, type Opportunity } from "@/lib/data";
import { queryKeys, subcontractorsQuery } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";
import { useUiStore } from "@/lib/stores/uiStore";

/**
 * "Are you teaming with anyone on this bid?" is asked once per bid, before the solution is built
 * or a document is written, because both name who does the work. Nobody should learn that
 * subcontractors exist after the documents are written and have to be written again.
 *
 * A bid has answered when it has a subcontractor, or when a person said it has none.
 */
export function useTeam(opp: Opportunity) {
  const subs = useQuery(subcontractorsQuery(opp.id)).data;
  const said = useUiStore((s) => s.teamSolo[opp.id]);
  const count = subs?.length ?? 0;
  const solo = count === 0 && (said ?? opp.team_solo) === true;
  return { count, loaded: subs !== undefined, answered: count > 0 || solo, solo };
}

/** Wraps whatever starts the solution or the writing: asks the question first if nobody has answered it. */
export function useTeamGate(opp: Opportunity) {
  const { answered, loaded } = useTeam(opp);
  const ask = useUiStore((s) => s.setTeamAsk);
  return useCallback(
    (then: () => void) => {
      // Not loaded yet counts as not answered: asking once too often beats never asking.
      if (loaded && answered) then();
      else ask({ oppId: opp.id, then });
    },
    [answered, loaded, ask, opp.id],
  );
}

export function useAnswerSolo(opp: Opportunity) {
  const qc = useQueryClient();
  const toast = useToastStore((s) => s.push);
  const remember = useUiStore((s) => s.setTeamSolo);
  return useMutation({
    mutationFn: (solo: boolean) => answerTeam(opp.id, solo),
    onSuccess: (_d, solo) => {
      remember(opp.id, solo);
      qc.setQueryData(queryKeys.opportunity(opp.id), (o: Opportunity | undefined) => (o ? { ...o, team_solo: solo } : o));
      qc.invalidateQueries({ queryKey: queryKeys.opportunity(opp.id) });
    },
    onError: () => toast("Couldn't save that just now. Try again."),
  });
}

/** The dialog. Mounted once on the bid page; opens when something gated asks. */
export default function TeamQuestion({ opp, onAdd }: { opp: Opportunity; onAdd: () => void }) {
  const ask = useUiStore((s) => s.teamAsk);
  const close = useUiStore((s) => s.setTeamAsk);
  const solo = useAnswerSolo(opp);
  const open = ask?.oppId === opp.id;

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, close]);

  if (!open || !ask) return null;
  // On the page itself, not inside the bid's panel: the panel is an animated box, and a dialog
  // drawn inside one dims only that box.
  return createPortal(
    <div className="preview-overlay" onClick={() => close(null)}>
      <div className="assign-modal" role="dialog" aria-modal="true" aria-label="Are you teaming with anyone on this bid?" onClick={(e) => e.stopPropagation()}>
        <div className="am-head">
          <div style={{ minWidth: 0 }}>
            <div className="am-title">Are you teaming with anyone on this bid?</div>
            <div className="am-sub">Asked once, before anything is written</div>
          </div>
          <button className="preview-btn" onClick={() => close(null)} aria-label="Close">✕</button>
        </div>
        <div className="am-body">
          <div className="am-hint">
            The solution and every document say who does the work. If other companies are working with you, add them
            now, so the documents and the price name them from the start. Adding one later means writing the documents
            again.
          </div>
        </div>
        <div className="am-foot">
          <button
            className="btn"
            disabled={solo.isPending}
            onClick={() =>
              solo.mutate(true, {
                onSuccess: () => {
                  const then = ask.then;
                  close(null);
                  then();
                },
              })
            }
          >
            {solo.isPending ? "Saving…" : "No, just us"}
          </button>
          <button
            className="btn primary"
            autoFocus
            onClick={() => {
              close(null);
              onAdd();
            }}
          >
            Yes, add subcontractors
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
