import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, CheckCircle2, Info, Play, ShieldCheck, Video } from 'lucide-react'
import ActivityLog from './components/ActivityLog'
import AlertQueue from './components/AlertQueue'
import CameraFeed from './components/CameraFeed'
import Floorplan from './components/Floorplan'
import Header from './components/Header'
import IncidentDrawer from './components/IncidentDrawer'
import PipelineStrip from './components/PipelineStrip'
import { useSafeAisle } from './hooks/useSafeAisle'
import { cx } from './lib/format'

export default function App() {
  const state = useSafeAisle()
  const [selectedId, setSelectedId] = useState(null)
  const [latestId, setLatestId] = useState(null)

  const { config, status, tracks, incidents, demoRunning, runKey, busy, log, connected, stats, notice } = state

  const cameraViews = useMemo(() => {
    const runtime = new Map((status?.cameras || []).map((c) => [c.id, c]))
    const topology = config?.topology || {}
    return (config?.cameras || []).map((camera) => ({
      ...camera,
      runtime: runtime.get(camera.id),
      neighbours: topology[camera.id] || [],
    }))
  }, [config, status])

  const trackByCamera = useMemo(() => {
    const map = new Map()
    for (const track of tracks) {
      const current = map.get(track.camera_id)
      const rank = (t) => (t.incident_id ? 2 : 1) + (t.status === 'ESCALATED' ? 1 : 0)
      if (!current || rank(track) >= rank(current)) map.set(track.camera_id, track)
    }
    return map
  }, [tracks])

  useEffect(() => {
    const newest = incidents[0]
    if (newest) setLatestId(newest.incident_id)
  }, [incidents])

  useEffect(() => {
    if (!notice) return undefined
    const id = setTimeout(state.clearNotice, 4200)
    return () => clearTimeout(id)
  }, [notice, state.clearNotice])

  const selected = incidents.find((i) => i.incident_id === selectedId) || null

  return (
    <div className="min-h-screen">
      <Header
        status={status}
        stats={stats}
        connected={connected}
        demoRunning={demoRunning}
        busy={busy}
        onStart={state.startDemo}
        onReset={state.resetDemo}
      />

      <main className="mx-auto grid max-w-[1800px] grid-cols-1 gap-3 px-3 py-3 xl:grid-cols-3">
        <div className="space-y-3 xl:col-span-2">
          {!demoRunning && (
            <div className="flex flex-wrap items-center gap-3 rounded-xl border border-amber-500/20 bg-amber-500/[0.06] px-4 py-2.5">
              <span className="grid h-8 w-8 place-items-center rounded-lg bg-amber-500/15 text-amber-300">
                <Video className="h-4 w-4" />
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-xs font-semibold text-amber-200">Demo mode ready — three recorded store cameras</p>
                <p className="text-[11px] text-slate-400">
                  Aisle 7 loitering → checkout bypass → staff-door entry, linked across cameras by 512-d Re-ID handoff.
                </p>
              </div>
              <button type="button" onClick={state.startDemo} disabled={busy} className="btn-primary h-8">
                <Play className="h-3.5 w-3.5 fill-current" /> Run Demo Videos
              </button>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 2xl:grid-cols-3">
            {cameraViews.map((camera) => (
              <CameraFeed
                key={camera.id}
                camera={camera}
                track={trackByCamera.get(camera.id)}
                demoRunning={demoRunning}
                runKey={runKey}
              />
            ))}
          </div>

          <Floorplan
            cameras={cameraViews}
            incidents={incidents}
            tracks={tracks}
            storeName={config?.store?.name || status?.store}
          />

          <PipelineStrip status={status} />
        </div>

        <div className="space-y-3">
          <AlertQueue
            incidents={incidents}
            stats={stats}
            onReview={state.review}
            onOpen={(incident) => setSelectedId(incident.incident_id)}
            latestId={latestId}
          />
          <ActivityLog log={log} connected={connected} />
        </div>
      </main>

      <footer className="mx-auto flex max-w-[1800px] flex-wrap items-center gap-x-4 gap-y-2 px-4 pb-5 pt-1 text-[10px] text-slate-600">
        <span className="flex items-center gap-1.5 text-slate-500">
          <ShieldCheck className="h-3 w-3 text-mint-500" />
          SafeAisle · privacy-preserving retail loss prevention
        </span>
        <span className="flex flex-wrap items-center gap-1.5">
          {['YOLOv8', 'ByteTrack', 'OSNet 512-d Re-ID', 'FAISS cosine', 'FastAPI + WebSockets', 'React + Tailwind'].map((tech) => (
            <span key={tech} className="rounded border border-white/5 bg-white/[0.02] px-1.5 py-0.5 font-mono">
              {tech}
            </span>
          ))}
        </span>
        <span className="ml-auto">Synthetic demo footage · no real customers · faces blurred at capture</span>
      </footer>

      <IncidentDrawer
        incident={selected}
        onClose={() => setSelectedId(null)}
        onReview={(id, action) => state.review(id, action)}
      />

      {notice && (
        <div
          className={cx(
            'fixed bottom-4 left-1/2 z-50 flex -translate-x-1/2 items-center gap-2 rounded-lg border px-3.5 py-2 text-xs shadow-xl backdrop-blur',
            notice.tone === 'error'
              ? 'border-danger-500/40 bg-danger-500/15 text-danger-200'
              : notice.tone === 'success'
                ? 'border-mint-500/40 bg-mint-500/15 text-mint-200'
                : 'border-white/10 bg-ink-800/95 text-slate-200',
          )}
        >
          {notice.tone === 'error' ? (
            <AlertTriangle className="h-3.5 w-3.5" />
          ) : notice.tone === 'success' ? (
            <CheckCircle2 className="h-3.5 w-3.5" />
          ) : (
            <Info className="h-3.5 w-3.5" />
          )}
          {notice.text}
        </div>
      )}
    </div>
  )
}
