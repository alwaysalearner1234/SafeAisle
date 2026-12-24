import { useMemo, useState } from 'react'
import { BellRing, Filter, ShieldCheck, Siren, Sparkles } from 'lucide-react'
import IncidentCard from './IncidentCard'
import { cx } from '../lib/format'

const FILTERS = [
  { id: 'open', label: 'Open' },
  { id: 'escalated', label: 'Escalated' },
  { id: 'all', label: 'All' },
  { id: 'reviewed', label: 'Reviewed' },
]

export default function AlertQueue({ incidents, stats, onReview, onOpen, latestId }) {
  const [filter, setFilter] = useState('open')

  const visible = useMemo(() => {
    switch (filter) {
      case 'escalated':
        return incidents.filter((i) => i.status === 'ESCALATED')
      case 'all':
        return incidents
      case 'reviewed':
        return incidents.filter((i) => i.status === 'RESOLVED' || i.status === 'FALSE_ALARM')
      default:
        return incidents.filter((i) => i.status === 'ACTIVE_TRACKING' || i.status === 'ESCALATED')
    }
  }, [incidents, filter])

  const openCount = incidents.filter((i) => i.status === 'ACTIVE_TRACKING' || i.status === 'ESCALATED').length

  return (
    <section className="panel flex min-h-0 flex-col">
      <div className="panel-head">
        <div className="flex items-center gap-2">
          <BellRing className={cx('h-4 w-4', openCount > 0 ? 'text-amber-300' : 'text-slate-500')} />
          <h2 className="text-xs font-semibold uppercase tracking-widest text-slate-300">Real-Time Alert Queue</h2>
          <span
            className={cx(
              'rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold',
              openCount > 0 ? 'bg-amber-500/15 text-amber-300' : 'bg-white/5 text-slate-500',
            )}
          >
            {openCount}
          </span>
        </div>
        <div className="flex items-center gap-1 rounded-md border border-white/5 bg-white/[0.03] p-0.5">
          <Filter className="ml-1 h-3 w-3 text-slate-500" />
          {FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              onClick={() => setFilter(f.id)}
              className={cx(
                'rounded px-1.5 py-0.5 text-[10px] font-semibold transition',
                filter === f.id ? 'bg-white/10 text-white' : 'text-slate-500 hover:text-slate-300',
              )}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      <div className="flex items-center gap-2 border-b border-white/5 bg-danger-500/[0.04] px-3 py-1.5">
        <ShieldCheck className="h-3 w-3 text-mint-400" />
        <p className="text-[10px] leading-tight text-slate-400">
          Nothing is auto-accused. Every alert needs a human decision — confirm the threat or mark it a false alarm.
        </p>
      </div>

      <div className="scroll-thin flex-1 space-y-2.5 overflow-y-auto p-2.5" style={{ maxHeight: 'calc(100vh - 260px)' }}>
        {visible.length === 0 && (
          <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-white/10 px-4 py-10 text-center">
            {filter === 'escalated' ? (
              <Siren className="h-6 w-6 text-slate-600" />
            ) : (
              <Sparkles className="h-6 w-6 text-slate-600" />
            )}
            <p className="text-xs font-medium text-slate-400">No incidents in this view</p>
            <p className="max-w-[240px] text-[10px] text-slate-600">
              {filter === 'open'
                ? 'Run the demo videos — loitering, checkout bypass and staff-door entries will appear here as they happen.'
                : 'Switch filters or wait for the next anomaly.'}
            </p>
          </div>
        )}
        {visible.map((incident) => (
          <IncidentCard
            key={incident.incident_id}
            incident={incident}
            onReview={onReview}
            onOpen={onOpen}
            isNew={incident.incident_id === latestId}
          />
        ))}
      </div>

      <div className="flex items-center justify-between border-t border-white/5 px-3 py-1.5 text-[10px] text-slate-500">
        <span className="font-mono">{stats.total || 0} total · 30 min TTL</span>
        <span className="flex items-center gap-1">
          <span className="h-1.5 w-1.5 rounded-full bg-mint-500" /> human-in-the-loop
        </span>
      </div>
    </section>
  )
}
