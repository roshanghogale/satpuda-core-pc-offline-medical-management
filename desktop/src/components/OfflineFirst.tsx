/** Offline-first (engine: core/offline_first): the sync badge in the top bar, and the
 *  switch-over an Online PC makes by itself on its first start of this version. */
import { useEffect, useRef, useState } from 'react'
import { getApiBase } from '../api'
import { copyFigures, timeLeftText, type CopyFigures } from '../wholesale/mode'

type OfStatus = {
  ok?: boolean
  active?: boolean
  registered?: boolean
  noted?: number
  waiting?: number
  stock_moves_waiting?: number
  flagged?: number
  device_no?: string | null
  server_last_seq?: string | null
  last_push_at?: string | null
  last_pull_at?: string | null
  last_error?: string | null
  last_error_at?: string | null
  numbers_left?: Record<string, number>
  worker_alive?: boolean
}

async function getJ<T>(path: string): Promise<T> {
  const res = await fetch(`${getApiBase()}${path}`)
  return (await res.json()) as T
}

async function postJ<T>(path: string, body: unknown = {}): Promise<T> {
  const res = await fetch(`${getApiBase()}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return (await res.json()) as T
}

function ago(iso?: string | null): string {
  if (!iso) return 'never'
  const t = Date.parse(iso)
  if (!Number.isFinite(t)) return '—'
  const s = Math.max(0, Math.round((Date.now() - t) / 1000))
  if (s < 60) return `${s}s ago`
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  return `${Math.round(s / 3600)} h ago`
}

export function OfflineFirstPill() {
  const [st, setSt] = useState<OfStatus | null>(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    let alive = true
    const load = () =>
      void getJ<OfStatus>('/api/offline-first/status')
        .then((s) => alive && setSt(s))
        .catch(() => undefined)
    load()
    const id = window.setInterval(load, 8000)
    return () => {
      alive = false
      window.clearInterval(id)
    }
  }, [])

  if (!st?.registered) {
    return <span className="mainnav-sync mainnav-sync-offline">This PC only</span>
  }
  const waiting = (st.noted || 0) + (st.waiting || 0) + (st.stock_moves_waiting || 0)
  const errRecent =
    st.last_error && st.last_error_at && Date.now() - Date.parse(st.last_error_at) < 60_000
  // The server refuses this build (server appBuildGate, owner 19 Nov 2026): not "no internet".
  const updateNeeded = !!(errRecent && String(st.last_error).includes('update_required'))
  const label = updateNeeded
    ? 'Update the app to send bills'
    : st.flagged
    ? `Sync: ${st.flagged} to check`
    : errRecent
      ? waiting
        ? `No internet · ${waiting} saved here`
        : 'No internet · all saved here'
      : waiting
        ? `Sending ${waiting}…`
        : 'Synced'
  const cls = st.flagged || errRecent ? 'mainnav-sync-offline' : 'mainnav-sync-online'
  return (
    <span className="mainnav-sync-wrap" style={{ position: 'relative' }}>
      <button
        type="button"
        className={`mainnav-sync ${cls}`}
        style={{ cursor: 'pointer' }}
        // The pill may be cut short on a narrow window: the whole status is in the tooltip.
        title={`${label}. Sync: this PC works on its own copy and keeps it in step with the server`}
        onClick={() => setOpen((v) => !v)}
      >
        {label}
      </button>
      {open ? (
        <div className="offline-first-pop" role="dialog" aria-label="Sync details">
          <div><b>This PC</b></div>
          <div>Last sent: {ago(st.last_push_at)} · last received: {ago(st.last_pull_at)}</div>
          <div>
            Waiting to send: {waiting} {waiting ? '(kept on this PC until the server has them)' : ''}
          </div>
          {st.flagged ? (
            <div style={{ color: 'var(--danger, #c0392b)' }}>
              {st.flagged} record(s) need a look (kept on the server, nothing lost).
            </div>
          ) : null}
          {updateNeeded ? (
            <div style={{ color: 'var(--danger, #c0392b)' }}>
              {String(st.last_error).replace(/^.*update_required:\s*/, '')} Open Settings, Data &amp;
              System, App Updates.
            </div>
          ) : errRecent ? (
            <div className="muted">Last try: {st.last_error}</div>
          ) : null}
          <div style={{ marginTop: 8, display: 'flex', gap: 8 }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => void postJ('/api/offline-first/sync-now')}
            >
              Sync now
            </button>
            <button type="button" className="btn btn-neutral btn-sm" onClick={() => setOpen(false)}>
              Close
            </button>
          </div>
        </div>
      ) : null}
    </span>
  )
}

type Progress = { running?: boolean; steps?: string[]; result?: unknown; error?: string | null; copy?: unknown }

/** The bar for a store copy: the engine's real figures (records copied of the server's
 *  total, time left), on the offline-first switch and Settings > Online -> Offline. */
export function CopyProgressBar({ pct, label, etaS, secs }: { pct: number; label: string; etaS?: number | null; secs?: number }) {
  const left = timeLeftText(etaS)
  return (
    <div className="of-progress" aria-label="Progress">
      <div className="of-progress-bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <div className="of-progress-fill" style={{ width: `${pct}%` }} />
      </div>
      <div className="of-progress-text">
        <b>{pct}%</b>
        <span>{label || 'Starting…'}</span>
        <span className="muted">
          {left ? `${left} · ` : ''}
          {secs != null ? `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}` : ''}
        </span>
      </div>
    </div>
  )
}

/** How far the switch-over is, from the step lines the engine reports (owner, 18 Oct 2026:
 *  "no progress bar"). The download of the store's lists is most of the time: "Downloading
 *  sales (3/13)…" says where in it we are. Never goes back. */
export function switchProgress(
  steps: string[],
  copy?: CopyFigures | null,
): { pct: number; label: string; etaS: number | null } {
  // The engine counts the records it copies against the server's totals: use that.
  if (copy) return { pct: Math.round(copy.pct), label: copy.label, etaS: copy.eta_s ?? null }
  let pct = 0
  let label = ''
  const fixed: [RegExp, number][] = [
    [/^Checking the server/, 2],
    [/^Copying the store/, 4],
    [/^Preparing local store/, 6],
    [/^Clearing local store/, 8],
    [/^Correcting stock/, 87],
    [/^Regular medicines/, 89],
    [/^Offline copy ready/, 90],
    [/^Registering this PC/, 93],
    [/^Reserving/, 96],
    [/^Done/, 100],
  ]
  let part = { i: 0, n: 0, name: '' }
  for (const raw of steps) {
    const st = String(raw || '').trim()
    let p = -1
    const m = /^Downloading ([^(.…]+?)\s*\((\d+)\/(\d+)\)/.exec(st)
    if (m) {
      part = { i: Number(m[2]), n: Number(m[3]), name: m[1].trim() }
      p = 10 + (75 * (part.i - 1)) / Math.max(1, part.n)
      label = `Copying ${part.name} (${part.i} of ${part.n})`
    } else if (part.n && /^Downloading .* page \d+/.test(st)) {
      p = 10 + (75 * (part.i - 1 + 0.4)) / part.n
    } else if (part.n && /^Merging /.test(st)) {
      p = 10 + (75 * (part.i - 0.2)) / part.n
    } else {
      for (const [re, v] of fixed) if (re.test(st)) p = v
      if (p >= 0) label = st.replace(/\s*\(app band karu naka\)/, '')
    }
    if (p > pct) pct = p
  }
  return { pct: Math.min(100, Math.round(pct)), label, etaS: null }
}

/** First start of this version on an Online PC: copy the store and switch to offline-first.
 *  Blocks the screen while it runs (closing the app half way would only mean it starts
 *  again next time; the mode changes only at the end). */
/** The Online -> offline-first switch-over with its progress. `enabled`: the build's automatic
 *  switch (off since 30 Oct 2026); `requested`: counts the shop choosing Offline-first in
 *  Settings > Sync mode (the 'satpuda:offline-first-start' event). */
export function OfflineFirstAutoSwitch({ enabled, requested = 0 }: { enabled: boolean; requested?: number }) {
  const [state, setState] = useState<'idle' | 'running' | 'done' | 'error'>('idle')
  const [steps, setSteps] = useState<string[]>([])
  const [copy, setCopy] = useState<CopyFigures | null>(null)
  const [error, setError] = useState('')
  const [startedAt, setStartedAt] = useState(0)
  const [now, setNow] = useState(Date.now())
  const started = useRef(false)

  useEffect(() => {
    if (state !== 'running') return
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [state])

  useEffect(() => {
    const asked = requested > 0
    if (!(enabled || asked) || started.current) return
    if (!asked) {
      try {
        if (sessionStorage.getItem('of_auto_skip') === '1') return
      } catch {
        /* ignore */
      }
    }
    started.current = true
    setStartedAt(Date.now())
    setState('running')
    let alive = true
    void (async () => {
      try {
        await postJ('/api/offline-first/activate')
        for (;;) {
          await new Promise((r) => setTimeout(r, 1500))
          const p = await getJ<Progress>('/api/offline-first/activate/progress')
          if (!alive) return
          setSteps(p.steps || [])
          setCopy(copyFigures(p.copy))
          if (!p.running) {
            if (p.error) {
              setError(p.error)
              setState('error')
            } else {
              setState('done')
              window.setTimeout(() => window.location.reload(), 1200)
            }
            return
          }
        }
      } catch (e) {
        if (!alive) return
        setError(e instanceof Error ? e.message : String(e))
        setState('error')
      }
    })()
    return () => {
      alive = false
    }
  }, [enabled, requested])

  if (state === 'idle') return null
  return (
    <div className="modal-backdrop" role="presentation" style={{ zIndex: 9999 }}>
      <div className="modal-card" role="dialog" aria-modal="true" aria-label="Setting up offline-first">
        <div className="modal-head">
          <h2>{state === 'error' ? 'Could not switch yet' : 'Setting up this PC'}</h2>
        </div>
        <div className="modal-body">
          {state === 'running' ? (
            <p>
              This PC now keeps its own copy of the store, so billing works even without
              internet and everything reaches the server by itself. Copying the store…
              <b> app band karu naka.</b>
            </p>
          ) : null}
          {state !== 'error' ? (() => {
            const pr = state === 'done' ? { pct: 100, label: 'Done', etaS: null } : switchProgress(steps, copy)
            const secs = startedAt ? Math.max(0, Math.round((now - startedAt) / 1000)) : 0
            return <CopyProgressBar pct={pr.pct} label={pr.label} etaS={pr.etaS} secs={secs} />
          })() : null}
          {state === 'done' ? <p>Done. Opening the store…</p> : null}
          {state === 'error' ? (
            <>
              <p>{error}</p>
              <p className="muted">
                Nothing was changed: the store stays Online.
                {requested > 0 ? ' Choose Offline-first in Settings to try again.' : ' It will try again next time.'}
              </p>
            </>
          ) : null}
        </div>
        {state === 'error' ? (
          <div className="modal-foot">
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                try {
                  sessionStorage.setItem('of_auto_skip', '1')
                } catch {
                  /* ignore */
                }
                started.current = false
                setState('idle')
              }}
            >
              Continue Online
            </button>
          </div>
        ) : null}
      </div>
    </div>
  )
}
