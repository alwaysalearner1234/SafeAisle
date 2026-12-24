import { API_BASE, absUrl } from './base'

const jsonHeaders = { 'Content-Type': 'application/json' }

async function request(path, options = {}) {
  const res = await fetch(absUrl(path), options)
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = body.detail || detail
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }
  if (res.status === 204) return null
  return res.json()
}

export const api = {
  status: () => request('/api/status'),
  config: () => request('/api/config'),
  incidents: () => request('/api/incidents'),
  privacy: () => request('/api/privacy'),
  startDemo: () => request('/api/demo/start', { method: 'POST' }),
  resetDemo: () => request('/api/demo/reset', { method: 'POST' }),
  review: (incidentId, action, reviewer = 'Store Manager') =>
    request(`/api/incidents/${incidentId}/review`, {
      method: 'POST',
      headers: jsonHeaders,
      body: JSON.stringify({ action, reviewer }),
    }),
  addCamera: (payload) =>
    request('/api/cameras', { method: 'POST', headers: jsonHeaders, body: JSON.stringify(payload) }),
  removeCamera: (id) => request(`/api/cameras/${id}`, { method: 'DELETE' }),
}

export function wsUrl() {
  if (API_BASE) {
    const { protocol, host } = new URL(API_BASE)
    return `${protocol === 'https:' ? 'wss' : 'ws'}://${host}/ws/alerts`
  }
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${proto}://${window.location.host}/ws/alerts`
}
