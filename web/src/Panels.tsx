import { Fragment, useEffect, useState } from 'react'
import { api, publicReplay } from './api'
import { COMPARE_COLORS } from './colors'
import type { Alert, Comparison, Filters, ReplayInfo, Snapshot, Track } from './types'
import type { ConnState } from './useTraffic'

const fmtTime = (t: number) => new Date(t * 1000).toISOString().slice(11, 19) + 'Z'
const fmtSecs = (s: number) => (s < 60 ? `${Math.round(s)}s` : `${Math.floor(s / 60)}m${String(Math.round(s % 60)).padStart(2, '0')}`)

// ------------------------------------------------------------------ top bar
export function TopBar({
  snap,
  conn,
  showStats,
  onToggleStats,
}: {
  snap: Snapshot | null
  conn: ConnState
  showStats: boolean
  onToggleStats: () => void
}) {
  const [pred, setPred] = useState<{ active: string; available: string[] } | null>(null)
  useEffect(() => {
    api.predictor().then(setPred).catch(() => setPred(null))
  }, [conn])
  const change = async (name: string) => {
    const r = await api.setPredictor(name)
    setPred((p) => (p ? { ...p, active: r.active } : p))
  }
  const s = snap?.stats
  return (
    <header className="topbar">
      <div className="brand">
        <span className="logo">◎</span> SepWatch
        <span className="sub">STCA / MTCD · espace aérien suisse</span>
      </div>
      <div className="kpis">
        <button onClick={onToggleStats}>{showStats ? 'Radar' : 'Statistiques'}</button>
        <span className={`conn ${conn}`}>{conn === 'open' ? '● connecté' : conn === 'connecting' ? '○ connexion…' : '✕ déconnecté'}</span>
        {snap && (
          <>
            <span className="badge">{publicReplay ? 'DÉMO · SYNTHÉTIQUE' : snap.mode === 'live' ? 'LIVE' : 'REPLAY'}</span>
            <span className="clock">{fmtTime(snap.t)}</span>
            <span>{s?.tracks} pistes</span>
            <span title="durée du cycle backend">{s?.timings_ms.total?.toFixed(0)} ms</span>
            {s?.credits_left !== undefined && <span>{s.credits_left} crédits</span>}
          </>
        )}
        {pred && (
          <label className="pred">
            prédicteur
            <select disabled={publicReplay} value={pred.active} onChange={(e) => void change(e.target.value)}>
              {pred.available.map((n) => (
                <option key={n} value={n}>
                  {n.toUpperCase()}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
    </header>
  )
}

// ------------------------------------------------------------------ alerts
export function AlertPanel({
  alerts,
  selected,
  onSelect,
}: {
  alerts: Alert[]
  selected: number | null
  onSelect: (a: Alert) => void
}) {
  const sorted = [...alerts].sort(
    (x, y) => Number(x.status === 'resolved') - Number(y.status === 'resolved') || x.t_los - y.t_los,
  )
  return (
    <section className="panel alerts">
      <h2>
        Alertes <span className="count">{alerts.filter((a) => a.status !== 'resolved').length}</span>
      </h2>
      {sorted.length === 0 && <p className="empty">Aucun conflit prévu dans les 10 prochaines minutes.</p>}
      <ul>
        {sorted.map((a) => (
          <li
            key={a.id}
            className={`alert ${a.level} ${a.status} ${a.id === selected ? 'selected' : ''}`}
            onClick={() => onSelect(a)}
          >
            <div className="row1">
              <span className="lvl">{a.level.toUpperCase()}</span>
              <span className="pair">
                {a.cs_a ?? a.a} × {a.cs_b ?? a.b}
              </span>
              <span className="tlos">{a.status === 'resolved' ? 'résolue' : a.t_los <= 0 ? 'PERTE' : `dans ${fmtSecs(a.t_los)}`}</span>
            </div>
            <div className="row2">
              <span>CPA {a.d_h_min_nm.toFixed(1)} NM / {a.d_v_cpa_ft} ft</span>
              <span>actuel {a.d_h_now_nm.toFixed(1)} NM</span>
              {a.probability !== null && <span>P={Math.round(a.probability * 100)}%</span>}
              {!publicReplay && (a.status === 'new' || a.status === 'ongoing') && (
                <button
                  onClick={(e) => {
                    e.stopPropagation()
                    void api.ack(a.id)
                  }}
                >
                  ACK
                </button>
              )}
              {a.status === 'acknowledged' && <span className="acked">✓ acquittée</span>}
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

// ------------------------------------------------------------------ track details
/** Distance in NM between the two predicted paths at horizon `h` seconds. */
function gapNm(c: Comparison, h: number): number | null {
  const k = c.horizons.indexOf(h)
  const a = c.paths[c.active]?.[k]
  const b = c.paths[c.other]?.[k]
  if (!a || !b) return null
  const dy = (a[1] - b[1]) * 111_320
  const dx = (a[0] - b[0]) * 111_320 * Math.cos((a[1] * Math.PI) / 180)
  return Math.hypot(dx, dy) / 1852
}

export function TrackPanel({
  track,
  active,
  compareWith,
  onCompare,
  comparison,
  onClose,
}: {
  track: Track
  active: string | undefined
  compareWith: string | null
  onCompare: (name: string | null) => void
  comparison: Comparison | null
  onClose: () => void
}) {
  const [available, setAvailable] = useState<string[]>([])
  useEffect(() => {
    api.predictor().then((p) => setAvailable(p.available)).catch(() => setAvailable([]))
  }, [])
  const choices = available.filter((n) => n !== active)
  return (
    <section className="panel track">
      <h2>
        {track.cs ?? track.id} <button onClick={onClose}>×</button>
      </h2>
      <dl>
        <dt>ICAO24</dt>
        <dd>{track.id}</dd>
        <dt>Niveau</dt>
        <dd>FL{String(track.fl).padStart(3, '0')}</dd>
        <dt>Vitesse sol</dt>
        <dd>{track.gs} kt</dd>
        <dt>Route</dt>
        <dd>{Math.round(track.hdg)}°</dd>
        <dt>Vario</dt>
        <dd>{track.vr > 0 ? '+' : ''}{track.vr} ft/min</dd>
        <dt>Phase</dt>
        <dd>{track.phase}</dd>
        <dt>Statut</dt>
        <dd>{track.status}</dd>
      </dl>
      <label className="compare" title="Superpose la trajectoire prévue par un second prédicteur">
        Comparer avec
        <select value={compareWith && compareWith !== active ? compareWith : ''} onChange={(e) => onCompare(e.target.value || null)}>
          <option value="">aucun</option>
          {choices.map((n) => (
            <option key={n} value={n}>
              {n.toUpperCase()}
            </option>
          ))}
        </select>
      </label>
      {comparison && (
        <>
          <p className="legend">
            <span style={{ color: COMPARE_COLORS.active }}>━━ {comparison.active.toUpperCase()}</span>{' '}
            <span style={{ color: COMPARE_COLORS.other }}>╌╌ {comparison.other.toUpperCase()}</span>
          </p>
          <dl>
            {[120, 300].map((h) => {
              const g = gapNm(comparison, h)
              return g === null ? null : (
                <Fragment key={h}>
                  <dt>Écart à {h / 60} min</dt>
                  <dd>{g.toFixed(1)} NM</dd>
                </Fragment>
              )
            })}
          </dl>
        </>
      )}
    </section>
  )
}

// ------------------------------------------------------------------ filters
export function FilterPanel({ filters, onChange }: { filters: Filters; onChange: (f: Filters) => void }) {
  return (
    <section className="panel filters">
      <h2>Filtres</h2>
      <label>
        FL min <input type="number" value={filters.flMin} step={10} onChange={(e) => onChange({ ...filters, flMin: Number(e.target.value) })} />
      </label>
      <label>
        FL max <input type="number" value={filters.flMax} step={10} onChange={(e) => onChange({ ...filters, flMax: Number(e.target.value) })} />
      </label>
      <label>
        Recherche <input type="text" placeholder="indicatif" value={filters.search} onChange={(e) => onChange({ ...filters, search: e.target.value })} />
      </label>
      <label>
        Vecteur vitesse
        <select value={filters.leaderMin} onChange={(e) => onChange({ ...filters, leaderMin: Number(e.target.value) as Filters['leaderMin'] })}>
          <option value={1}>1 min</option>
          <option value={2}>2 min</option>
          <option value={5}>5 min</option>
        </select>
      </label>
      <label title="Couloir p10–p90 prévu à 5 min (prédicteur GBM avec quantiles)">
        Incertitude
        <select value={filters.uncertainty} onChange={(e) => onChange({ ...filters, uncertainty: e.target.value as Filters['uncertainty'] })}>
          <option value="off">aucune</option>
          <option value="focus">sélection et conflits</option>
          <option value="all">tous</option>
        </select>
      </label>
    </section>
  )
}

// ------------------------------------------------------------------ replay
const SPEEDS = [1, 5, 10, 30, 60]

export function ReplayBar({ simT, onPause }: { simT: number, onPause: (paused: boolean) => void }) {
  const [info, setInfo] = useState<ReplayInfo | null>(null)
  const [drag, setDrag] = useState<number | null>(null)
  useEffect(() => {
    api.replay().then(setInfo).catch(() => setInfo(null))
  }, [])
  useEffect(() => onPause(info?.paused ?? false), [info?.paused, onPause])
  const [failed, setFailed] = useState(false)
  if (!info) return null
  const cur = drag ?? simT
  const act = async (a: 'play' | 'pause' | 'speed' | 'seek', v?: number) => {
    try {
      setInfo(await api.replayControl(a, v))
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }
  const seek = () => {
    if (drag !== null) void act('seek', drag).finally(() => setDrag(null))
  }
  return (
    <footer className="replay">
      <button className="play" aria-label={info.paused ? 'Reprendre' : 'Pause'} onClick={() => void act(info.paused ? 'play' : 'pause')}>
        {info.paused ? '▶' : '❚❚'}
      </button>
      <div className="speeds">
        {SPEEDS.map((s) => (
          <button key={s} className={info.speed === s ? 'on' : ''} onClick={() => void act('speed', s)}>
            ×{s}
          </button>
        ))}
      </div>
      <span className="clock">{fmtTime(cur)}</span>
      <input
        type="range"
        min={info.start}
        max={info.end}
        step={10}
        value={cur}
        onChange={(e) => setDrag(Number(e.target.value))}
        aria-label="Position dans le rejeu"
        aria-valuetext={fmtTime(cur)}
        onPointerUp={seek}
        onPointerCancel={() => setDrag(null)}
        onKeyUp={seek}
      />
      {failed ? <span role="alert">Commande échouée</span> : <span className="muted">{info.name}</span>}
    </footer>
  )
}
