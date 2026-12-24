import { ArrowRight, Fingerprint, Radar, ScanFace, ShieldCheck, Workflow } from 'lucide-react'
import { cx } from '../lib/format'

const Stage = ({ icon: Icon, title, metric, detail, tone }) => (
  <div className="flex min-w-0 flex-1 items-start gap-2 rounded-lg border border-white/5 bg-white/[0.02] px-2.5 py-2">
    <span className={cx('mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-md', tone)}>
      <Icon className="h-3.5 w-3.5" />
    </span>
    <div className="min-w-0">
      <p className="truncate text-[10px] font-semibold uppercase tracking-widest text-slate-400">{title}</p>
      <p className="truncate font-mono text-[11px] text-slate-200">{metric}</p>
      <p className="truncate text-[9px] text-slate-600">{detail}</p>
    </div>
  </div>
)

export default function PipelineStrip({ status }) {
  const cameras = status?.cameras || []
  const reid = status?.reid || {}
  const privacy = status?.privacy || {}
  const thresholds = status?.thresholds || {}
  const fps = cameras.length ? Math.round(cameras.reduce((sum, c) => sum + (c.fps || 0), 0) / cameras.length) : 0
  const detector = cameras[0]?.detector || 'motion'
  const tracker = cameras[0]?.tracker || 'iou-tracker'

  return (
    <section className="panel px-3 py-2.5">
      <div className="mb-2 flex items-center gap-2">
        <Workflow className="h-4 w-4 text-cyan-300" />
        <h2 className="text-xs font-semibold uppercase tracking-widest text-slate-300">Pipeline</h2>
        <span className="chip border-white/5 bg-transparent text-[9px] text-slate-500">
          {cameras.length} cameras · {status?.mode || 'idle'}
        </span>
      </div>
      <div className="flex flex-col gap-2 lg:flex-row lg:items-stretch">
        <Stage
          icon={Radar}
          title="detect + track"
          metric={`${detector} · ${tracker}`}
          detail={`${fps} fps avg · ${cameras.reduce((s, c) => s + (c.tracks || 0), 0)} live tracks`}
          tone="bg-cyan-500/15 text-cyan-300"
        />
        <ArrowRight className="mx-auto hidden h-4 w-4 self-center text-slate-700 lg:block" />
        <Stage
          icon={Fingerprint}
          title="re-id 512-d"
          metric={`${reid.embedder || 'appearance'} · ${reid.backend || 'faiss'}`}
          detail={`${reid.active_vectors ?? 0} vectors in RAM · ${reid.matches ?? 0} matches`}
          tone="bg-mint-500/15 text-mint-400"
        />
        <ArrowRight className="mx-auto hidden h-4 w-4 self-center text-slate-700 lg:block" />
        <Stage
          icon={Workflow}
          title="handoff"
          metric={`sim > ${reid.similarity_threshold ?? 0.78} · ${reid.window_seconds?.[0] ?? 3}-${reid.window_seconds?.[1] ?? 15}s`}
          detail={`${reid.broadcasts ?? 0} broadcasts to adjacent cameras`}
          tone="bg-cyan-500/15 text-cyan-300"
        />
        <ArrowRight className="mx-auto hidden h-4 w-4 self-center text-slate-700 lg:block" />
        <Stage
          icon={ScanFace}
          title="privacy"
          metric={`${privacy.faces_blurred ?? 0} faces · ${privacy.head_fallbacks ?? 0} head-box`}
          detail="blur before stream / clip / snapshot"
          tone="bg-mint-500/15 text-mint-400"
        />
        <ArrowRight className="mx-auto hidden h-4 w-4 self-center text-slate-700 lg:block" />
        <Stage
          icon={ShieldCheck}
          title="human review"
          metric={`${status?.stats?.escalated ?? 0} escalated`}
          detail={`loiter > ${thresholds.loiter_seconds ?? 8}s · TTL ${Math.round((thresholds.embedding_ttl_seconds ?? 1800) / 60)}m`}
          tone="bg-amber-500/15 text-amber-300"
        />
      </div>
    </section>
  )
}
