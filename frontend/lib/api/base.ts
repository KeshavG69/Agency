// Where the backend is. NEXT_PUBLIC_API_BASE is baked in at build; a host that builds without it
// (or bakes the laptop default from .env.example) would otherwise send every visitor's requests
// to http://localhost:8000 on their own machine. So: a laptop address only counts when the page
// itself is open on a laptop; anywhere else the backend is the page's own address (one host
// serving the site and /api).

const LAPTOP = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i;
const LAPTOP_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);
const LAPTOP_DEFAULT = "http://localhost:8000";

/** `pageHost` is the hostname the page is open on; undefined while rendering on the server. */
export function resolveApiBase(configured: string | undefined, pageHost: string | undefined): string {
  const base = (configured ?? "").trim().replace(/\/+$/, "");
  const onLaptop = pageHost === undefined || LAPTOP_HOSTS.has(pageHost) || pageHost.endsWith(".localhost");
  if (base && !(LAPTOP.test(base) && !onLaptop)) return base;
  return onLaptop ? LAPTOP_DEFAULT : "";
}

export const API_BASE = resolveApiBase(
  process.env.NEXT_PUBLIC_API_BASE,
  typeof window === "undefined" ? undefined : window.location.hostname,
);
