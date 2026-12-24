import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Camera,
  CheckCircle2,
  Clock,
  Database,
  DoorOpen,
  Fingerprint,
  Footprints,
  Lock,
  MapPin,
  ShoppingCart,
  Timer,
  X,
  XCircle,
} from 'lucide-react'
import { countdown, cx, fmtDateTime, mediaUrl, ruleMeta, statusMeta } from '../lib/format'

const KIND_ICON = {
  created: AlertTriangle,
  handoff: ArrowRight,
  zone_change: MapPin,
  track: Footprints,
  escalation: AlertTriangle,
}

function Signal({ ok, label, icon: Icon }) {
  return (
    <div
      className={cx(
        'flex items-center gap-1.5 rounded-lg border px-2 py-1.5 text-[10px]',
        ok ? 'border-mint-500/30 bg-mint-500/10 text-mint-300' : 'border-white/5 bg-white/[0.02] text-slate-500',
      )}
    >
      <Icon className="h-3 w-3" />
      {label}
      {ok ? <CheckCircle2 className="ml-auto h-3 w-3" /> : <XCircle className="ml-auto h-3 w-3" />}
    </div>
  )
}

export default function IncidentDrawer({ incident, onClose, onReview }) {
  const [, setTick] = useState(0)

  useEffect(() => {
    const id = setInterval(() => setTick((t) => t + 1), 1000)
    return () => clearInterval(id)
  }, [])

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  if (!incident) return null
  const meta = statusMeta(incident.status)
  const version = Math.round(incident.created_at || 0)
  const clip = mediaUrl(incident.clip_url, version)
  const snapshot = mediaUrl(incident.snapshot_url, version)
  const reviewed = incident.status === 'RESOLVED' || incident.status === 'FALSE_ALARM'
  const embedding = incident.embedding
  const trail = incident.breadcrumb_trail || []
  const handoffs = incident.handoff_events || []
  const journey = incident.journey || {}

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <button type="button" aria-label="Close details" onClick={onClose} className="absolute inset-0 bg-ink-950/70 backdrop-blur-sm" />
      <aside className="scroll-thin relative h-full w-full max-w-xl overflow-y-auto border-l border-white/10 bg-ink-900/95 shadow-2xl">
        <div className="sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-white/10 bg-ink-900/95 px-4 py-3 backdrop-blur">
          <div>
            <div className="flex items-center gap-2">
              <span className={cx('rounded px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-widest', meta.bg, meta.text)}>
                {meta.label}
              </span>
              <h3 className="font-mono text-sm font-semibold text-white">{incident.incident_id}</h3>
            </div>
            <p className="mt-1 text-[11px] text-slate-400">
              {incident.camera_id} · {incident.camera_name}
              {incident.zone_label ? ` · ${incident.zone_label}` : ''}
            </p>
          </div>
          <button type="button" onClick={onClose} className="rounded-md border border-white/10 bg-white/5 p-1.5 text-slate-400 hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 p-4">
          <div className="overflow-hidden rounded-lg border border-white/5 bg-black">
            {clip ? (
              <video key={clip} src={clip} poster={snapshot || undefined} autoPlay loop muted playsInline className="aspect-video w-full object-cover" />
            ) : snapshot ? (
              <img src={snapshot} alt="snapshot" className="aspect-video w-full object-cover" />
            ) : (
              <div className="grid aspect-video place-items-center text-[11px] text-slate-600">no media captured</div>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            {incident.escalation_clip_url && (
              <a href={mediaUrl(incident.escalation_clip_url, version)} target="_blank" rel="noreferrer" className="btn-ghost h-8 text-[11px]">
                <AlertTriangle className="h-3 w-3 text-danger-400" /> escalation clip
              </a>
            )}
            {snapshot && (
              <a href={snapshot} target="_blank" rel="noreferrer" className="btn-ghost h-8 text-[11px]">
                <Camera className="h-3 w-3" /> face-blurred snapshot
              </a>
            )}
          </div>

          <div className="rounded-lg border border-white/5 bg-white/[0.02] p-3">
            <p className="text-[10px] uppercase tracking-widest text-slate-500">Why this fired</p>
            <p className="mt-1 text-xs leading-relaxed text-slate-200">{incident.detail}</p>
            {incident.escalation_reason && incident.escalation_reason !== incident.detail && (
              <p className="mt-2 flex items-start gap-1.5 text-xs leading-relaxed text-danger-300">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                {incident.escalation_reason}
              </p>
            )}
            <div className="mt-2 flex flex-wrap gap-1.5">
              {(incident.triggers || []).map((rule) => (
                <span key={rule} className={cx('rounded border px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider', ruleMeta(rule).tint)}>
                  {ruleMeta(rule).label}
                </span>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2">
            {[
              ['Risk score', `${incident.risk_score} / 99`],
              ['Confidence', `${Math.round((incident.confidence || 0) * 100)}%`],
              ['Dwell time', `${incident.dwell_seconds || 0}s`],
              ['Global identity', incident.global_id],
              ['Created', fmtDateTime(incident.created_at)],
              ['Escalated', incident.escalated_at ? fmtDateTime(incident.escalated_at) : '—'],
            ].map(([label, value]) => (
              <div key={label} className="rounded-lg border border-white/5 bg-white/[0.02] px-2.5 py-2">
                <p className="text-[9px] uppercase tracking-widest text-slate-500">{label}</p>
                <p className="font-mono text-[11px] text-slate-200">{value}</p>
              </div>
            ))}
          </div>

          <div>
            <p className="mb-1.5 text-[10px] uppercase tracking-widest text-slate-500">Journey signals</p>
            <div className="grid grid-cols-3 gap-2">
              <Signal ok={journey.picked_item} label="picked item" icon={ShoppingCart} />
              <Signal ok={journey.visited_checkout} label="checkout" icon={CheckCircle2} />
              <Signal ok={journey.reached_exit} label="exit gate" icon={DoorOpen} />
            </div>
          </div>

          <div>
            <p className="mb-1.5 flex items-center gap-1.5 text-[10px] uppercase tracking-widest text-slate-500">
              <ArrowRight className="h-3 w-3" /> Cross-camera handoffs
            </p>
            {handoffs.length === 0 ? (
              <p className="rounded-lg border border-dashed border-white/10 px-3 py-2 text-[11px] text-slate-500">
                No handoff yet — the subject has only been seen by {incident.camera_id}.
              </p>
            ) : (
              <ul className="space-y-1.5">
                {handoffs.map((h, index) => (
                  <li key={index} className="flex items-center gap-2 rounded-lg border border-cyan-500/20 bg-cyan-500/[0.05] px-2.5 py-1.5">
                    <span className="font-mono text-[10px] text-cyan-200">{h.from_camera}</span>
                    <ArrowRight className="h-3 w-3 text-cyan-400" />
                    <span className="font-mono text-[10px] text-cyan-200">{h.to_camera}</span>
                    <span className="ml-auto font-mono text-[10px] text-slate-300">sim {h.similarity}</span>
                    <span className="font-mono text-[10px] text-slate-500">{h.latency_seconds}s · hop {h.hop}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div>
            <p className="mb-1.5 flex items-center gap-1.5 text-[10px] uppercase tracking-widest text-slate-500">
              <Footprints className="h-3 w-3" /> Breadcrumb trail
            </p>
            <ol className="relative space-y-1.5 border-l border-white/10 pl-3">
              {trail.map((b, index) => {
                const Icon = KIND_ICON[b.kind] || MapPin
                return (
                  <li key={index} className="relative text-[11px] text-slate-400">
                    <span className="absolute -left-[18px] top-1 h-2 w-2 rounded-full border border-ink-900 bg-slate-500" />
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Icon className={cx('h-3 w-3', b.kind === 'handoff' ? 'text-cyan-300' : 'text-slate-500')} />
                      <span className="font-mono text-slate-300">{b.camera_id}</span>
                      {b.zone_label && <span className="text-slate-500">{b.zone_label}</span>}
                      {b.similarity != null && (
                        <span className="rounded bg-cyan-500/10 px-1 font-mono text-[9px] text-cyan-300">sim {b.similarity}</span>
                      )}
                      <span className="ml-auto flex items-center gap-1 font-mono text-[9px] text-slate-600">
                        <Clock className="h-2.5 w-2.5" />
                        {b.iso?.slice(11) || ''}
                      </span>
                    </div>
                  </li>
                )
              })}
            </ol>
          </div>

          <div className="rounded-lg border border-white/5 bg-white/[0.02] p-3">
            <div className="flex items-center gap-1.5">
              <Fingerprint className="h-3.5 w-3.5 text-mint-400" />
              <p className="text-[10px] uppercase tracking-widest text-slate-500">Ephemeral Re-ID vector</p>
              <span
                className={cx(
                  'ml-auto rounded px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider',
                  embedding?.status === 'purged' ? 'bg-white/5 text-slate-500' : 'bg-mint-500/10 text-mint-300',
                )}
              >
                {embedding?.status || 'n/a'}
              </span>
            </div>
            <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 font-mono text-[10px] text-slate-400">
              <span className="text-slate-500">dim</span>
              <span className="text-right">{embedding?.dim || 512}-d</span>
              <span className="text-slate-500">backend</span>
              <span className="text-right">{embedding?.backend || '—'}</span>
              <span className="text-slate-500">fingerprint</span>
              <span className="text-right">{embedding?.fingerprint || '—'}</span>
              <span className="text-slate-500">ttl</span>
              <span className="text-right flex items-center justify-end gap-1">
                <Timer className="h-3 w-3" />
                {embedding?.status === 'purged' ? 'purged' : countdown(embedding?.expires_at)}
              </span>
            </div>
            {embedding?.purged_reason && (
              <p className="mt-2 flex items-center gap-1 text-[10px] text-slate-500">
                <Database className="h-3 w-3" /> {embedding.purged_reason}
              </p>
            )}
            <p className="mt-2 flex items-start gap-1.5 border-t border-white/5 pt-2 text-[10px] leading-relaxed text-slate-500">
              <Lock className="mt-0.5 h-3 w-3 shrink-0 text-mint-400" />
              Clothing appearance only — no face data, no biometric template, no vector ever leaves RAM.
            </p>
          </div>

          {reviewed ? (
            <div className={cx('rounded-lg border p-3', meta.border, meta.bg)}>
              <p className={cx('text-xs font-semibold', meta.text)}>
                {incident.review?.action === 'CONFIRM_THREAT' ? 'Threat confirmed by staff' : 'Dismissed as false alarm'}
              </p>
              <p className="mt-0.5 text-[10px] text-slate-400">
                {incident.review?.reviewer} · {incident.review?.iso?.replace('T', ' ')}
              </p>
            </div>
          ) : (
            <div className="sticky bottom-0 flex gap-2 rounded-lg border border-white/5 bg-ink-900/95 p-2">
              <button type="button" onClick={() => onReview(incident.incident_id, 'CONFIRM_THREAT')} className="btn-danger h-9 flex-1">
                <AlertTriangle className="h-3.5 w-3.5" /> Confirm Threat
              </button>
              <button type="button" onClick={() => onReview(incident.incident_id, 'FALSE_ALARM')} className="btn-ghost h-9 flex-1">
                <XCircle className="h-3.5 w-3.5" /> False Alarm
              </button>
            </div>
          )}
        </div>
      </aside>
    </div>
  )
}
