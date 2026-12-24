import { useMemo, useState } from 'react'
import { Compass, MapPinned } from 'lucide-react'
import { cx, statusMeta } from '../lib/format'

const VIEW_W = 1000
const VIEW_H = 600

const STATUS_FILL = {
  ACTIVE_TRACKING: '#f59e0b',
  ESCALATED: '#ef4444',
  RESOLVED: '#10b981',
  FALSE_ALARM: '#94a3b8',
}

export default function Floorplan({ cameras, incidents, tracks, storeName }) {
  const [hovered, setHovered] = useState(null)

  const byId = useMemo(() => Object.fromEntries(cameras.map((c) => [c.id, c])), [cameras])
  const openIncidents = useMemo(
    () => incidents.filter((i) => i.status === 'ACTIVE_TRACKING' || i.status === 'ESCALATED'),
    [incidents],
  )

  const mapPoint = (cameraId, x, y) => {
    const area = byId[cameraId]?.map_area
    if (!area) return null
    return { x: area.x + x * area.w, y: area.y + y * area.h }
  }

  const topologyLinks = useMemo(() => {
    const seen = new Set()
    const links = []
    for (const camera of cameras) {
      const neighbours = camera.neighbours || []
      for (const other of neighbours) {
        const key = [camera.id, other].sort().join('|')
        if (seen.has(key)) continue
        seen.add(key)
        const a = byId[camera.id]?.node
        const b = byId[other]?.node
        if (a && b) links.push({ key, a, b })
      }
    }
    return links
  }, [cameras, byId])

  return (
    <section className="panel overflow-hidden">
      <div className="panel-head">
        <div className="flex items-center gap-2">
          <MapPinned className="h-4 w-4 text-cyan-300" />
          <h2 className="text-xs font-semibold uppercase tracking-widest text-slate-300">Store Floorplan</h2>
          <span className="chip border-white/5 bg-transparent text-[9px] text-slate-500">live tracking pins</span>
        </div>
        <div className="flex items-center gap-2 text-[10px] text-slate-500">
          <Compass className="h-3 w-3" />
          {storeName || 'store map'}
        </div>
      </div>

      <div className="relative">
        <svg
          viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
          className="h-[46vh] max-h-[560px] min-h-[300px] w-full"
          preserveAspectRatio="xMidYMid meet"
          role="img"
          aria-label="Store floorplan with cameras"
        >
          <defs>
            <pattern id="floorGrid" width="40" height="40" patternUnits="userSpaceOnUse">
              <path d="M 40 0 L 0 0 0 40" fill="none" stroke="rgba(148,163,184,0.08)" strokeWidth="1" />
            </pattern>
            <linearGradient id="floorFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#0b1017" />
              <stop offset="100%" stopColor="#080c12" />
            </linearGradient>
            <filter id="pinGlow" x="-80%" y="-80%" width="260%" height="260%">
              <feGaussianBlur stdDeviation="4" result="blur" />
              <feMerge>
                <feMergeNode in="blur" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
          </defs>

          <rect x="0" y="0" width={VIEW_W} height={VIEW_H} fill="url(#floorFill)" />
          <rect x="0" y="0" width={VIEW_W} height={VIEW_H} fill="url(#floorGrid)" />
          <rect x="36" y="26" width="928" height="548" rx="18" fill="none" stroke="rgba(148,163,184,0.18)" strokeWidth="1.5" />
          <text x="56" y="52" fill="#64748b" fontSize="11" fontFamily="monospace" letterSpacing="2">
            {(storeName || 'STORE').toUpperCase()}
          </text>
          <text x="944" y="52" fill="#334155" fontSize="10" fontFamily="monospace" textAnchor="end">
            N ↑
          </text>

          {/* static store fixtures (context only) */}
          <g opacity="0.55">
            <text x="64" y="300" fill="#475569" fontSize="9" fontFamily="monospace" letterSpacing="1.5">
              SHELVING
            </text>
            {[310, 344, 378, 412, 446, 480].map((y) => (
              <rect key={y} x="64" y={y} width="240" height="15" rx="3" fill="#131b26" stroke="#1f2a38" />
            ))}
            <rect x="700" y="352" width="146" height="96" rx="6" fill="#121a24" stroke="#243244" strokeDasharray="3 4" />
            <text x="712" y="372" fill="#475569" fontSize="9" fontFamily="monospace" letterSpacing="1">
              STAFF ROOM
            </text>
            <rect x="700" y="470" width="146" height="44" rx="6" fill="#121a24" stroke="#243244" />
            <text x="712" y="497" fill="#475569" fontSize="9" fontFamily="monospace" letterSpacing="1">
              EXIT VESTIBULE
            </text>
            <path d="M 300 556 L 660 556" stroke="#1f2a38" strokeWidth="8" strokeLinecap="round" />
            <text x="640" y="572" fill="#475569" fontSize="9" fontFamily="monospace" textAnchor="end" letterSpacing="1">
              ENTRANCE
            </text>
            <path d="M 892 300 L 892 336" stroke="#1f2a38" strokeWidth="8" strokeLinecap="round" />
            <text x="904" y="324" fill="#475569" fontSize="9" fontFamily="monospace" letterSpacing="1">
              EXIT
            </text>
          </g>

          {/* camera coverage footprints */}
          {cameras.map((camera) => {
            const area = camera.map_area
            if (!area) return null
            const active = hovered === camera.id
            return (
              <g key={`coverage-${camera.id}`}>
                <rect
                  x={area.x}
                  y={area.y}
                  width={area.w}
                  height={area.h}
                  rx="8"
                  fill={active ? 'rgba(34,211,238,0.06)' : 'rgba(34,211,238,0.025)'}
                  stroke={active ? 'rgba(34,211,238,0.55)' : 'rgba(34,211,238,0.22)'}
                  strokeWidth="1"
                  strokeDasharray="4 6"
                />
                <text x={area.x + 7} y={area.y + 14} fill="rgba(103,232,249,0.6)" fontSize="8.5" fontFamily="monospace" letterSpacing="1">
                  {camera.id} FOV
                </text>
              </g>
            )
          })}

          {/* zone footprints projected from each camera's field of view */}
          {cameras.map((camera) =>
            (camera.zones || []).map((zone) => {
              const pts = zone.polygon
                .map(([x, y]) => mapPoint(camera.id, x, y))
                .filter(Boolean)
                .map((p) => `${p.x},${p.y}`)
                .join(' ')
              if (!pts) return null
              const active = hovered === camera.id
              return (
                <polygon
                  key={`${camera.id}-${zone.id}`}
                  points={pts}
                  fill={zone.color}
                  fillOpacity={active ? 0.22 : 0.1}
                  stroke={zone.color}
                  strokeOpacity={active ? 0.75 : 0.35}
                  strokeWidth={1}
                />
              )
            }),
          )}

          {/* topology links (who can hand a person off to whom) */}
          {topologyLinks.map((link) => (
            <g key={link.key}>
              <line
                x1={link.a.x}
                y1={link.a.y}
                x2={link.b.x}
                y2={link.b.y}
                stroke="rgba(34,211,238,0.35)"
                strokeWidth="1.2"
                strokeDasharray="5 7"
              />
              <circle r="2" fill="#22d3ee" opacity="0.7">
                <animateMotion dur="3.4s" repeatCount="indefinite" path={`M ${link.a.x} ${link.a.y} L ${link.b.x} ${link.b.y}`} />
              </circle>
            </g>
          ))}

          {/* breadcrumb trails of open incidents */}
          {openIncidents.map((incident) => {
            const color = STATUS_FILL[incident.status] || '#94a3b8'
            const points = (incident.breadcrumb_trail || [])
              .map((b) => mapPoint(b.camera_id, b.x, b.y))
              .filter(Boolean)
            if (points.length < 2) return null
            return (
              <g key={`trail-${incident.incident_id}`}>
                <polyline
                  points={points.map((p) => `${p.x},${p.y}`).join(' ')}
                  fill="none"
                  stroke={color}
                  strokeWidth="2"
                  strokeOpacity="0.75"
                  strokeLinejoin="round"
                  strokeDasharray="3 5"
                />
                {points.map((p, index) => (
                  <circle key={index} cx={p.x} cy={p.y} r="2.2" fill={color} opacity={0.4 + 0.5 * (index / points.length)} />
                ))}
              </g>
            )
          })}

          {/* camera nodes */}
          {cameras.map((camera) => {
            const node = camera.node || { x: 0, y: 0 }
            const area = camera.map_area
            const center = area ? { x: area.x + area.w / 2, y: area.y + area.h / 2 } : node
            const active = hovered === camera.id
            const liveTrack = tracks.find((t) => t.camera_id === camera.id)
            const escalated = liveTrack?.status === 'ESCALATED'
            return (
              <g
                key={camera.id}
                onMouseEnter={() => setHovered(camera.id)}
                onMouseLeave={() => setHovered(null)}
                style={{ cursor: 'pointer' }}
              >
                <title>{`${camera.id} · ${camera.name}`}</title>
                <line
                  x1={node.x}
                  y1={node.y + 12}
                  x2={center.x}
                  y2={center.y}
                  stroke={escalated ? 'rgba(239,68,68,0.6)' : 'rgba(148,163,184,0.25)'}
                  strokeWidth="1"
                  strokeDasharray="2 4"
                />
                <circle cx={node.x} cy={node.y} r="17" fill="#0b1017" stroke={active ? '#22d3ee' : '#243244'} strokeWidth="1.5" />
                <circle cx={node.x} cy={node.y} r="6" fill={escalated ? '#ef4444' : '#22d3ee'} />
                {escalated && (
                  <circle cx={node.x} cy={node.y} r="6" fill="none" stroke="#ef4444" strokeWidth="2">
                    <animate attributeName="r" values="6;20;6" dur="1.8s" repeatCount="indefinite" />
                    <animate attributeName="opacity" values="0.9;0;0.9" dur="1.8s" repeatCount="indefinite" />
                  </circle>
                )}
                <text x={node.x} y={node.y + 32} fill={active ? '#e2e8f0' : '#94a3b8'} fontSize="11" fontFamily="monospace" textAnchor="middle">
                  {camera.id}
                </text>
              </g>
            )
          })}

          {/* live tracking pins */}
          {tracks.map((track) => {
            const p = mapPoint(track.camera_id, track.x, track.y)
            if (!p) return null
            const meta = track.status ? statusMeta(track.status) : null
            const color = track.status ? STATUS_FILL[track.status] : '#94a3b8'
            const isIncident = Boolean(track.incident_id)
            return (
              <g key={`${track.camera_id}-${track.track_id}`} filter={isIncident ? 'url(#pinGlow)' : undefined}>
                {isIncident && (
                  <circle cx={p.x} cy={p.y} r="9" fill="none" stroke={color} strokeWidth="2" opacity="0.8">
                    <animate attributeName="r" values="8;20;8" dur="2s" repeatCount="indefinite" />
                    <animate attributeName="opacity" values="0.8;0;0.8" dur="2s" repeatCount="indefinite" />
                  </circle>
                )}
                <circle cx={p.x} cy={p.y} r={isIncident ? 6 : 4} fill={color} stroke="#05070a" strokeWidth="1.5" />
                {isIncident && (() => {
                  const label = `${track.incident_id} · T${track.track_id}`
                  const boxW = 14 + label.length * 6
                  const flip = p.x + boxW + 12 > VIEW_W
                  const lx = flip ? p.x - boxW - 10 : p.x + 10
                  return (
                    <g>
                      <rect x={lx} y={p.y - 19} width={boxW} height={17} rx="3" fill="#05070a" opacity="0.85" />
                      <text x={lx + 5} y={p.y - 7} fill="#e2e8f0" fontSize="10" fontFamily="monospace">
                        {label}
                      </text>
                    </g>
                  )
                })()}
              </g>
            )
          })}
        </svg>

        <div className="pointer-events-none absolute bottom-3 left-4 flex flex-wrap items-center gap-3 text-[10px] text-slate-400">
          {['ACTIVE_TRACKING', 'ESCALATED', 'RESOLVED'].map((status) => (
            <span key={status} className="flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full" style={{ background: STATUS_FILL[status] }} />
              {statusMeta(status).label}
            </span>
          ))}
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-4 rounded-sm border border-cyan-400/40 bg-cyan-400/10" />
            zone footprint
          </span>
        </div>
      </div>
    </section>
  )
}
