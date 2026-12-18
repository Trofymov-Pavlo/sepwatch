// Mirrors backend/src/sepwatch/snapshot.py (schema_version 1)

export type AlertLevel = 'stca' | 'mtcd'
export type AlertStatus = 'new' | 'ongoing' | 'acknowledged' | 'resolved'

export interface Track {
  id: string
  cs: string | null
  lat: number
  lon: number
  fl: number
  gs: number // knots
  hdg: number // degrees true
  vr: number // ft/min
  phase: 'climb' | 'descent' | 'cruise' | 'level_low'
  status: 'confirmed' | 'coasting'
  trail: [number, number][] // [lon, lat]
  lead: [number, number][] // predicted [lon, lat] at 1, 2, 5 min
  unc: [number, number][] | null // p10-p90 corridor up to 5 min, polygon [lon, lat] (gbm only)
}

export interface Alert {
  id: number
  a: string
  b: string
  cs_a: string | null
  cs_b: string | null
  level: AlertLevel
  max_level: AlertLevel
  status: AlertStatus
  t_los: number
  t_cpa: number
  d_h_min_nm: number
  d_v_cpa_ft: number
  d_h_now_nm: number
  d_v_now_ft: number
  cpa_a: [number, number, number] // lon, lat, FL
  cpa_b: [number, number, number]
  probability: number | null
  sep_h_nm: number // horizontal minimum that applies to this pair (zones)
  first_seen: number
  last_seen: number
  outcome: string | null
  observed_min_h_nm: number | null
}

export interface Stats {
  cycle: number
  reports: number
  tracks: number
  timings_ms: Record<string, number>
  outcomes: Record<string, number>
  rejections: Record<string, number>
  credits_left?: number
}

/** GET /api/stats/history: series of the statistics page. Times are unix seconds. */
export interface StatsHistory {
  track_bucket_s: number
  alert_bucket_s: number
  tracks: [number, number][] // bucket start, aircraft tracked
  alerts: [number, number][] // bucket start, pairs in alert
  outcomes: Record<string, { true_conflict: number; near: number; false_alert: number }> // per predictor
}

export interface Snapshot {
  schema_version: number
  t: number
  mode: 'live' | 'replay'
  predictor: string
  tracks: Track[]
  alerts: Alert[]
  stats: Stats
}

export interface ReplayInfo {
  name: string
  start: number
  end: number
  current: number
  speed: number
  paused: boolean
}

/** Airspace zone with its own horizontal separation minimum (SW-056). */
export interface Zone {
  name: string
  sep_h_nm: number
  polygon: [number, number][] // [lon, lat]
}

/** One aircraft, two predictors: predicted paths as [lon, lat, FL] at each horizon (s). */
export interface Comparison {
  trackId: string
  active: string
  other: string
  horizons: number[]
  paths: Record<string, [number, number, number][]>
}

export interface Filters {
  flMin: number
  flMax: number
  search: string
  leaderMin: 1 | 2 | 5
  uncertainty: 'off' | 'focus' | 'all' // focus: selected aircraft and aircraft in conflict
}
