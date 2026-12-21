import { useEffect, useState } from 'react'
import { FlyToInterpolator, type MapViewState } from '@deck.gl/core'
import { RadarMap } from './RadarMap'
import { AlertPanel, FilterPanel, ReplayBar, TopBar, TrackPanel } from './Panels'
import { api, publicReplay, type Reference } from './api'
import { StatsPage } from './Stats'
import type { Alert, Filters, Zone } from './types'
import { useComparison } from './useComparison'
import { useTraffic } from './useTraffic'

const INITIAL_VIEW: MapViewState = { longitude: 8.2, latitude: 46.8, zoom: 7.3 }

export default function App() {
  const { snap, conn, timing } = useTraffic()
  const [paused, setPaused] = useState(false)
  const [filters, setFilters] = useState<Filters>({ flMin: 0, flMax: 450, search: '', leaderMin: 2, uncertainty: 'focus' })
  const [selectedTrack, setSelectedTrack] = useState<string | null>(null)
  const [selectedAlert, setSelectedAlert] = useState<number | null>(null)
  const [reference, setReference] = useState<Reference | null>(null)
  const [zones, setZones] = useState<Zone[]>([])
  const [compareWith, setCompareWith] = useState<string | null>(null)
  const [viewState, setViewState] = useState<MapViewState>(INITIAL_VIEW)
  const [showStats, setShowStats] = useState(false)

  useEffect(() => {
    api.reference().then(setReference).catch(() => setReference(null))
    api.zones().then((r) => setZones(r.zones)).catch(() => setZones([]))
  }, [])

  const track = snap?.tracks.find((t) => t.id === selectedTrack) ?? null
  const comparison = useComparison(selectedTrack, snap?.predictor, compareWith, snap?.t)

  const focusAlert = (a: Alert) => {
    setSelectedAlert(a.id)
    const lon = (a.cpa_a[0] + a.cpa_b[0]) / 2
    const lat = (a.cpa_a[1] + a.cpa_b[1]) / 2
    setViewState({
      ...viewState,
      longitude: lon,
      latitude: lat,
      zoom: 8.5,
      transitionDuration: 800,
      transitionInterpolator: new FlyToInterpolator(),
    } as MapViewState)
  }

  return (
    <div className="app">
      <TopBar snap={snap} conn={conn} showStats={showStats} onToggleStats={() => setShowStats((v) => !v)} />
      <main>
        {showStats && <StatsPage snap={snap} />}
        <div className="map">
          <RadarMap
            snap={snap}
            timing={paused ? { ...timing, rate: 0 } : timing}
            filters={filters}
            selectedTrack={selectedTrack}
            selectedAlert={selectedAlert}
            comparison={comparison}
            reference={reference}
            zones={zones}
            viewState={viewState}
            onViewState={setViewState}
            onSelectTrack={setSelectedTrack}
          />
          {conn !== 'open' && <div className="overlay" role="status">
            {conn === 'connecting' ? 'Connexion au radar…' : 'Connexion interrompue, reconnexion…'}
          </div>}
          <div className="disclaimer">Projet personnel, aucun usage opérationnel</div>
        </div>
        <aside>
          <AlertPanel alerts={snap?.alerts ?? []} selected={selectedAlert} onSelect={focusAlert} />
          {track && (
            <TrackPanel
              track={track}
              active={snap?.predictor}
              compareWith={compareWith}
              onCompare={setCompareWith}
              comparison={comparison}
              onClose={() => setSelectedTrack(null)}
            />
          )}
          <FilterPanel filters={filters} onChange={setFilters} />
        </aside>
      </main>
      {!publicReplay && snap?.mode === 'replay' && <ReplayBar simT={snap.t} onPause={setPaused} />}
    </div>
  )
}
