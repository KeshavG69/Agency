/**
 * The Analyst scores a bid 0 to 100. People read a word faster than a number, so the screens
 * say the word. The cut-offs are the Analyst's own bands (agent/analyst_agent.py).
 */
export function priorityName(p?: number | null): string | null {
  if (p == null) return null;
  return p >= 80 ? "High" : p >= 55 ? "Medium" : p >= 35 ? "Low" : "Very low";
}
