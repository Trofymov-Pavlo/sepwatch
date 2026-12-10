import type { ReplayInfo } from './types'

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`)
  return (await r.json()) as T
}

export const api = {
  replay: () => req<ReplayInfo>('/api/replay'),
  replayControl: (action: 'play' | 'pause' | 'speed' | 'seek', value?: number) =>
    req<ReplayInfo>('/api/replay/control', {
      method: 'POST',
      body: JSON.stringify({ action, value }),
    }),
  predictor: () => req<{ active: string; available: string[] }>('/api/predictor'),
  setPredictor: (name: string) =>
    req<{ active: string }>('/api/predictor', { method: 'POST', body: JSON.stringify({ name }) }),
  ack: (id: number) => req<{ ok: boolean }>(`/api/alerts/${id}/ack`, { method: 'POST' }),
}
