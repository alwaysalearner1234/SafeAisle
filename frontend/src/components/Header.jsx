import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  EyeOff,
  Fingerprint,
  Lock,
  Play,
  RotateCcw,
  ShieldCheck,
  UserCheck,
  Wifi,
  WifiOff,
} from 'lucide-react'
import { cx } from '../lib/format'

function Counter({ label, value, tone, icon: Icon, pulse }) {
  return (
    <div className="flex items-center gap-2 rounded-lg border border-white/5 bg-white/[0.03] px-3 py-1.5">
      <span className={cx('grid h-7 w-7 place-items-center rounded-md', tone.bg, tone.text)}>
        <Icon className="h-3.5 w-3.5" />
      </span>
      <div className="leading-tight">
        <div className={cx('font-mono text-base font-semibold tabular-nums', tone.text, pulse && 'animate-blink')}>
          {value}
        </div>
        <div className="text-[10px] uppercase tracking-widest text-slate-500">{label}</div>
      </div>
    </div>
  )
}

export default function Header({ status, stats, connected, demoRunning, busy, onStart, onReset }) {
  const storeName = status?.store || 'Retail store'
  return (
    <header className="sticky top-0 z-30 border-b border-white/5 bg-ink-950/85 backdrop-blur-md">
      <div className="mx-auto flex max-w-[1800px] flex-col gap-3 px-4 py-3 xl:flex-row xl:items-center xl:justify-between">
        <div className="flex items-center gap-3">
          <div className="relative grid h-11 w-11 place-items-center rounded-xl bg-gradient-to-br from-amber-400 to-amber-600 shadow-[0_10px_30px_-12px_rgba(245,158,11,0.8)]">
            <ShieldCheck className="h-6 w-6 text-ink-950" strokeWidth={2.4} />
            <span className="absolute -bottom-1 -right-1 h-3 w-3 rounded-full border-2 border-ink-950 bg-mint-500" />
          </div>
          <div>
            <div className="flex items-baseline gap-2">
              <h1 className="text-xl font-semibold tracking-tight text-white">SafeAisle</h1>
              <span className="chip border-amber-500/30 bg-amber-500/10 text-amber-300">v1.0</span>
            </div>
            <p className="text-[11px] text-slate-400">
              AI Multi-Camera Anomaly Tracking &amp; Smart Loss Prevention
              <span className="mx-1.5 text-slate-600">·</span>
              <span className="text-slate-500">{storeName}</span>
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-2 rounded-lg border border-mint-500/25 bg-mint-500/[0.07] px-3 py-1.5">
            <Lock className="h-3.5 w-3.5 text-mint-400" />
            <span className="text-[11px] font-medium text-mint-300">No Facial Recognition</span>
            <span className="text-mint-500/50">•</span>
            <EyeOff className="h-3.5 w-3.5 text-mint-400" />
            <span className="text-[11px] font-medium text-mint-300">Faces Blurred</span>
            <span className="text-mint-500/50">•</span>
            <UserCheck className="h-3.5 w-3.5 text-mint-400" />
            <span className="text-[11px] font-medium text-mint-300">Human-in-the-Loop</span>
          </div>

          <div className="hidden items-center gap-2 rounded-lg border border-white/5 bg-white/[0.03] px-2.5 py-1.5 sm:flex">
            {connected ? (
              <Wifi className="h-3.5 w-3.5 text-mint-400" />
            ) : (
              <WifiOff className="h-3.5 w-3.5 text-amber-400 animate-blink" />
            )}
            <span className={cx('text-[10px] uppercase tracking-widest', connected ? 'text-slate-400' : 'text-amber-300')}>
              {connected ? 'socket live' : 'reconnecting'}
            </span>
            <Fingerprint className="h-3.5 w-3.5 text-slate-500" />
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Counter
            label="Active"
            value={stats.active}
            icon={Activity}
            tone={{ bg: 'bg-amber-500/15', text: 'text-amber-300' }}
          />
          <Counter
            label="Escalated"
            value={stats.escalated}
            icon={AlertTriangle}
            pulse={stats.escalated > 0}
            tone={{ bg: 'bg-danger-500/15', text: 'text-danger-400' }}
          />
          <Counter
            label="Resolved"
            value={stats.resolved + stats.false_alarm}
            icon={CheckCircle2}
            tone={{ bg: 'bg-mint-500/15', text: 'text-mint-400' }}
          />

          <div className="mx-1 h-8 w-px bg-white/10" />

          <button
            type="button"
            onClick={onStart}
            disabled={busy}
            className={cx('btn-primary h-9 px-4', demoRunning && 'ring-1 ring-amber-300/40')}
            title="Play the three recorded store cameras"
          >
            <Play className="h-3.5 w-3.5 fill-current" />
            {demoRunning ? 'Demo Running' : 'Run Demo Videos'}
          </button>
          <button type="button" onClick={onReset} disabled={busy} className="btn-ghost h-9 px-3" title="Clear state, incidents, clips and embeddings">
            <RotateCcw className="h-3.5 w-3.5" />
            Reset
          </button>
        </div>
      </div>
    </header>
  )
}
