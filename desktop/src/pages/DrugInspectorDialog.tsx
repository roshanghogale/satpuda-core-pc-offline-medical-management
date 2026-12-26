/**
 * Drug Inspector Report (owner, 20 Dec 2026): Inventory -> Export -> Drug Inspector Report.
 *
 * Pick medicines (search, schedule filter, tick) and a date range; the preview shows, for each
 * medicine, the opening stock, every purchase (supplier) and sale (customer, doctor), returns
 * and write-offs, and the closing stock -- then PDF / Excel / Print. A picked medicine shows its
 * batches (21 Dec 2026): untick batches to get the register of only the ones ticked; typing a
 * batch number in the search finds the medicine and ticks just that batch. The figures are the
 * engine's (core/medicine_stock_ledger.py); this screen only shows them.
 */

import { useEffect, useMemo, useState } from 'react'
import { getApiBase } from '../api'
import { todayLocal } from '../localDate'
import { saveFileAndShow, showSavedFile } from '../savedFiles'
import '../styles/doctor-margin.css'
import '../styles/drug-inspector.css'

type Batch = { batch: string; expiry: string; stock: number }
type Med = { name: string; type: string; manufacturer: string; schedule: string; stock: number; batches?: Batch[] }

const bkey = (b: string) => (b || '').replace(/\s+/g, '').toUpperCase()

type Line = {
  date: string
  kind: 'purchase' | 'sale' | 'sale_return' | 'purchase_return' | 'writeoff'
  label: string
  party: string
  phone: string
  doctor: string
  ref: string
  batch: string
  expiry: string
  in: number | ''
  out: number | ''
  free: number | ''
  balance: number
}

type MedReport = {
  name: string
  type: string
  unit: string
  manufacturer: string
  schedule: string
  opening: number
  closing: number
  stock_now: number
  purchased: number
  free: number
  sold: number
  sale_returns: number
  purchase_returns: number
  writeoffs: number
  customers: number
  lines: Line[]
  batches: { batch: string; expiry: string; stock: number }[]
  batch_filter?: string[]
}

const title = (m: MedReport) => (m.batch_filter?.length ? `${m.name} (Batch ${m.batch_filter.join(', ')})` : m.name)

type Report = { ok: boolean; filters: { from: string; to: string }; medicines: MedReport[]; missing: string[] }

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${getApiBase()}${path}`, body === undefined ? undefined : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const data = (await res.json().catch(() => ({}))) as T & { error?: string }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`)
  return data
}

function ddmmyyyy(iso: string) {
  const s = (iso || '').slice(0, 10)
  return /^\d{4}-\d{2}-\d{2}$/.test(s) ? `${s.slice(8, 10)}/${s.slice(5, 7)}/${s.slice(0, 4)}` : s
}

function expiry(v: string) {
  const s = v || ''
  return /^\d{4}-\d{2}/.test(s) ? `${s.slice(5, 7)}/${s.slice(2, 4)}` : s
}

function n(v: number | '') {
  return v === '' ? '' : (Number(v) || 0).toLocaleString('en-IN', { maximumFractionDigits: 3 })
}

function iso(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function ranges() {
  const t = new Date()
  const fyStart = t.getMonth() >= 3 ? t.getFullYear() : t.getFullYear() - 1
  return [
    { key: 'month', label: 'This month', from: iso(new Date(t.getFullYear(), t.getMonth(), 1)), to: todayLocal() },
    {
      key: 'last',
      label: 'Last month',
      from: iso(new Date(t.getFullYear(), t.getMonth() - 1, 1)),
      to: iso(new Date(t.getFullYear(), t.getMonth(), 0)),
    },
    { key: 'fy', label: 'This year (FY)', from: `${fyStart}-04-01`, to: todayLocal() },
    { key: 'lastfy', label: 'Last FY', from: `${fyStart - 1}-04-01`, to: `${fyStart}-03-31` },
  ]
}

const SCHEDULES = ['All', 'H', 'H1', 'X', 'Any schedule']

export function DrugInspectorDialog({ onBack, onClose }: { onBack: () => void; onClose: () => void }) {
  const quick = useMemo(ranges, [])
  const [from, setFrom] = useState(quick[0].from)
  const [to, setTo] = useState(quick[0].to)
  const [meds, setMeds] = useState<Med[]>([])
  const [search, setSearch] = useState('')
  const [sched, setSched] = useState('All')
  const [picked, setPicked] = useState<string[]>([])
  // medicine name -> the batches ticked; a medicine not here = all its batches
  const [pickedBatches, setPickedBatches] = useState<Record<string, string[]>>({})
  const [report, setReport] = useState<Report | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    setBusy(true)
    void call<{ medicines: Med[] }>('/api/reports/stock-ledger/options')
      .then((d) => setMeds(d.medicines || []))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false))
  }, [])

  const shown = useMemo(() => {
    const q = search.trim().toUpperCase()
    const qb = bkey(search)
    return meds.filter((m) => {
      const s = (m.schedule || '').toUpperCase()
      if (sched === 'Any schedule' && !s) return false
      if (sched !== 'All' && sched !== 'Any schedule' && s !== sched) return false
      return (
        !q ||
        m.name.toUpperCase().includes(q) ||
        (m.manufacturer || '').toUpperCase().includes(q) ||
        (!!qb && (m.batches || []).some((b) => bkey(b.batch).includes(qb)))
      )
    })
  }, [meds, search, sched])

  // Batches of m the search names (typed a batch number), else none
  const searchedBatches = (m: Med) => {
    const qb = bkey(search)
    if (!qb || m.name.toUpperCase().includes(search.trim().toUpperCase())) return []
    return (m.batches || []).filter((b) => bkey(b.batch).includes(qb)).map((b) => b.batch)
  }

  const pickedSet = useMemo(() => new Set(picked), [picked])
  const pickBatches = (list: Med[]) =>
    setPickedBatches((pb) => {
      const next = { ...pb }
      for (const m of list) {
        const hit = searchedBatches(m)
        if (hit.length && hit.length < (m.batches || []).length) next[m.name] = hit
      }
      return next
    })
  const toggle = (m: Med) => {
    if (pickedSet.has(m.name)) {
      setPicked((p) => p.filter((x) => x !== m.name))
      setPickedBatches((pb) => {
        const next = { ...pb }
        delete next[m.name]
        return next
      })
    } else {
      setPicked((p) => [...p, m.name])
      pickBatches([m])
    }
  }
  const toggleBatch = (m: Med, batch: string) =>
    setPickedBatches((pb) => {
      const all = (m.batches || []).map((b) => b.batch)
      const cur = pb[m.name] || all
      const on = cur.includes(batch)
      const list = on ? cur.filter((b) => b !== batch) : [...cur, batch]
      if (!list.length) return pb // keep at least one batch
      const next = { ...pb }
      if (list.length >= all.length) delete next[m.name]
      else next[m.name] = all.filter((b) => list.includes(b))
      return next
    })
  const tickShown = () => {
    const add = shown.slice(0, 500).filter((m) => !pickedSet.has(m.name))
    setPicked((p) => [...p, ...add.map((m) => m.name).filter((x) => !p.includes(x))])
    pickBatches(add)
  }

  const body = () => ({
    from,
    to,
    medicines: picked,
    batches: Object.fromEntries(Object.entries(pickedBatches).filter(([k, v]) => picked.includes(k) && v.length)),
  })

  const show = async () => {
    setError('')
    setBusy(true)
    try {
      setReport(await call<Report>('/api/reports/stock-ledger', body()))
    } catch (e) {
      setReport(null)
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const exportAs = async (format: 'pdf' | 'xlsx' | 'print') => {
    setError('')
    setBusy(true)
    try {
      const out = await call<{
        ok: boolean
        error?: string
        filename?: string
        mime?: string
        content_base64?: string
        path?: string
        printed?: boolean
      }>('/api/reports/stock-ledger/export', { ...body(), format })
      if (!out.ok) throw new Error(out.error || 'Export failed')
      if (format === 'print') {
        if (out.path) showSavedFile({ path: out.path, message: 'A copy of the printed report:' })
      } else if (out.filename && out.content_base64) {
        await saveFileAndShow(out.filename, out.mime || 'application/octet-stream', out.content_base64)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const ready = picked.length > 0 && !!from && !!to

  return (
    <div className="dm-screen" role="region" aria-label="Drug Inspector Report">
      <header className="dm-screen-head">
        <button type="button" className="btn btn-neutral btn-sm dm-screen-back" onClick={onBack} title="Back to the export list">
          ← Export
        </button>
        <h2>Drug Inspector Report</h2>
        <div className="dm-screen-tabs">
          <span className="di-sub">Medicine stock register: opening, purchases, sales, closing</span>
        </div>
        <button type="button" className="btn btn-neutral btn-sm" onClick={onClose} style={{ marginLeft: 'auto' }}>
          Close
        </button>
      </header>
      <div className="dm-screen-body di-body">
        <aside className="di-pick">
          <div className="di-dates">
            <label className="dm-field">
              <span className="dm-label">From</span>
              <input className="settings-input" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
            </label>
            <label className="dm-field">
              <span className="dm-label">To</span>
              <input className="settings-input" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
            </label>
          </div>
          <div className="dm-quick">
            {quick.map((r) => (
              <button
                key={r.key}
                type="button"
                className={`btn btn-sm ${from === r.from && to === r.to ? 'btn-primary' : 'btn-neutral'}`}
                onClick={() => {
                  setFrom(r.from)
                  setTo(r.to)
                }}
              >
                {r.label}
              </button>
            ))}
          </div>
          <input
            className="settings-input di-search"
            placeholder="Search medicine, company or batch no…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            autoFocus
          />
          <div className="dm-seg di-sched">
            {SCHEDULES.map((s) => (
              <button key={s} type="button" className={sched === s ? 'on' : ''} onClick={() => setSched(s)}>
                {s}
              </button>
            ))}
          </div>
          <div className="di-pick-bar">
            <span>
              {picked.length} picked · {shown.length} shown
            </span>
            <button type="button" className="btn btn-neutral btn-sm" onClick={tickShown} disabled={!shown.length}>
              Tick shown
            </button>
            <button
              type="button"
              className="btn btn-neutral btn-sm"
              onClick={() => {
                setPicked([])
                setPickedBatches({})
              }}
              disabled={!picked.length}
            >
              Clear
            </button>
          </div>
          <div className="di-list">
            {shown.slice(0, 400).map((m) => {
              const on = pickedSet.has(m.name)
              const sel = pickedBatches[m.name]
              return (
                <div key={m.name} className="di-entry">
                  <label className={`di-item${on ? ' on' : ''}`}>
                    <input type="checkbox" checked={on} onChange={() => toggle(m)} />
                    <span className="di-name">{m.name}</span>
                    {m.schedule ? <span className="di-sch">{m.schedule}</span> : null}
                    <span className="di-stock">{n(m.stock)}</span>
                  </label>
                  {on && (m.batches || []).length ? (
                    <div className="di-batches" aria-label={`Batches of ${m.name}`}>
                      <span className="di-batches-label">
                        Batch{sel ? ` (${sel.length} of ${(m.batches || []).length})` : ' (all)'}:
                      </span>
                      {(m.batches || []).map((b) => (
                        <label
                          key={b.batch || '-'}
                          className={`di-batch${!sel || sel.includes(b.batch) ? ' on' : ''}`}
                          title={`Expiry ${expiry(b.expiry) || '-'} · stock ${n(b.stock)}`}
                        >
                          <input
                            type="checkbox"
                            checked={!sel || sel.includes(b.batch)}
                            onChange={() => toggleBatch(m, b.batch)}
                          />
                          {b.batch || '-'}
                          <span className="di-batch-meta">
                            {expiry(b.expiry) || '-'} · {n(b.stock)}
                          </span>
                        </label>
                      ))}
                    </div>
                  ) : null}
                </div>
              )
            })}
            {shown.length > 400 ? <div className="dm-empty-small">Type to narrow down — first 400 shown.</div> : null}
            {!shown.length && !busy ? <div className="dm-empty-small">No medicine matches.</div> : null}
          </div>
          <button type="button" className="btn btn-primary di-show" disabled={!ready || busy} onClick={() => void show()}>
            {busy ? 'Working…' : `Show report (${picked.length})`}
          </button>
        </aside>

        <main className="di-preview">
          {error ? <div className="di-error">{error}</div> : null}
          {!report ? (
            <div className="di-empty">
              Tick the medicines the Drug Inspector asks for, choose the dates, then <b>Show report</b>.
              <br />
              For each medicine you get the opening stock, every purchase (from which supplier), every sale (to which
              customer, which doctor), returns and the closing stock.
            </div>
          ) : (
            <>
              <div className="di-period">
                {ddmmyyyy(report.filters.from)} to {ddmmyyyy(report.filters.to)} · quantities in shelf units (tablets for
                strip medicines)
              </div>
              <table className="di-table">
                <thead>
                  <tr>
                    <th>Medicine</th>
                    <th>Sch</th>
                    <th className="num">Opening</th>
                    <th className="num">Purchased</th>
                    <th className="num">Sales ret.</th>
                    <th className="num">Sold</th>
                    <th className="num">Purch. ret.</th>
                    <th className="num">Write-off</th>
                    <th className="num">Closing</th>
                    <th className="num">Stock now</th>
                  </tr>
                </thead>
                <tbody>
                  {report.medicines.map((m) => (
                    <tr key={m.name}>
                      <td>
                        <a href={`#di-${encodeURIComponent(m.name)}`}>{title(m)}</a>
                      </td>
                      <td>{m.schedule}</td>
                      <td className="num">{n(m.opening)}</td>
                      <td className="num">{n(m.purchased)}</td>
                      <td className="num">{n(m.sale_returns)}</td>
                      <td className="num">{n(m.sold)}</td>
                      <td className="num">{n(m.purchase_returns)}</td>
                      <td className="num">{n(m.writeoffs)}</td>
                      <td className="num b">{n(m.closing)}</td>
                      <td className="num">{n(m.stock_now)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              {report.medicines.map((m) => (
                <section key={m.name} id={`di-${encodeURIComponent(m.name)}`} className="di-med">
                  <h3>{title(m)}</h3>
                  <div className="di-info">
                    {[m.type, m.unit && m.unit !== '1' ? `Pack ${m.unit}` : '', m.manufacturer, m.schedule ? `Schedule ${m.schedule}` : '']
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                  <table className="di-table">
                    <thead>
                      <tr>
                        <th>Date</th>
                        <th>Particulars</th>
                        <th>Supplier / Customer</th>
                        <th>Doctor</th>
                        <th>Bill / Invoice</th>
                        <th>Batch</th>
                        <th>Exp</th>
                        <th className="num">In</th>
                        <th className="num">Out</th>
                        <th className="num">Balance</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr className="di-open">
                        <td />
                        <td colSpan={8}>Opening stock</td>
                        <td className="num b">{n(m.opening)}</td>
                      </tr>
                      {m.lines.map((ln, i) => (
                        <tr key={i} className={`di-k-${ln.kind}`}>
                          <td>{ddmmyyyy(ln.date)}</td>
                          <td>
                            {ln.label}
                            {ln.free !== '' ? ` (free ${n(ln.free)})` : ''}
                          </td>
                          <td>
                            {ln.party}
                            {ln.phone ? <span className="di-phone"> {ln.phone}</span> : null}
                          </td>
                          <td>{ln.doctor}</td>
                          <td>{ln.ref}</td>
                          <td>{ln.batch}</td>
                          <td>{expiry(ln.expiry)}</td>
                          <td className="num">{n(ln.in)}</td>
                          <td className="num">{n(ln.out)}</td>
                          <td className="num">{n(ln.balance)}</td>
                        </tr>
                      ))}
                      {!m.lines.length ? (
                        <tr>
                          <td />
                          <td colSpan={9} className="di-none">
                            No purchase or sale in these dates.
                          </td>
                        </tr>
                      ) : null}
                      <tr className="di-close">
                        <td />
                        <td colSpan={6}>
                          Closing stock · bought {n(m.purchased)} (free {n(m.free)}) · sold {n(m.sold)} to {m.customers}{' '}
                          customer(s)
                        </td>
                        <td className="num">{n((Number(m.purchased) || 0) + (Number(m.sale_returns) || 0))}</td>
                        <td className="num">
                          {n((Number(m.sold) || 0) + (Number(m.purchase_returns) || 0) + (Number(m.writeoffs) || 0))}
                        </td>
                        <td className="num b">{n(m.closing)}</td>
                      </tr>
                    </tbody>
                  </table>
                  <div className="di-now">
                    Stock on the shelf now: <b>{n(m.stock_now)}</b>
                    {m.batches.length
                      ? ' — ' + m.batches.map((b) => `${b.batch || '-'} (exp ${expiry(b.expiry) || '-'}): ${n(b.stock)}`).join(', ')
                      : ''}
                  </div>
                </section>
              ))}
            </>
          )}
        </main>
      </div>
      <footer className="dm-screen-foot">
        <button type="button" className="btn btn-primary" disabled={!ready || busy} onClick={() => void exportAs('pdf')}>
          PDF
        </button>
        <button type="button" className="btn btn-neutral" disabled={!ready || busy} onClick={() => void exportAs('xlsx')}>
          Excel
        </button>
        <button type="button" className="btn btn-neutral" disabled={!ready || busy} onClick={() => void exportAs('print')}>
          Print
        </button>
      </footer>
    </div>
  )
}
