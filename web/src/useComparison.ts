import { useEffect, useState } from 'react'
import { api } from './api'
import type { Comparison } from './types'

/** Predicted paths of the selected aircraft with the active predictor and a second one (SW-078).
 * Refreshed on every cycle; a response that arrives after the selection changed is dropped. */
export function useComparison(
  trackId: string | null,
  active: string | undefined,
  other: string | null,
  cycleTime: number | undefined,
): Comparison | null {
  const [data, setData] = useState<Comparison | null>(null)
  const wanted = trackId && active && other && other !== active

  useEffect(() => {
    if (!wanted) return
    let stale = false
    api
      .predictions(trackId, [active, other])
      .then((r) => {
        if (!stale) setData({ trackId, active, other, horizons: r.horizons, paths: r.paths })
      })
      .catch(() => {
        if (!stale) setData(null)
      })
    return () => {
      stale = true
    }
  }, [wanted, trackId, active, other, cycleTime])

  return wanted && data?.trackId === trackId && data.active === active && data.other === other ? data : null
}
