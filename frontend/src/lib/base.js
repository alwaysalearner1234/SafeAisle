// Optional absolute backend origin (e.g. https://safeaisle.example.com) so the
// dashboard can be hosted apart from the CV backend. Empty = same origin.
export const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '')

export function absUrl(path) {
  if (!path) return path
  if (/^(https?:|data:|blob:)/.test(path)) return path
  return `${API_BASE}${path}`
}
