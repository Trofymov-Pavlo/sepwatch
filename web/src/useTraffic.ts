import { useEffect, useRef, useState } from 'react'
import type { Snapshot } from './types'

export type ConnState = 'connecting' | 'open' | 'closed'

export interface Timing {
  /** wall clock (ms) when the snapshot arrived */
  wall: number
  /** simulated seconds per real second, estimated from consecutive snapshots */
  rate: number
  /** simulated gap between the last two snapshots (s) */
  gap: number
}

/** WebSocket feed with automatic reconnection and exponential backoff (SW-071). */
export function useTraffic(): { snap: Snapshot | null; conn: ConnState; timing: Timing } {
  const [state, setState] = useState<{ snap: Snapshot | null; timing: Timing }>({
    snap: null,
    timing: { wall: 0, rate: 1, gap: 10 },
  })
  const [conn, setConn] = useState<ConnState>('connecting')
  const timing = useRef<Timing>({ wall: 0, rate: 1, gap: 10 })

  useEffect(() => {
    let ws: WebSocket | null = null
    let retry = 500
    let timer: number | undefined
    let stopped = false
    let prev: { t: number; wall: number } | null = null

    const connect = () => {
      setConn('connecting')
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}/ws/traffic`)
      ws.onopen = () => {
        retry = 500
        setConn('open')
      }
      ws.onmessage = (ev) => {
        const s = JSON.parse(ev.data as string) as Snapshot
        const wall = performance.now()
        if (prev && s.t > prev.t && s.t - prev.t <= 60 && wall > prev.wall) {
          const gap = s.t - prev.t
          const rate = gap / ((wall - prev.wall) / 1000)
          const smooth = timing.current.rate * 0.6 + Math.min(rate, 200) * 0.4
          timing.current = { wall, rate: smooth, gap }
        } else {
          timing.current = { ...timing.current, gap: 10, wall }
        }
        prev = { t: s.t, wall }
        setState({ snap: s, timing: timing.current })
      }
      ws.onclose = () => {
        setConn('closed')
        if (!stopped) {
          timer = window.setTimeout(connect, retry)
          retry = Math.min(retry * 2, 10_000)
        }
      }
      ws.onerror = () => ws?.close()
    }
    connect()
    return () => {
      stopped = true
      window.clearTimeout(timer)
      ws?.close()
    }
  }, [])

  return { snap: state.snap, conn, timing: state.timing }
}
