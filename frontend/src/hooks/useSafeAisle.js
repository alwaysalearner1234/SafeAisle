import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, wsUrl } from '../lib/api'

const LOG_LIMIT = 60

function upsertIncident(list, incident) {
  if (!incident) return list
  const map = new Map(list.map((i) => [i.incident_id, i]))
  map.set(incident.incident_id, incident)
  return [...map.values()].sort((a, b) => b.created_at - a.created_at)
}

/**
 * Single source of truth for the dashboard: REST snapshot on load, then the
 * /ws/alerts socket for everything real time.
 */
export function useSafeAisle() {
  const [status, setStatus] = useState(null)
  const [config, setConfig] = useState(null)
  const [incidents, setIncidents] = useState([])
  const [tracks, setTracks] = useState([])
  const [connected, setConnected] = useState(false)
  const [log, setLog] = useState([])
  const [runKey, setRunKey] = useState(0)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const socketRef = useRef(null)
  const runRef = useRef(false)

  const pushLog = useCallback((entry) => {
    setLog((prev) => [{ id: `${Date.now()}-${Math.random().toString(16).slice(2, 8)}`, ...entry }, ...prev].slice(0, LOG_LIMIT))
  }, [])

  const notify = useCallback((text, tone = 'info') => {
    setNotice({ text, tone, at: Date.now() })
  }, [])

  const clearNotice = useCallback(() => setNotice(null), [])

  useEffect(() => {
    let cancelled = false
    Promise.all([api.status(), api.config(), api.incidents()])
      .then(([s, c, inc]) => {
        if (cancelled) return
        setStatus(s)
        setConfig(c)
        setIncidents(inc)
        runRef.current = Boolean(s?.demo_running)
      })
      .catch(() => notify('Cannot reach the SafeAisle API', 'error'))
    return () => {
      cancelled = true
    }
  }, [notify])

  useEffect(() => {
    let closed = false
    let retryTimer
    let socket

    const connect = () => {
      socket = new WebSocket(wsUrl())
      socketRef.current = socket
      socket.onopen = () => setConnected(true)
      socket.onclose = () => {
        setConnected(false)
        if (!closed) retryTimer = setTimeout(connect, 1600)
      }
      socket.onerror = () => socket.close()
      socket.onmessage = (event) => {
        let msg
        try {
          msg = JSON.parse(event.data)
        } catch {
          return
        }
        const payload = msg.payload || {}
        switch (msg.type) {
          case 'hello':
            setStatus(payload.status)
            setConfig(payload.config)
            setIncidents(payload.incidents || [])
            runRef.current = Boolean(payload.status?.demo_running)
            break
          case 'system':
            setStatus(payload)
            if (payload.demo_running && !runRef.current) setRunKey((k) => k + 1)
            runRef.current = Boolean(payload.demo_running)
            break
          case 'track_update':
            setTracks(payload.tracks || [])
            setStatus((prev) =>
              prev ? { ...prev, stats: payload.stats, demo_running: payload.demo_running, mode: payload.mode } : prev,
            )
            break
          case 'incident_created':
            setIncidents((prev) => upsertIncident(prev, payload.incident))
            pushLog({ kind: 'created', tone: 'amber', text: `${payload.incident.incident_id} · ${payload.rule_label || payload.incident.trigger_type} on ${payload.incident.camera_id}` })
            break
          case 'incident_updated':
            setIncidents((prev) => upsertIncident(prev, payload.incident))
            if (payload.clip?.url) {
              pushLog({ kind: 'clip', tone: 'slate', text: `${payload.incident.incident_id} · 5s clip ready (${payload.clip.kind})` })
            }
            break
          case 'incident_escalated':
            setIncidents((prev) => upsertIncident(prev, payload.incident))
            pushLog({ kind: 'escalated', tone: 'red', text: `${payload.incident.incident_id} ESCALATED · ${payload.reason}` })
            break
          case 'incident_reviewed':
            setIncidents((prev) => upsertIncident(prev, payload.incident))
            pushLog({
              kind: 'review',
              tone: payload.incident.status === 'RESOLVED' ? 'mint' : 'slate',
              text: `${payload.incident.incident_id} ${payload.incident.status} · ${payload.incident.review?.reviewer} · vectors purged (${payload.embeddings_purged})`,
            })
            break
          case 'handoff':
            setIncidents((prev) => upsertIncident(prev, payload.incident))
            pushLog({
              kind: 'handoff',
              tone: 'cyan',
              text: `${payload.incident_id} Re-ID ${payload.from_camera} → ${payload.to_camera} · sim ${payload.similarity} · ${payload.latency_seconds}s`,
            })
            break
          case 'reid_broadcast':
            pushLog({
              kind: 'reid',
              tone: 'slate',
              text: `${payload.incident_id} 512-d vector ${payload.fingerprint} → ${payload.targets.join(', ') || 'no neighbours'}`,
            })
            break
          case 'incident_expired':
            setIncidents((prev) => prev.filter((i) => i.incident_id !== payload.incident_id))
            pushLog({ kind: 'expired', tone: 'slate', text: `${payload.incident_id} expired (30 min TTL)` })
            break
          case 'reset':
            setIncidents([])
            setTracks([])
            setRunKey((k) => k + 1)
            runRef.current = false
            pushLog({ kind: 'reset', tone: 'slate', text: 'State cleared · incidents, clips and Re-ID vectors purged' })
            break
          default:
            break
        }
      }
    }

    connect()
    return () => {
      closed = true
      clearTimeout(retryTimer)
      socket?.close()
    }
  }, [pushLog])

  useEffect(() => {
    if (connected) return undefined
    const poll = () =>
      Promise.all([api.status(), api.incidents()])
        .then(([s, inc]) => {
          setStatus(s)
          setIncidents(inc)
          runRef.current = Boolean(s?.demo_running)
        })
        .catch(() => {})
    poll()
    const id = setInterval(poll, 4000)
    return () => clearInterval(id)
  }, [connected])

  const startDemo = useCallback(async () => {
    setBusy(true)
    try {
      const res = await api.startDemo()
      setRunKey((k) => k + 1)
      runRef.current = true
      notify(res.detail || 'Demo started', 'success')
      pushLog({ kind: 'demo', tone: 'amber', text: `Demo started · ${res.cameras?.join(' · ')}` })
      const s = await api.status()
      setStatus(s)
    } catch (err) {
      notify(`Could not start demo: ${err.message}`, 'error')
    } finally {
      setBusy(false)
    }
  }, [notify, pushLog])

  const resetDemo = useCallback(async () => {
    setBusy(true)
    try {
      await api.resetDemo()
      setIncidents([])
      setTracks([])
      setRunKey((k) => k + 1)
      runRef.current = false
      notify('All incidents, clips and embeddings cleared', 'success')
      const s = await api.status()
      setStatus(s)
    } catch (err) {
      notify(`Reset failed: ${err.message}`, 'error')
    } finally {
      setBusy(false)
    }
  }, [notify])

  const review = useCallback(
    async (incidentId, action) => {
      try {
        const incident = await api.review(incidentId, action)
        setIncidents((prev) => upsertIncident(prev, incident))
        notify(
          action === 'CONFIRM_THREAT' ? `${incidentId} confirmed — staff notified` : `${incidentId} dismissed as false alarm`,
          action === 'CONFIRM_THREAT' ? 'error' : 'info',
        )
      } catch (err) {
        notify(`Review failed: ${err.message}`, 'error')
      }
    },
    [notify],
  )

  const cameras = config?.cameras || status?.cameras || []
  const stats = status?.stats || { active: 0, escalated: 0, resolved: 0, false_alarm: 0, total: 0 }
  const demoRunning = Boolean(status?.demo_running)

  const openIncidents = useMemo(() => incidents.filter((i) => i.status === 'ACTIVE_TRACKING' || i.status === 'ESCALATED'), [incidents])

  return {
    status,
    config,
    cameras,
    incidents,
    openIncidents,
    tracks,
    stats,
    connected,
    demoRunning,
    runKey,
    busy,
    log,
    notice,
    startDemo,
    resetDemo,
    review,
    clearNotice,
  }
}
