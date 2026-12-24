import { ArrowRight, Ban, Cpu, Fingerprint, RefreshCw, ShieldCheck, Siren, Terminal } from 'lucide-react'
import { cx, fmtClock } from '../lib/format'

const TONES = {
  amber: 'text-amber-300',
  red: 'text-danger-400',
  mint: 'text-mint-400',
  cyan: 'text-cyan-300',
  slate: 'text-slate-400',
}

const ICONS = {
  created: Siren,
  escalated: Siren,
  handoff: ArrowRight,
  reid: Fingerprint,
  clip: Cpu,
  review: ShieldCheck,
  reset: RefreshCw,
  expired: Ban,
  demo: Terminal,
}

export default function ActivityLog({ log, connected }) {
  return (
    <section className="panel flex min-h-0 flex-col">
      <div className="panel-head">
        <div className="flex items-center gap-2">
          <Terminal className="h-4 w-4 text-cyan-300" />
          <h2 className="text-xs font-semibold uppercase tracking-widest text-slate-300">Event Stream</h2>
        </div>
        <span className={cx('flex items-center gap-1 font-mono text-[9px] uppercase tracking-widest', connected ? 'text-mint-400' : 'text-amber-400')}>
          <span className={cx('h-1.5 w-1.5 rounded-full', connected ? 'bg-mint-400 animate-blink' : 'bg-amber-400')} />
          {connected ? 'connected' : 'offline'}
        </span>
      </div>
      <ul className="scroll-thin max-h-56 space-y-1 overflow-y-auto px-3 py-2 font-mono text-[10px]">
        {log.length === 0 && <li className="py-3 text-center text-slate-600">waiting for pipeline events…</li>}
        {log.slice(0, 24).map((entry) => {
          const Icon = ICONS[entry.kind] || Terminal
          return (
            <li key={entry.id} className="flex items-start gap-1.5 leading-relaxed">
              <Icon className={cx('mt-0.5 h-2.5 w-2.5 shrink-0', TONES[entry.tone] || 'text-slate-500')} />
              <span className="text-slate-600">{fmtClock(Date.now() / 1000)}</span>
              <span className={cx('flex-1', TONES[entry.tone] || 'text-slate-400')}>{entry.text}</span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
