import type { FeatureCollection, Point, Polygon } from 'geojson'
import type { ReplayInfo, StatsHistory, Zone } from './types'

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`)
  return (await r.json()) as T
}

export type Reference = FeatureCollection<Point | Polygon, { icao?: string; iso3?: string }>

export const publicReplay = import.meta.env.VITE_PUBLIC_REPLAY === 'true'

export const api = {
  reference: () => req<Reference>('/api/reference'),
  replay: () => req<ReplayInfo>('/api/replay'),
  replayControl: (action: 'play' | 'pause' | 'speed' | 'seek', value?: number) =>
    req<ReplayInfo>('/api/replay/control', {
      method: 'POST',
      body: JSON.stringify({ action, value }),
    }),
  predictor: () => req<{ active: string; available: string[] }>('/api/predictor'),
  setPredictor: (name: string) =>
    req<{ active: string }>('/api/predictor', { method: 'POST', body: JSON.stringify({ name }) }),
  statsHistory: () => req<StatsHistory>('/api/stats/history'),
  zones: () => req<{ default_sep_h_nm: number; zones: Zone[] }>('/api/zones'),
  predictions: (id: string, names: string[]) =>
    req<{ t: number; horizons: number[]; paths: Record<string, [number, number, number][]> }>(
      `/api/tracks/${id}/predictions?${names.map((n) => `names=${encodeURIComponent(n)}`).join('&')}`,
    ),
  ack: (id: number) => req<{ ok: boolean }>(`/api/alerts/${id}/ack`, { method: 'POST' }),
}
