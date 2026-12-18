// Statistics page (SW-07A): traffic and alerts over the day, false alerts per predictor.
import { useEffect, useState } from 'react'
import { api } from './api'
import type { Snapshot, StatsHistory } from './types'

const SERIES = '#3987e5' // validated against the panel surface (dataviz checks)
const W = 860
const H = 190
const LEFT = 36
const RIGHT = 8
const TOP = 8
const BOTTOM = 20

const hhmm = (t: number) => new Date(t * 1000).toISOString().slice(11, 16) + 'Z'

/** Round axis maximum, divisible by 4 so that the ticks are whole numbers. */
function niceMax(v: number) {
  for (let p = 1; ; p *= 10) for (const m of [4, 8, 12, 16, 20]) if (m * p >= v) return m * p
}

function Chart({
  points,
  bucket,
  kind,
  unit,
}: {
  points: [number, number][]
  bucket: number
  kind: 'line' | 'bar'
  unit: string
}) {
  const [hover, setHover] = useState<number | null>(null)
  if (!points.length) return <p className="note">Pas encore de données.</p>

  const t0 = points[0][0]
  // bars cover their whole bucket; a line needs at least a non-zero span
  const t1 = points[points.length - 1][0] + (kind === 'bar' || points.length === 1 ? bucket : 0)
  const max = niceMax(Math.max(...points.map((p) => p[1])))
  const x = (t: number) => LEFT + ((t - t0) / (t1 - t0)) * (W - LEFT - RIGHT)
  const y = (v: number) => TOP + (1 - v / max) * (H - TOP - BOTTOM)
  const slot = x(t0 + bucket) - x(t0)
  const barW = Math.max(1, Math.min(24, slot - 2))
  const current = hover !== null ? points[hover] : points[points.length - 1]

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const px = ((e.clientX - box.left) / box.width) * W
    const centre = (p: [number, number]) => x(p[0] + (kind === 'bar' ? bucket / 2 : 0))
    let best = 0
    points.forEach((p, i) => {
      if (Math.abs(centre(p) - px) < Math.abs(centre(points[best]) - px)) best = i
    })
    setHover(best)
  }

  return (
    <>
      <p className="readout">
        <b>{current[1]}</b> {unit} {kind === 'bar' ? 'de' : 'à'} {hhmm(current[0])}
        {kind === 'bar' && ` à ${hhmm(current[0] + bucket)}`}
      </p>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" onPointerMove={onMove} onPointerLeave={() => setHover(null)}>
        {[0, 1, 2, 3, 4].map((i) => (
          <g key={i}>
            <line className="grid" x1={LEFT} x2={W - RIGHT} y1={y((max * i) / 4)} y2={y((max * i) / 4)} />
            <text x={LEFT - 6} y={y((max * i) / 4) + 4} textAnchor="end">
              {(max * i) / 4}
            </text>
          </g>
        ))}
        <text x={LEFT} y={H - 4}>
          {hhmm(t0)}
        </text>
        <text x={W - RIGHT} y={H - 4} textAnchor="end">
          {hhmm(t1)}
        </text>
        {kind === 'bar' ? (
          points.map(([t, v], i) => {
            const left = x(t) + (slot - barW) / 2
            const r = Math.min(4, barW / 2, y(0) - y(v))
            return (
              <path
                key={t}
                fill={SERIES}
                opacity={hover === null || hover === i ? 1 : 0.55}
                d={`M${left},${y(0)}V${y(v) + r}Q${left},${y(v)} ${left + r},${y(v)}H${left + barW - r}Q${left + barW},${y(v)} ${left + barW},${y(v) + r}V${y(0)}Z`}
              />
            )
          })
        ) : (
          <>
            <polyline
              fill="none"
              stroke={SERIES}
              strokeWidth={2}
              strokeLinejoin="round"
              strokeLinecap="round"
              points={points.map(([t, v]) => `${x(t)},${y(v)}`).join(' ')}
            />
            {hover !== null && <line className="grid" x1={x(current[0])} x2={x(current[0])} y1={TOP} y2={y(0)} />}
            <circle cx={x(current[0])} cy={y(current[1])} r={4} fill={SERIES} stroke="var(--panel)" strokeWidth={2} />
          </>
        )}
      </svg>
      <details>
        <summary>Tableau</summary>
        <table>
          <thead>
            <tr>
              <th>Heure</th>
              <th>{unit}</th>
            </tr>
          </thead>
          <tbody>
            {points.map(([t, v]) => (
              <tr key={t}>
                <td>{hhmm(t)}</td>
                <td>{v}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  )
}

export function StatsPage({ snap }: { snap: Snapshot | null }) {
  const [data, setData] = useState<StatsHistory | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const load = () =>
      api.statsHistory().then(
        (d) => (setData(d), setFailed(false)),
        () => setFailed(true),
      )
    void load()
    const id = setInterval(() => void load(), 3000)
    return () => clearInterval(id)
  }, [])

  const rows = Object.entries(data?.outcomes ?? {}).map(([name, o]) => {
    const closed = o.true_conflict + o.near + o.false_alert
    return { name, ...o, closed }
  })
  const closed = rows.reduce((n, r) => n + r.closed, 0)
  const falseAlerts = rows.reduce((n, r) => n + r.false_alert, 0)
  const tiles = [
    ['avions suivis', snap?.stats.tracks ?? '–'],
    ['alertes actives', snap?.alerts.filter((a) => a.status !== 'resolved').length ?? '–'],
    ['alertes terminées', closed],
    ['de fausses alertes', closed ? `${Math.round((100 * falseAlerts) / closed)} %` : '–'],
  ]

  return (
    <div className="stats">
      <div>
        {failed && <p className="note">Statistiques indisponibles : le backend ne répond pas.</p>}
        <div className="tiles">
          {tiles.map(([label, value]) => (
            <div className="tile" key={label}>
              <b>{value}</b>
              <span>{label}</span>
            </div>
          ))}
        </div>
        <section>
          <h2>Avions suivis</h2>
          <Chart points={data?.tracks ?? []} bucket={data?.track_bucket_s ?? 60} kind="line" unit="avions" />
        </section>
        <section>
          <h2>Paires en alerte par tranche de 10 min</h2>
          <Chart points={data?.alerts ?? []} bucket={data?.alert_bucket_s ?? 600} kind="bar" unit="paires" />
        </section>
        <section>
          <h2>Devenir des alertes par prédicteur</h2>
          {rows.length === 0 ? (
            <p className="note">Aucune alerte terminée pour l'instant.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Prédicteur</th>
                  <th>Terminées</th>
                  <th>Conflits réels</th>
                  <th>Proches</th>
                  <th>Fausses</th>
                  <th>Taux de fausses</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.name}>
                    <td>{r.name.toUpperCase()}</td>
                    <td>{r.closed}</td>
                    <td>{r.true_conflict}</td>
                    <td>{r.near}</td>
                    <td>{r.false_alert}</td>
                    <td>{Math.round((100 * r.false_alert) / r.closed)} %</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="note">
            Depuis le démarrage du backend. « Proche » : sous 1,5 fois le minimum horizontal, sans perte de
            séparation. Les prédicteurs n'ont pas vu le même trafic : pour les comparer, se fier à l'évaluation
            hors ligne (docs/EVALUATION.md).
          </p>
        </section>
      </div>
    </div>
  )
}
