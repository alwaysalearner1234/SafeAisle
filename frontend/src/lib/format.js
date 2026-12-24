import { absUrl } from './base'

export const STATUS = {
  ACTIVE_TRACKING: {
    label: 'Active Tracking',
    short: 'TRACKING',
    dot: 'bg-amber-400',
    text: 'text-amber-300',
    border: 'border-amber-500/40',
    bg: 'bg-amber-500/10',
    glow: '',
  },
  ESCALATED: {
    label: 'Escalated',
    short: 'ESCALATED',
    dot: 'bg-danger-500',
    text: 'text-danger-400',
    border: 'border-danger-500/50',
    bg: 'bg-danger-500/10',
    glow: 'animate-pulseRed',
  },
  RESOLVED: {
    label: 'Resolved',
    short: 'RESOLVED',
    dot: 'bg-mint-500',
    text: 'text-mint-400',
    border: 'border-mint-500/40',
    bg: 'bg-mint-500/10',
    glow: '',
  },
  FALSE_ALARM: {
    label: 'False Alarm',
    short: 'DISMISSED',
    dot: 'bg-slate-500',
    text: 'text-slate-400',
    border: 'border-white/10',
    bg: 'bg-white/5',
    glow: '',
  },
}

export const RULES = {
  LOITERING: { label: 'Loitering', icon: 'clock', tint: 'text-amber-300 border-amber-500/40 bg-amber-500/10' },
  BYPASS_CHECKOUT: {
    label: 'Bypass Checkout',
    icon: 'cart',
    tint: 'text-orange-300 border-orange-500/40 bg-orange-500/10',
  },
  UNAUTHORIZED_ZONE: {
    label: 'Unauthorized Zone',
    icon: 'door',
    tint: 'text-danger-400 border-danger-500/40 bg-danger-500/10',
  },
}

export const statusMeta = (status) => STATUS[status] || STATUS.ACTIVE_TRACKING
export const ruleMeta = (rule) => RULES[rule] || { label: rule, tint: 'text-slate-300 border-white/10 bg-white/5' }

export function cx(...parts) {
  return parts.filter(Boolean).join(' ')
}

export function fmtClock(ts) {
  if (!ts) return '--:--:--'
  const d = new Date(ts * 1000)
  return d.toLocaleTimeString([], { hour12: false })
}

export function fmtDateTime(ts) {
  if (!ts) return '—'
  const d = new Date(ts * 1000)
  return `${d.toLocaleDateString([], { month: 'short', day: '2-digit' })} ${d.toLocaleTimeString([], {
    hour12: false,
  })}`
}

export function timeAgo(ts) {
  if (!ts) return '—'
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts))
  if (s < 5) return 'just now'
  if (s < 60) return `${s}s ago`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s ago`
  const h = Math.floor(m / 60)
  return `${h}h ${m % 60}m ago`
}

export function countdown(expiresAt) {
  if (!expiresAt) return '—'
  const s = Math.max(0, Math.floor(expiresAt - Date.now() / 1000))
  const m = Math.floor(s / 60)
  return `${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}

export function mediaUrl(url, version) {
  if (!url) return null
  return absUrl(version ? `${url}?v=${Math.round(version)}` : url)
}
