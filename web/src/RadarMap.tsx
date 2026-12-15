import { useEffect, useMemo, useState } from 'react'
import DeckGL from '@deck.gl/react'
import { IconLayer, LineLayer, PathLayer, PolygonLayer, ScatterplotLayer, TextLayer } from '@deck.gl/layers'
import type { PickingInfo, MapViewState } from '@deck.gl/core'
import { Map } from 'react-map-gl/maplibre'
import { COMPARE_COLORS } from './colors'
import type { Alert, Comparison, Filters, Snapshot, Track, Zone } from './types'
import type { Timing } from './useTraffic'

const MAP_STYLE = 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json'
export const INITIAL_VIEW: MapViewState = { longitude: 8.2, latitude: 46.8, zoom: 7.3 }

type RGBA = [number, number, number, number]
const C_TRAFFIC: RGBA = [61, 220, 151, 255]
const C_LOW: RGBA = [61, 220, 151, 130]
const C_MTCD: RGBA = [255, 170, 0, 255]
const C_STCA: RGBA = [255, 59, 48, 255]
const C_SELECTED: RGBA = [255, 255, 255, 255]

const ARROW = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">' +
    '<path d="M32 4 L44 52 L32 44 L20 52 Z" fill="white"/></svg>',
)}`
const ICON = { url: ARROW, width: 64, height: 64, mask: true }
const AIRPORTS: { icao: string; pos: [number, number] }[] = [
  { icao: 'LSZH', pos: [8.5492, 47.4647] },
  { icao: 'LSGG', pos: [6.109, 46.2381] },
  { icao: 'LFSB', pos: [7.5292, 47.59] },
  { icao: 'LSZB', pos: [7.4971, 46.9141] },
  { icao: 'LSZA', pos: [8.9106, 46.0040] },
  { icao: 'LSGS', pos: [7.3267, 46.2196] },
]

const LEADER_INDEX = { 1: 0, 2: 1, 5: 2 } as const

/** Position moved along its velocity for `dt` simulated seconds (smooth display between cycles). */
function deadReckon(lon: number, lat: number, gsKt: number, hdg: number, dt: number): [number, number] {
  const d = gsKt * 0.514444 * dt
  const r = (hdg * Math.PI) / 180
  const dLat = (d * Math.cos(r)) / 111_320
  const dLon = (d * Math.sin(r)) / (111_320 * Math.cos((lat * Math.PI) / 180))
  return [lon + dLon, lat + dLat]
}

function useAnimationClock(): number {
  const [now, setNow] = useState(() => performance.now())
  useEffect(() => {
    let id = 0
    const loop = () => {
      setNow(performance.now())
      id = requestAnimationFrame(loop)
    }
    id = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(id)
  }, [])
  return now
}

interface Props {
  snap: Snapshot | null
  timing: Timing
  filters: Filters
  selectedTrack: string | null
  selectedAlert: number | null
  comparison: Comparison | null
  zones: Zone[]
  viewState: MapViewState
  onViewState: (v: MapViewState) => void
  onSelectTrack: (id: string | null) => void
}

const hexToRgb = (h: string): [number, number, number] => [
  parseInt(h.slice(1, 3), 16),
  parseInt(h.slice(3, 5), 16),
  parseInt(h.slice(5, 7), 16),
]

/** Dashed polyline as short segments (every other fifth of each leg is drawn). */
function dashed(path: [number, number][]): { from: [number, number]; to: [number, number] }[] {
  const out: { from: [number, number]; to: [number, number] }[] = []
  const parts = 6
  for (let i = 0; i + 1 < path.length; i++) {
    const [a, b] = [path[i], path[i + 1]]
    for (let k = 0; k < parts; k += 2) {
      const [s, e] = [k / parts, (k + 1) / parts]
      out.push({
        from: [a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s],
        to: [a[0] + (b[0] - a[0]) * e, a[1] + (b[1] - a[1]) * e],
      })
    }
  }
  return out
}

interface DisplayTrack extends Track {
  pos: [number, number]
  shift: [number, number]
  level: 'stca' | 'mtcd' | null
}

export function RadarMap(p: Props) {
  const now = useAnimationClock()
  const { snap, timing, filters } = p

  const alertLevel = useMemo(() => {
    const m = new globalThis.Map<string, 'stca' | 'mtcd'>()
    for (const a of snap?.alerts ?? []) {
      if (a.status === 'resolved') continue
      for (const id of [a.a, a.b]) if (m.get(id) !== 'stca') m.set(id, a.level)
    }
    return m
  }, [snap])

  const visible = useMemo(() => {
    const q = filters.search.trim().toUpperCase()
    return (snap?.tracks ?? []).filter(
      (t) =>
        (t.fl >= filters.flMin && t.fl <= filters.flMax) ||
        alertLevel.has(t.id) ||
        (q !== '' && (t.cs ?? '').includes(q)),
    )
  }, [snap, filters, alertLevel])

  // simulated seconds elapsed since the snapshot, capped to one cycle
  const dt = Math.min(((now - timing.wall) / 1000) * timing.rate, timing.gap * 1.2)

  const tracks: DisplayTrack[] = visible.map((t) => {
    const pos = deadReckon(t.lon, t.lat, t.gs, t.hdg, dt)
    return { ...t, pos, shift: [pos[0] - t.lon, pos[1] - t.lat], level: alertLevel.get(t.id) ?? null }
  })

  const colorOf = (t: DisplayTrack): RGBA =>
    t.id === p.selectedTrack
      ? C_SELECTED
      : t.level === 'stca'
        ? C_STCA
        : t.level === 'mtcd'
          ? C_MTCD
          : t.fl < 100
            ? C_LOW
            : C_TRAFFIC
  const blink = Math.floor(now / 400) % 2 === 0
  const q = filters.search.trim().toUpperCase()

  const alerts: Alert[] = (snap?.alerts ?? []).filter((a) => a.status !== 'resolved')
  const byId = new globalThis.Map(tracks.map((t) => [t.id, t]))
  const alertColor = (a: Alert): RGBA => (a.level === 'stca' ? C_STCA : C_MTCD)
  const leaderIdx = LEADER_INDEX[filters.leaderMin]

  const cones = tracks.filter(
    (t) =>
      t.unc !== null &&
      (filters.uncertainty === 'all' ||
        (filters.uncertainty === 'focus' && (t.level !== null || t.id === p.selectedTrack))),
  )

  // predicted paths of the selected aircraft with two predictors, glued to its symbol (SW-078)
  const sel = p.comparison ? byId.get(p.comparison.trackId) : undefined
  const compare = (() => {
    if (!p.comparison || !sel) return null
    const anchored = (name: string): [number, number][] => {
      const path = p.comparison?.paths[name] ?? []
      if (path.length === 0) return []
      const [dx, dy] = [sel.pos[0] - path[0][0], sel.pos[1] - path[0][1]]
      return path.map(([lon, lat]) => [lon + dx, lat + dy])
    }
    return { active: anchored(p.comparison.active), other: anchored(p.comparison.other), c: p.comparison }
  })()
  const markerAt = (path: [number, number][], name: string, color: string) =>
    [120, 300].flatMap((h) => {
      const k = compare?.c.horizons.indexOf(h) ?? -1
      return k >= 0 && path[k] ? [{ pos: path[k], color: hexToRgb(color), name, h }] : []
    })

  const layers = [
    // zones with their own separation minimum (SW-056)
    new PolygonLayer<Zone>({
      id: 'zones',
      data: p.zones,
      getPolygon: (z) => z.polygon,
      getFillColor: [90, 140, 200, 18],
      getLineColor: [90, 140, 200, 120],
      getLineWidth: 1,
      lineWidthUnits: 'pixels',
    }),
    new TextLayer<Zone>({
      id: 'zone-labels',
      data: p.zones,
      getPosition: (z) => {
        const lat = Math.max(...z.polygon.map((pt) => pt[1]))
        const lon = z.polygon.reduce((s, pt) => s + pt[0], 0) / z.polygon.length
        return [lon, lat]
      },
      getText: (z) => `${z.name.replace(/ \(.*\)$/, '')} · ${z.sep_h_nm} NM`,
      getColor: [120, 165, 220, 220],
      getSize: 10,
      getPixelOffset: [0, -8],
      fontFamily: 'ui-monospace, Menlo, monospace',
      characterSet: 'auto',
    }),
    new PolygonLayer<DisplayTrack>({
      id: 'uncertainty',
      data: cones,
      getPolygon: (t) => (t.unc ?? []).map(([lon, lat]) => [lon + t.shift[0], lat + t.shift[1]]),
      getFillColor: (t) => {
        const c = colorOf(t)
        return [c[0], c[1], c[2], 28]
      },
      getLineColor: (t) => {
        const c = colorOf(t)
        return [c[0], c[1], c[2], 90]
      },
      getLineWidth: 1,
      lineWidthUnits: 'pixels',
      updateTriggers: { getPolygon: now, getFillColor: [p.selectedTrack, alertLevel], getLineColor: [p.selectedTrack, alertLevel] },
    }),
    new ScatterplotLayer<(typeof AIRPORTS)[number]>({
      id: 'airports',
      data: AIRPORTS,
      getPosition: (a) => a.pos,
      getRadius: 4,
      radiusUnits: 'pixels',
      stroked: true,
      filled: false,
      getLineColor: [120, 150, 160, 200],
      lineWidthMinPixels: 1.5,
    }),
    new TextLayer<(typeof AIRPORTS)[number]>({
      id: 'airport-labels',
      data: AIRPORTS,
      getPosition: (a) => a.pos,
      getText: (a) => a.icao,
      getColor: [120, 150, 160, 220],
      getSize: 10,
      getPixelOffset: [0, 12],
      fontFamily: 'ui-monospace, Menlo, monospace',
    }),
    new PathLayer<DisplayTrack>({
      id: 'trails',
      data: tracks,
      getPath: (t) => [...t.trail, [t.pos[0], t.pos[1]]],
      getColor: (t) => {
        const c = colorOf(t)
        return [c[0], c[1], c[2], 70]
      },
      getWidth: 1.5,
      widthUnits: 'pixels',
      updateTriggers: { getPath: now, getColor: [p.selectedTrack, alertLevel] },
    }),
    new LineLayer<DisplayTrack>({
      id: 'leaders',
      data: tracks,
      getSourcePosition: (t) => t.pos,
      getTargetPosition: (t) => {
        const l = t.lead[leaderIdx]
        return [l[0] + t.shift[0], l[1] + t.shift[1]]
      },
      getColor: (t) => {
        const c = colorOf(t)
        return [c[0], c[1], c[2], 160]
      },
      getWidth: 1,
      updateTriggers: { getSourcePosition: now, getTargetPosition: [now, leaderIdx] },
    }),
    // conflicts: link between the pair, predicted paths to the CPA, CPA markers
    new LineLayer<Alert>({
      id: 'conflict-links',
      data: alerts,
      getSourcePosition: (a) => byId.get(a.a)?.pos ?? [a.cpa_a[0], a.cpa_a[1]],
      getTargetPosition: (a) => byId.get(a.b)?.pos ?? [a.cpa_b[0], a.cpa_b[1]],
      getColor: (a) => (a.level === 'stca' && a.status !== 'acknowledged' && !blink ? [0, 0, 0, 0] : alertColor(a)),
      getWidth: 2,
      updateTriggers: { getSourcePosition: now, getTargetPosition: now, getColor: blink },
    }),
    new LineLayer<{ from: [number, number]; to: [number, number]; a: Alert }>({
      id: 'conflict-paths',
      data: alerts.flatMap((a) =>
        [
          [a.a, a.cpa_a],
          [a.b, a.cpa_b],
        ].flatMap(([id, cpa]) => {
          const t = byId.get(id as string)
          const c = cpa as Alert['cpa_a']
          return t ? [{ from: t.pos, to: [c[0], c[1]] as [number, number], a }] : []
        }),
      ),
      getSourcePosition: (d) => d.from,
      getTargetPosition: (d) => d.to,
      getColor: (d) => {
        const c = alertColor(d.a)
        return [c[0], c[1], c[2], 110]
      },
      getWidth: 1,
    }),
    new ScatterplotLayer<Alert>({
      id: 'cpa',
      data: alerts,
      getPosition: (a) => [(a.cpa_a[0] + a.cpa_b[0]) / 2, (a.cpa_a[1] + a.cpa_b[1]) / 2],
      getRadius: (a) => (a.sep_h_nm / 2) * 1852, // half of the minimum that applies to the pair
      radiusUnits: 'meters',
      stroked: true,
      filled: false,
      getLineColor: (a) => alertColor(a),
      lineWidthMinPixels: 1,
    }),
    new TextLayer<Alert>({
      id: 'cpa-label',
      data: alerts,
      getPosition: (a) => [(a.cpa_a[0] + a.cpa_b[0]) / 2, (a.cpa_a[1] + a.cpa_b[1]) / 2],
      getText: (a) =>
        `${Math.round(a.t_los)}s · ${a.d_h_min_nm.toFixed(1)}NM` +
        (a.probability !== null ? ` · P${Math.round(a.probability * 100)}%` : ''),
      getColor: (a) => alertColor(a),
      getSize: 11,
      getPixelOffset: [0, -14],
      fontFamily: 'ui-monospace, Menlo, monospace',
      characterSet: 'auto', // the default set has no '·'
    }),
    ...(compare
      ? [
          new PathLayer<[number, number][]>({
            id: 'compare-active',
            data: [compare.active],
            getPath: (d) => d,
            getColor: [...hexToRgb(COMPARE_COLORS.active), 230],
            getWidth: 2.5,
            widthUnits: 'pixels',
            updateTriggers: { getPath: now },
          }),
          new LineLayer<{ from: [number, number]; to: [number, number] }>({
            id: 'compare-other',
            data: dashed(compare.other),
            getSourcePosition: (d) => d.from,
            getTargetPosition: (d) => d.to,
            getColor: [...hexToRgb(COMPARE_COLORS.other), 230],
            getWidth: 2.5,
            updateTriggers: { getSourcePosition: now, getTargetPosition: now },
          }),
          new ScatterplotLayer<ReturnType<typeof markerAt>[number]>({
            id: 'compare-markers',
            data: [
              ...markerAt(compare.active, compare.c.active, COMPARE_COLORS.active),
              ...markerAt(compare.other, compare.c.other, COMPARE_COLORS.other),
            ],
            getPosition: (d) => d.pos,
            getRadius: 4,
            radiusUnits: 'pixels',
            getFillColor: (d) => [...d.color, 255],
            updateTriggers: { getPosition: now },
          }),
          new TextLayer<ReturnType<typeof markerAt>[number]>({
            id: 'compare-labels',
            data: [
              ...markerAt(compare.active, compare.c.active, COMPARE_COLORS.active),
              ...markerAt(compare.other, compare.c.other, COMPARE_COLORS.other),
            ].filter((d) => d.h === 300),
            getPosition: (d) => d.pos,
            getText: (d) => d.name.toUpperCase(),
            getColor: (d) => [...d.color, 255],
            getSize: 11,
            getPixelOffset: [8, -8],
            getTextAnchor: 'start',
            fontFamily: 'ui-monospace, Menlo, monospace',
            updateTriggers: { getPosition: now },
          }),
        ]
      : []),
    new IconLayer<DisplayTrack>({
      id: 'aircraft',
      data: tracks,
      getIcon: () => ICON,
      getPosition: (t) => t.pos,
      getAngle: (t) => -t.hdg,
      getSize: (t) => (t.id === p.selectedTrack ? 22 : 16),
      getColor: (t) => colorOf(t),
      pickable: true,
      updateTriggers: { getPosition: now, getColor: [p.selectedTrack, alertLevel], getSize: p.selectedTrack },
    }),
    new TextLayer<DisplayTrack>({
      id: 'labels',
      data: tracks.filter((t) => t.fl >= 100 || t.level || t.id === p.selectedTrack || (q && (t.cs ?? '').includes(q))),
      getPosition: (t) => t.pos,
      getText: (t) => {
        const trend = t.vr > 300 ? '↑' : t.vr < -300 ? '↓' : '='
        return `${t.cs ?? t.id}\n${String(t.fl).padStart(3, '0')}${trend} ${t.gs}`
      },
      getColor: (t) => colorOf(t),
      getSize: 11,
      getTextAnchor: 'start',
      getAlignmentBaseline: 'top',
      getPixelOffset: [10, 6],
      fontFamily: 'ui-monospace, Menlo, monospace',
      characterSet: 'auto',
      updateTriggers: { getPosition: now, getColor: [p.selectedTrack, alertLevel] },
    }),
  ]

  return (
    <DeckGL
      viewState={p.viewState}
      onViewStateChange={(e) => p.onViewState(e.viewState as MapViewState)}
      controller
      layers={layers}
      onClick={(info: PickingInfo<DisplayTrack>) => p.onSelectTrack(info.object?.id ?? null)}
      getCursor={({ isHovering }) => (isHovering ? 'pointer' : 'grab')}
    >
      <Map mapStyle={MAP_STYLE} attributionControl={{ compact: true }} />
    </DeckGL>
  )
}
