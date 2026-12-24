import { AlertTriangle, Cpu, Gauge, Radio, ScanLine, VideoOff } from 'lucide-react'
import { absUrl } from '../lib/base'
import { cx, statusMeta } from '../lib/format'

function ZoneLegend({ zones }) {
  if (!zones?.length) return null
  return (
    <div className="pointer-events-none absolute bottom-2 left-2 flex max-w-[85%] flex-wrap gap-1">
      {zones.map((zone) => (
        <span
          key={zone.id}
          className="rounded border border-white/10 bg-ink-950/75 px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider text-slate-300 backdrop-blur-sm"
          style={{ borderLeft: `2px solid ${zone.color}` }}
        >
          {zone.label}
        </span>
      ))}
    </div>
  )
}

export default function CameraFeed({ camera, track, demoRunning, runKey }) {
  const runtime = camera.runtime || {}
  const live = demoRunning && ['live', 'starting'].includes(runtime.status)
  const meta = track?.status ? statusMeta(track.status) : null
  const streamUrl = live ? absUrl(`/api/stream/${camera.id}?run=${runKey}`) : null

  return (
    <figure
      className={cx(
        'panel group relative overflow-hidden transition',
        track?.status === 'ESCALATED' ? 'border-danger-500/50 shadow-alert' : 'hover:border-white/10',
      )}
    >
      <figcaption className="flex items-center justify-between gap-2 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="rounded bg-white/5 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-300">
            {camera.id}
          </span>
          <span className="truncate text-[11px] text-slate-400">{camera.name}</span>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <span className="chip border-white/5 bg-transparent px-1 text-[9px] text-slate-500">
            <Gauge className="h-2.5 w-2.5" />
            {runtime.fps ? runtime.fps.toFixed(0) : '--'}
          </span>
          <span className="chip border-white/5 bg-transparent px-1 text-[9px] text-slate-500">
            <Cpu className="h-2.5 w-2.5" />
            {runtime.detector || 'motion'}
          </span>
          <span
            className={cx(
              'flex items-center gap-1 rounded px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider',
              live ? 'bg-mint-500/15 text-mint-300' : 'bg-white/5 text-slate-500',
            )}
          >
            <span className={cx('h-1.5 w-1.5 rounded-full', live ? 'bg-mint-400 animate-blink' : 'bg-slate-600')} />
            {live ? 'live' : 'idle'}
          </span>
        </div>
      </figcaption>

      <div className="relative aspect-video w-full overflow-hidden border-y border-white/5 bg-black">
        {streamUrl ? (
          <img
            key={streamUrl}
            src={streamUrl}
            alt={`${camera.id} processed stream`}
            className="h-full w-full object-cover"
            draggable={false}
          />
        ) : (
          <div className="grid h-full w-full place-items-center bg-[radial-gradient(circle_at_50%_35%,rgba(255,255,255,0.05),transparent_65%)]">
            <div className="flex flex-col items-center gap-2 text-slate-600">
              <VideoOff className="h-7 w-7" />
              <p className="text-[11px] uppercase tracking-widest">feed idle</p>
              <p className="max-w-[220px] text-center text-[10px] text-slate-600">
                Press “Run Demo Videos” to start the processed MJPEG stream
              </p>
            </div>
          </div>
        )}

        {/* scanline sweep */}
        {live && (
          <div className="pointer-events-none absolute inset-0 overflow-hidden opacity-[0.15]">
            <div className="h-full w-1/3 animate-sweep bg-gradient-to-r from-transparent via-cyan-300/60 to-transparent" />
          </div>
        )}

        <div className="pointer-events-none absolute left-2 top-2 flex items-center gap-1.5">
          <span className="flex items-center gap-1 rounded bg-ink-950/80 px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-widest text-slate-300 backdrop-blur-sm">
            <Radio className={cx('h-2.5 w-2.5', live ? 'text-danger-400 animate-blink' : 'text-slate-600')} />
            {live ? 'rec' : 'off'}
          </span>
          <span className="flex items-center gap-1 rounded bg-mint-500/15 px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-widest text-mint-300 backdrop-blur-sm">
            <ScanLine className="h-2.5 w-2.5" /> faces blurred
          </span>
        </div>

        {meta && track?.incident_id && (
          <div className="pointer-events-none absolute right-2 top-2 flex items-center gap-1.5 rounded bg-ink-950/85 px-2 py-1 backdrop-blur-sm">
            <AlertTriangle className={cx('h-3 w-3', meta.text)} />
            <span className={cx('font-mono text-[10px] font-semibold', meta.text)}>{track.incident_id}</span>
            <span className={cx('rounded px-1 text-[9px] uppercase tracking-wider', meta.bg, meta.text)}>
              {meta.short}
            </span>
          </div>
        )}

        <ZoneLegend zones={camera.zones} />

        {track && (
          <div className="pointer-events-none absolute bottom-2 right-2 rounded bg-ink-950/85 px-2 py-1 font-mono text-[9px] text-slate-400 backdrop-blur-sm">
            T{track.track_id} · conf {track.conf ?? '—'} · {track.zone_id || 'no zone'}
          </div>
        )}
      </div>
    </figure>
  )
}
