/**
 * The one sentence shown wherever a person can add a file. Collecct is not approved to hold
 * Controlled Unclassified Information, so such a file must not be uploaded here (Rajesh,
 * 2026-12-31). A reminder only: nothing is scanned or blocked.
 */
export default function CuiNote({ also }: { also?: string }) {
  return (
    <p className="cui-note" role="note">
      <b>Do not upload CUI.</b> Collecct is not approved for Controlled Unclassified Information. Keep CUI, classified
      and export-controlled files out{also ? `, ${also}` : ""}.
    </p>
  );
}
