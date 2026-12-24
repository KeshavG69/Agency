/**
 * The Collecct mark and wordmark.
 *
 * The mark is a letter C drawn as a horseshoe magnet: its two ends are the green poles, and
 * a point is being drawn into the gap. Collecct pulls the right opportunities, contacts and
 * documents to you; the logo says so without a caption. The body takes the text colour, so
 * the mark works on any surface in either theme; only the poles are green.
 */
export function LogoMark({ size = 24, title }: { size?: number; title?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      width={size}
      height={size}
      role={title ? "img" : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
      className="logo-mark"
      fill="none"
    >
      <path d="M20.69 7.17A10 10 0 1 0 20.69 24.83" stroke="currentColor" strokeWidth="6" />
      <path d="M20.69 7.17A10 10 0 0 1 23.66 9.57" stroke="var(--bid-ink, #0b7a5b)" strokeWidth="6" />
      <path d="M20.69 24.83A10 10 0 0 0 23.66 22.43" stroke="var(--bid-ink, #0b7a5b)" strokeWidth="6" />
      <circle cx="29.4" cy="16" r="2.1" fill="currentColor" />
    </svg>
  );
}

export default function Logo({ size = 24, wordmark = true }: { size?: number; wordmark?: boolean }) {
  return (
    <span className="logo" aria-label="Collecct" role="img">
      <LogoMark size={size} />
      {wordmark && (
        <span className="logo-word" aria-hidden="true" style={{ fontSize: Math.round(size * 0.8) }}>
          Collecct
        </span>
      )}
    </span>
  );
}
