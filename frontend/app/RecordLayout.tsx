"use client";

import { Fragment, type ReactNode } from "react";

export type RecordSection<K extends string = string> = {
  key: K;
  label: string;
  /** Small badge after the label: a count, or progress like "7/11". Hidden when empty. */
  count?: number | string;
  /** Starts a new group in the side list: a small heading drawn above this item. */
  heading?: string;
};

/**
 * The one layout every record page uses (an opportunity today, a contract next):
 *
 *   header (title, sub-line, headline figure)
 *   ┌ sections ┬ the section's content ┬ quick facts ┐
 *   footer (the record's main action), optional
 *
 * Section nav on the left instead of tabs across the top, so a record with many sections
 * still reads as a list. The right rail holds the facts you want in view whatever section
 * you're on (verdict, dates, the SharePoint folder), so they're never a scroll away.
 *
 * Narrow containers (the half-width sheet, a laptop split) fold to one column: sections
 * become a scrollable strip, the rail sits above the content. That's a container query
 * on `.record`, not a media query, because the sheet's width — not the window's — decides.
 */
export default function RecordLayout<K extends string>({
  header,
  sections,
  active,
  onSelect,
  rail,
  footer,
  children,
}: {
  header: ReactNode;
  sections: RecordSection<K>[];
  active: K;
  onSelect: (k: K) => void;
  rail?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="record">
      {header}
      <div className={`record-grid ${rail ? "" : "no-rail"}`}>
        <nav className="record-nav" aria-label="Sections">
          {sections.map((s) => (
            <Fragment key={s.key}>
              {s.heading && <div className="rn-head">{s.heading}</div>}
              <button
                className={`rn-item ${active === s.key ? "on" : ""}`}
                aria-current={active === s.key ? "true" : undefined}
                onClick={() => onSelect(s.key)}
              >
                <span className="rn-label">{s.label}</span>
                {s.count ? <span className="rn-count">{s.count}</span> : null}
              </button>
            </Fragment>
          ))}
        </nav>
        {/* Keyed on the section so the content's scroll resets and the fade replays. */}
        <div className="record-main" key={active}>
          {children}
        </div>
        {rail && <aside className="record-rail">{rail}</aside>}
      </div>
      {footer}
    </div>
  );
}

/** A titled block in the right rail. */
export function RailCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rail-card">
      <div className="rc-title">{title}</div>
      {children}
    </section>
  );
}

/** One label / value line inside a RailCard. Renders nothing for an empty value. */
export function RailRow({
  label,
  value,
  mono,
  tone,
}: {
  label: string;
  value?: ReactNode;
  mono?: boolean;
  tone?: "danger" | "warn" | "muted";
}) {
  if (value == null || value === "" || value === "—") return null;
  return (
    <div className="rc-row">
      <span className="rc-k">{label}</span>
      <span className={`rc-v ${mono ? "mono" : ""} ${tone ? `tone-${tone}` : ""}`}>{value}</span>
    </div>
  );
}
