import { useMemo } from 'react'
import {
  AlertTriangle,
  ArrowUpRight,
  Camera,
  CheckCircle2,
  Clock,
  DoorOpen,
  Image as ImageIcon,
  Repeat,
  ShieldQuestion,
  ShoppingCart,
  Timer,
  XCircle,
} from 'lucide-react'
import { cx, fmtClock, mediaUrl, ruleMeta, statusMeta, timeAgo } from '../lib/format'

const RULE_ICONS = {
  LOITERING: Clock,
  BYPASS_CHECKOUT: ShoppingCart,
  UNAUTHORIZED_ZONE: DoorOpen,
}

function RiskBadge({ score, escalated }) {
  const tone = escalated ? 'text-danger-300' : score >= 60 ? 'text-orange-300' : 'text-amber-300'
  return (
    <div className="flex items-center gap-1" title="Explainable risk score (0-99)">
      <div className="h-1.5 w-12 overflow-hidden rounded-full bg-white/10">
        <div
          className={cx('h-full rounded-full', escalated ? 'bg-danger-500' : score >= 60 ? 'bg-orange-400' : 'bg-amber-400')}
          style={{ width: `${Math.max(8, Math.min(100, score))}%` }}
        />
      </div>
      <span className={cx('font-mono text-[10px] font-semibold', tone)}>{score}</span>
    </div>
  )
}

export default function IncidentCard({ incident, onReview, onOpen, isNew }) {
  const meta = statusMeta(incident.status)
  const reviewed = incident.status === 'RESOLVED' || incident.status === 'FALSE_ALARM'
  const version = Math.round(incident.created_at || 0)
  const clip = useMemo(() => mediaUrl(incident.clip_url, version), [incident.clip_url, version])
  const snapshot = useMemo(() => mediaUrl(incident.snapshot_url, version), [incident.snapshot_url, version])
  const escalationClip = useMemo(
    () => mediaUrl(incident.escalation_clip_url, version),
    [incident.escalation_clip_url, version],
  )

  return (
    <article
      className={cx(
        'panel relative overflow-hidden animate-slideIn',
        incident.status === 'ESCALATED' ? 'border-danger-500/40 shadow-alert' : '',
        reviewed && 'opacity-90',
        isNew && 'ring-1 ring-amber-400/40',
      )}
    >
      {incident.status === 'ESCALATED' && (
        <div className="absolute inset-x-0 top-0 h-0.5 bg-gradient-to-r from-transparent via-danger-500 to-transparent" />
      )}
      <div className="flex items-start justify-between gap-2 px-3 pt-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={cx('flex items-center gap-1 rounded px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-widest', meta.bg, meta.text)}>
            <span className={cx('h-1.5 w-1.5 rounded-full', meta.dot)} />
            {meta.label}
          </span>
          <span className="font-mono text-[11px] font-semibold text-slate-200">{incident.incident_id}</span>
          {incident.status === 'ESCALATED' && <AlertTriangle className="h-3 w-3 text-danger-400 animate-blink" />}
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <span className="font-mono text-[10px] text-slate-500">{fmtClock(incident.created_at)}</span>
          <RiskBadge score={incident.risk_score} escalated={incident.status === 'ESCALATED'} />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-1 px-3 pt-2">
        {(incident.triggers?.length ? incident.triggers : [incident.trigger_type]).map((rule) => {
          const info = ruleMeta(rule)
          const Icon = RULE_ICONS[rule] || ShieldQuestion
          return (
            <span key={rule} className={cx('inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider', info.tint)}>
              <Icon className="h-2.5 w-2.5" />
              {info.label}
            </span>
          )
        })}
        <span className="ml-auto text-[9px] text-slate-500">{timeAgo(incident.created_at)}</span>
      </div>

      <div className="flex items-center gap-1.5 px-3 py-2 text-[10px] text-slate-400">
        <Camera className="h-3 w-3 text-slate-500" />
        <span className="font-mono text-slate-300">{incident.camera_id}</span>
        <span className="truncate text-slate-500">{incident.camera_name}</span>
        {incident.zone_label && (
          <>
            <span className="text-slate-600">·</span>
            <span className="truncate text-slate-400">{incident.zone_label}</span>
          </>
        )}
      </div>

      <div className="relative mx-3 overflow-hidden rounded-lg border border-white/5 bg-black">
        {clip ? (
          <video
            key={clip}
            src={clip}
            poster={snapshot || undefined}
            autoPlay
            loop
            muted
            playsInline
            className="aspect-video w-full object-cover"
          />
        ) : snapshot ? (
          <img src={snapshot} alt={`${incident.incident_id} snapshot`} className="aspect-video w-full object-cover" />
        ) : (
          <div className="grid aspect-video w-full place-items-center bg-ink-850">
            <div className="flex flex-col items-center gap-1 text-slate-600">
              <ImageIcon className="h-5 w-5" />
              <span className="text-[10px] uppercase tracking-widest">clip rendering…</span>
            </div>
          </div>
        )}
        <div className="pointer-events-none absolute left-1.5 top-1.5 flex items-center gap-1 rounded bg-ink-950/80 px-1.5 py-0.5 font-mono text-[9px] text-slate-300 backdrop-blur-sm">
          <Repeat className="h-2.5 w-2.5" /> 5s loop
          <span className="text-slate-500">·</span>
          <span className="text-slate-400">{incident.breadcrumb_trail?.[0]?.camera_id || incident.camera_id}</span>
        </div>
        <div className="pointer-events-none absolute right-1.5 top-1.5 rounded bg-ink-950/80 px-1.5 py-0.5 font-mono text-[9px] text-mint-300 backdrop-blur-sm">
          faces blurred
        </div>
        {escalationClip && incident.status === 'ESCALATED' && (
          <a
            href={escalationClip}
            target="_blank"
            rel="noreferrer"
            className="absolute bottom-1.5 right-1.5 flex items-center gap-1 rounded bg-danger-500/90 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-white hover:bg-danger-400"
          >
            escalation clip <ArrowUpRight className="h-2.5 w-2.5" />
          </a>
        )}
      </div>

      <div className="flex items-center gap-2 px-3 pb-1 pt-2 text-[10px] text-slate-500">
        <Timer className="h-3 w-3" />
        <span>
          {incident.embedding?.status === 'purged'
            ? `512-d vector purged${incident.embedding.purged_reason ? ` · ${incident.embedding.purged_reason}` : ''}`
            : `512-d vector ${incident.embedding?.fingerprint || '—'} · expires in 30m`}
        </span>
      </div>

      {reviewed ? (
        <div className="flex items-center gap-2 px-3 pb-3 pt-1">
          <span className={cx('flex items-center gap-1 text-[11px] font-semibold', meta.text)}>
            {incident.status === 'RESOLVED' ? <CheckCircle2 className="h-3.5 w-3.5" /> : <XCircle className="h-3.5 w-3.5" />}
            {incident.review?.action === 'CONFIRM_THREAT' ? 'Threat confirmed' : 'False alarm'}
          </span>
          <span className="text-[10px] text-slate-500">by {incident.review?.reviewer || 'staff'}</span>
          <button type="button" onClick={() => onOpen(incident)} className="ml-auto text-[10px] font-semibold text-cyan-300 hover:text-cyan-200">
            details
          </button>
        </div>
      ) : (
        <div className="flex items-center gap-2 px-3 pb-3 pt-1">
          <button type="button" onClick={() => onReview(incident.incident_id, 'CONFIRM_THREAT')} className="btn-danger h-8 flex-1 text-[11px]">
            <AlertTriangle className="h-3.5 w-3.5" /> Confirm Threat
          </button>
          <button type="button" onClick={() => onReview(incident.incident_id, 'FALSE_ALARM')} className="btn-ghost h-8 flex-1 text-[11px]">
            <XCircle className="h-3.5 w-3.5" /> False Alarm
          </button>
          <button
            type="button"
            onClick={() => onOpen(incident)}
            className="btn-ghost h-8 px-2 text-[11px]"
            title="Open incident detail"
          >
            <ArrowUpRight className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
    </article>
  )
}
