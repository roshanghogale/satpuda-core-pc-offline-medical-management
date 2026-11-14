/**
 * Doctor Margin Report by saved reports (owner, 3 Nov 2026) — the Doctor Margin Report dialog's
 * "Doctor reports" mode (Sales History → Export).
 *
 * A report is made once in a 4-step box (doctor → Selected medicines or Types → which ones →
 * how the margin is worked out) and then only a doctor and the dates are picked. One doctor can
 * have several reports: they show as tabs. Each report shows by medicine or by bill and saves
 * as PDF / Excel / CSV or prints in one click; "all reports" of a doctor or of every doctor too.
 *
 * The figures are the engine's (core/doctor_margin_saved.py); this only shows them.
 */

import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { getApiBase } from '../api'
import { todayLocal } from '../localDate'
import { saveFileAndShow, showSavedFile } from '../savedFiles'
import '../styles/doctor-margin.css'
import '../styles/doctor-margin-saved.css'
import { DmScreen } from './DoctorMarginScreen'

type Kind = 'meds' | 'types' | 'all'
type Basis = 'sale_pct' | 'profit_pct' | 'profit_free_pct' | 'per_unit' | 'mrp_pct' | 'full_profit'
type View = 'med' | 'bill' | 'sale'
type Item = { product: string; batches: string[] }

type SavedReport = {
  id: string
  name: string
  kind: Kind
  items: Item[]
  types: string[]
  exclude: string[]
  basis: Basis
  value: number
  doctors: string[]
}

type Config = { version: number; nafa: 'sale' | 'mrp'; overlap: 'skip' | 'both'; updated: string; reports: SavedReport[] }

type Meta = {
  ok: boolean
  config: Config
  doctors: string[]
  types: string[]
  medicines: { name: string; type: string }[]
  online: boolean
  /** An Online store: the reports read the server's books (4 Nov 2026). */
  online_books?: boolean
}

type Totals = { bills: number; lines: number; qty: number; sale: number; mrpv: number; cost: number; profit: number; margin: number }

type Cell = string | number
type Detail = {
  columns: string[]
  rows: [string, Cell[]][]
  totals: Totals
  notes: string[]
  report: { id: string; name: string; kind: Kind; sentence: string }
}

type ScreenData = {
  ok: boolean
  doctors: { doctor: string; margin: number; reports: { id: string; name: string; kind: Kind; sentence: string; totals: Totals; left_out: number }[] }[]
  margin: number
  detail?: Detail
  draft?: Record<string, Totals>
}

type Wiz = {
  editing: string | null
  step: number
  doctors: string[]
  kind: Kind | ''
  items: Item[]
  types: string[]
  exclude: string[]
  basis: Basis | ''
  value: string
  name: string
  find: string
  typeFilter: string
}

const ALL = '__all__'
const KIND_TEXT: Record<Kind, string> = { meds: 'Selected medicines', types: 'Types', all: 'All medicines' }
const BASES: { key: Basis; label: string; help: string; unit: '%' | 'Rs' | '' }[] = [
  { key: 'sale_pct', label: '% of sale', help: 'The bill line’s sale value (after discount) × %. No purchase rate needed.', unit: '%' },
  { key: 'profit_pct', label: '% of profit', help: 'Profit × %. Profit = sale value − purchase rate × qty.', unit: '%' },
  { key: 'profit_free_pct', label: '% of profit (rate with free)', help: 'The same, with the purchase rate counting free goods: 10 + 2 free → rate × 10 / 12.', unit: '%' },
  { key: 'per_unit', label: 'Rupees per unit', help: 'A fixed amount for every unit sold (tablet, bottle, vial — as the bill counts it).', unit: 'Rs' },
  { key: 'mrp_pct', label: '% of MRP', help: 'MRP × qty × %. The discount is not counted.', unit: '%' },
  { key: 'full_profit', label: 'Full profit (MRP − rate)', help: '(MRP − purchase rate) × qty, the old Excel way. No number needed.', unit: '' },
]
const STEPS = ['Which doctor?', 'What kind?', 'Which ones?', 'How much?']
/** Medicines drawn at first in the New report steps; scrolling down draws the next ones. */
const SHOWN_MEDS = 200
const VIEWS: { key: View; label: string; short: string }[] = [
  { key: 'med', label: 'By medicine', short: 'by medicine' },
  { key: 'bill', label: 'Bills per medicine', short: 'bills per medicine' },
  { key: 'sale', label: 'Sale-wise (each bill)', short: 'sale-wise' },
]
/** Picked medicines listed in the side panel (the rest are counted); batches load for these. */
const SIDE_MEDS = 60
/** Columns of counts (shown without paise); every other figure is money. */
const COUNT_COLS = new Set(['Qty', 'Bills', 'Items'])

function numericCol(det: Detail, i: number) {
  return det.rows.some(([kind, cells]) => kind !== 'head' && typeof cells[i] === 'number')
}

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${getApiBase()}${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = (await res.json().catch(() => ({}))) as T & { error?: string }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`)
  return data
}

function money(v: number) {
  return (Number(v) || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function num(v: number) {
  return (Number(v) || 0).toLocaleString('en-IN', { maximumFractionDigits: 3 })
}

function weekStart(today: string) {
  const d = new Date(`${today}T00:00:00`)
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7))
  return todayLocal(d)
}

function lastMonth(today: string): [string, string] {
  const d = new Date(`${today.slice(0, 8)}01T00:00:00`)
  d.setDate(0) // the last day of the month before
  const end = todayLocal(d)
  return [`${end.slice(0, 8)}01`, end]
}

/** `today` less `days` days (Last 10 days = today and the 9 before it). */
function daysBack(today: string, days: number) {
  const d = new Date(`${today}T00:00:00`)
  d.setDate(d.getDate() - (days - 1))
  return todayLocal(d)
}

/** `today` less `months` months, the day after (Last 3 months from 4 Nov = 5 Aug .. 4 Nov). */
function monthsBack(today: string, months: number) {
  const d = new Date(`${today}T00:00:00`)
  const day = d.getDate()
  d.setDate(1)
  d.setMonth(d.getMonth() - months)
  const last = new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()
  d.setDate(Math.min(day, last) + 1)
  return todayLocal(d)
}

/** The financial year (1 April .. 31 March) today is in, from its start to today. */
function fyStart(today: string) {
  const y = Number(today.slice(0, 4))
  const m = Number(today.slice(5, 7))
  return `${m >= 4 ? y : y - 1}-04-01`
}

/** The Period list (owner, 4 Nov 2026: "one month, 10 days or one year"). */
const PERIODS: { id: string; label: string; range: (t: string) => [string, string] }[] = [
  { id: 'today', label: 'Today', range: (t) => [t, t] },
  { id: 'd10', label: 'Last 10 days', range: (t) => [daysBack(t, 10), t] },
  { id: 'week', label: 'This week', range: (t) => [weekStart(t), t] },
  { id: 'month', label: 'This month', range: (t) => [`${t.slice(0, 8)}01`, t] },
  { id: 'last', label: 'Last month', range: (t) => lastMonth(t) },
  { id: 'd30', label: 'Last 30 days', range: (t) => [daysBack(t, 30), t] },
  { id: 'm3', label: 'Last 3 months', range: (t) => [monthsBack(t, 3), t] },
  { id: 'm6', label: 'Last 6 months', range: (t) => [monthsBack(t, 6), t] },
  { id: 'fy', label: 'This financial year (from 1 April)', range: (t) => [fyStart(t), t] },
  { id: 'y1', label: 'Last 1 year', range: (t) => [monthsBack(t, 12), t] },
]

function periodOf(from: string, to: string) {
  const t = todayLocal()
  const hit = PERIODS.find((p) => {
    const [a, b] = p.range(t)
    return a === from && b === to
  })
  return hit ? hit.id : ''
}

function basisText(basis: Basis | '', value: string | number) {
  const v = String(value || '…')
  switch (basis) {
    case 'sale_pct': return `${v}% of sale`
    case 'profit_pct': return `${v}% of profit`
    case 'profit_free_pct': return `${v}% of profit (rate with free)`
    case 'per_unit': return `Rs ${v} per unit`
    case 'mrp_pct': return `${v}% of MRP`
    case 'full_profit': return 'Full profit (MRP − rate)'
    default: return ''
  }
}

const blankWiz = (doctors: string[] = []): Wiz => ({
  editing: null, step: doctors.length ? 2 : 1, doctors, kind: '', items: [], types: [], exclude: [], basis: '', value: '',
  name: '', find: '', typeFilter: '',
})

function autoName(w: Wiz) {
  if (w.kind === 'meds') return w.items.slice(0, 3).map((it) => it.product.split(' ')[0]).join(', ') + (w.items.length > 3 ? ' …' : '')
  if (w.kind === 'types' || w.kind === 'all') {
    return `${w.kind === 'all' ? 'All medicines' : w.types.join(', ')}${w.basis ? ` ${basisText(w.basis, w.value)}` : ''}`
  }
  return ''
}

function stepOk(w: Wiz, n: number) {
  if (n === 1) return w.doctors.length > 0
  if (n === 2) return w.kind !== ''
  if (n === 3) return w.kind === 'meds' ? w.items.length > 0 : w.kind === 'types' ? w.types.length > 0 : w.kind === 'all'
  if (n === 4) {
    if (!w.basis) return false
    if (w.basis === 'full_profit') return true
    const v = Number(w.value)
    return v > 0 && (w.basis === 'per_unit' || v <= 100)
  }
  return false
}

function wizToReport(w: Wiz): SavedReport {
  return {
    id: w.editing || '',
    name: w.name.trim() || autoName(w),
    kind: (w.kind || 'types') as Kind,
    items: w.kind === 'meds' ? w.items : [],
    types: w.kind === 'types' ? w.types : [],
    exclude: w.kind !== 'meds' ? w.exclude : [],
    basis: (w.basis || 'sale_pct') as Basis,
    value: w.basis === 'full_profit' ? 0 : Number(w.value) || 0,
    doctors: w.doctors,
  }
}

export function DoctorMarginSaved({
  modeSwitch,
  online,
  from,
  to,
  onDates,
  onClose,
}: {
  modeSwitch: ReactNode
  online: boolean
  from: string
  to: string
  onDates: (from: string, to: string) => void
  onClose: () => void
}) {
  const [meta, setMeta] = useState<Meta | null>(null)
  const [data, setData] = useState<ScreenData | null>(null)
  const [doctor, setDoctor] = useState<string>('')
  const [repId, setRepId] = useState('')
  const [view, setView] = useState<View>('med')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [printTo, setPrintTo] = useState<'' | 'dot_matrix' | 'printer'>('')
  const [showSettings, setShowSettings] = useState(false)
  const [confirmDel, setConfirmDel] = useState('')
  const [wiz, setWiz] = useState<Wiz | null>(null)
  const [reload, setReload] = useState(0)
  const seq = useRef(0)

  const config = meta?.config
  // An Online store used to have nothing here (this PC's books are empty); the engine now reads
  // the server's books for it. Only an older engine without that still says so.
  const cannotRead = online && Boolean(meta) && !meta?.online_books
  const problem = !from || !to ? 'Choose the From and To dates.' : from > to ? 'From date is after To date.' : ''

  useEffect(() => {
    void call<Meta>('/api/reports/doctor-margin/saved')
      .then((m) => setMeta(m))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
  }, [reload])

  // Doctors with reports first (as the engine sorts them), then the rest.
  const doctorList = useMemo(() => {
    const withReports = (data?.doctors || []).map((d) => d.doctor)
    const rest = (meta?.doctors || []).filter((d) => !withReports.includes(d)).sort()
    return [...withReports, ...rest]
  }, [data, meta])

  useEffect(() => {
    if (!doctor && doctorList.length) setDoctor(data?.doctors.length ? data.doctors[0].doctor : doctorList[0])
  }, [doctor, doctorList, data])

  const mine = doctor && doctor !== ALL ? data?.doctors.find((d) => d.doctor === doctor) : undefined
  const myReports = mine?.reports || []
  const shownRep = myReports.find((r) => r.id === repId) ? repId : myReports[0]?.id || ''

  const key = JSON.stringify({ from, to, doctor, shownRep, view, reload, cfg: config?.updated })
  useEffect(() => {
    if (cannotRead || !meta) return
    if (problem) {
      seq.current += 1
      setData(null)
      return
    }
    const n = ++seq.current
    setLoading(true)
    const t = window.setTimeout(() => {
      void call<ScreenData>('/api/reports/doctor-margin', {
        mode: 'saved', from, to, doctor: doctor === ALL ? '' : doctor, report_id: shownRep, view,
      })
        .then((r) => {
          if (n === seq.current) {
            setData(r)
            setError('')
          }
        })
        .catch((e) => n === seq.current && setError(e instanceof Error ? e.message : String(e)))
        .finally(() => n === seq.current && setLoading(false))
    }, 250)
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, cannotRead, problem, meta])

  const saveConfig = async (next: Config, message: string) => {
    setError('')
    try {
      const out = await call<{ ok: boolean; config: Config }>('/api/reports/doctor-margin/saved', { config: next })
      setMeta((m) => (m ? { ...m, config: out.config } : m))
      setNote(message)
      return out.config
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      return null
    }
  }

  const pickPeriod = (id: string) => {
    const p = PERIODS.find((x) => x.id === id)
    if (!p) return
    const [a, b] = p.range(todayLocal())
    onDates(a, b)
  }

  const exportAs = async (scope: 'one' | 'doctor' | 'all', format: 'xlsx' | 'csv' | 'pdf' | 'print') => {
    if (problem) return setError(problem)
    setBusy(`${scope}:${format}`)
    setError('')
    setNote('')
    try {
      const out = await call<{ ok: boolean; filename?: string; mime?: string; content_base64?: string; path?: string; message?: string; error?: string }>(
        '/api/reports/doctor-margin/export',
        { mode: 'saved', from, to, scope, doctor: doctor === ALL ? '' : doctor, report_id: shownRep, view, format, print_to: printTo },
      )
      if (!out.ok) throw new Error(out.error || 'Could not make the file.')
      if (format === 'print') {
        setNote(out.message || 'Sent to the printer.')
        if (out.path) showSavedFile({ path: out.path, message: 'A copy of the printed report:' })
        return
      }
      if (out.content_base64 && out.filename) await saveFileAndShow(out.filename, out.mime || 'application/octet-stream', out.content_base64)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }

  const outButtons = (scope: 'one' | 'doctor' | 'all', label: string) => (
    <div className="dms-out">
      <span className="dm-label">{label}</span>
      <div className="dms-out-btns">
        {(['pdf', 'xlsx', 'csv', 'print'] as const).map((f) => (
          <button key={f} type="button" className={`btn btn-sm ${f === 'pdf' ? 'btn-primary' : 'btn-neutral'}`} disabled={Boolean(busy) || Boolean(problem) || cannotRead}
            onClick={() => void exportAs(scope, f)}>
            {busy === `${scope}:${f}` ? (f === 'print' ? 'Printing…' : 'Saving…') : { pdf: 'PDF', xlsx: 'Excel', csv: 'CSV', print: 'Print' }[f]}
          </button>
        ))}
      </div>
    </div>
  )

  const deleteReport = async (id: string) => {
    if (!config) return
    if (confirmDel !== id) {
      setConfirmDel(id)
      return
    }
    setConfirmDel('')
    const rep = config.reports.find((r) => r.id === id)
    if (!rep) return
    // A report given to several doctors: only this doctor comes off it.
    const reports = rep.doctors.length > 1 && doctor !== ALL
      ? config.reports.map((r) => (r.id === id ? { ...r, doctors: r.doctors.filter((d) => d !== doctor) } : r))
      : config.reports.filter((r) => r.id !== id)
    await saveConfig({ ...config, reports }, rep.doctors.length > 1 ? `${doctor} taken off "${rep.name}".` : `"${rep.name}" deleted.`)
  }

  const openEdit = (id: string, copy: boolean) => {
    const r = config?.reports.find((x) => x.id === id)
    if (!r) return
    setWiz({
      editing: copy ? null : r.id, step: copy ? 1 : 2, doctors: copy ? [] : [...r.doctors], kind: r.kind,
      items: r.items.map((i) => ({ ...i, batches: [...i.batches] })), types: [...r.types], exclude: [...r.exclude],
      basis: r.basis, value: r.basis === 'full_profit' ? '' : String(r.value), name: copy ? `${r.name} (copy)` : r.name,
      find: '', typeFilter: '',
    })
  }

  const det = data?.detail
  const all = doctor === ALL

  return (
    <DmScreen tabs={modeSwitch} onClose={onClose} bodyClass="dms-body">
          {cannotRead ? (
            <p className="page-error">This report reads this PC's own books. An Online store's bills are on the server.</p>
          ) : null}
          <div className="dm-filters">
            <label className="dm-field">
              <span className="dm-label">Doctor</span>
              <select className="settings-input" value={doctor} onChange={(e) => setDoctor(e.target.value)}>
                <option value={ALL}>All doctors (summary)</option>
                {doctorList.map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
            </label>
            <label className="dm-field">
              <span className="dm-label">From</span>
              <input type="date" className="settings-input" value={from} onChange={(e) => onDates(e.target.value, to)} />
            </label>
            <label className="dm-field">
              <span className="dm-label">To</span>
              <input type="date" className="settings-input" value={to} onChange={(e) => onDates(from, e.target.value)} />
            </label>
            <label className="dm-field">
              <span className="dm-label">Period</span>
              <select className="settings-input" aria-label="Report period" value={periodOf(from, to)}
                onChange={(e) => pickPeriod(e.target.value)}>
                <option value="">Dates as chosen</option>
                {PERIODS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
              </select>
            </label>
            <div className="dm-field dms-bar-acts">
              <span className="dm-label">&nbsp;</span>
              <div className="dm-quick">
                <button type="button" className="btn btn-primary btn-sm" onClick={() => setWiz(blankWiz(doctor && !all ? [doctor] : []))}>+ New report</button>
                <button type="button" className="btn btn-neutral btn-sm" aria-expanded={showSettings} onClick={() => setShowSettings((v) => !v)} title="Settings">⚙</button>
              </div>
            </div>
          </div>

          {showSettings && config ? (
            <div className="dms-settings">
              <div className="dm-field">
                <span className="dm-label">Profit means</span>
                <div className="dm-seg">
                  <button type="button" className={config.nafa === 'sale' ? 'on' : ''} onClick={() => void saveConfig({ ...config, nafa: 'sale' }, 'Profit = sale − purchase.')}>Sale − purchase</button>
                  <button type="button" className={config.nafa === 'mrp' ? 'on' : ''} onClick={() => void saveConfig({ ...config, nafa: 'mrp' }, 'Profit = MRP value − purchase.')}>MRP − purchase</button>
                </div>
                <span className="muted dms-small">Used by "% of profit". Shop-wide.</span>
              </div>
              <div className="dm-field">
                <span className="dm-label">A medicine in two reports of one doctor</span>
                <div className="dm-seg">
                  <button type="button" className={config.overlap === 'skip' ? 'on' : ''} onClick={() => void saveConfig({ ...config, overlap: 'skip' }, 'Counted once, in the report that names it most closely.')}>Count once</button>
                  <button type="button" className={config.overlap === 'both' ? 'on' : ''} onClick={() => void saveConfig({ ...config, overlap: 'both' }, 'Counted in both reports.')}>Count in both</button>
                </div>
                <span className="muted dms-small">Count once: Selected medicines first, then Types, then All medicines.</span>
              </div>
              <label className="dm-field">
                <span className="dm-label">Printer</span>
                <select className="settings-input" value={printTo} onChange={(e) => setPrintTo(e.target.value as '' | 'dot_matrix' | 'printer')}>
                  <option value="">As set in Settings</option>
                  <option value="printer">Normal printer</option>
                  <option value="dot_matrix">Dot matrix</option>
                </select>
              </label>
            </div>
          ) : null}

          {error ? <p className="page-error">{error}</p> : null}
          {note ? <p className="dm-ok">{note}</p> : null}

          <div className="dms-main">
            <nav className="dms-docs" aria-label="Doctors">
              <span className="dm-label dms-docs-h">Pick a doctor</span>
              <button type="button" className={`dms-doc${all ? ' on' : ''}`} onClick={() => setDoctor(ALL)}>
                <span className="dms-doc-n">All doctors (summary)</span>
                <span className="dms-doc-m"><span>{config?.reports.length || 0} reports</span><b>₹{money(data?.margin || 0)}</b></span>
              </button>
              {doctorList.map((d) => {
                const x = data?.doctors.find((y) => y.doctor === d)
                return (
                  <button key={d} type="button" className={`dms-doc${doctor === d ? ' on' : ''}`} onClick={() => setDoctor(d)}>
                    <span className="dms-doc-n">{d}</span>
                    <span className="dms-doc-m">
                      <span>{x ? `${x.reports.length} report${x.reports.length === 1 ? '' : 's'}` : 'no report'}</span>
                      {x ? <b>₹{money(x.margin)}</b> : null}
                    </span>
                  </button>
                )
              })}
            </nav>

            <section className="dms-pane">
              {all ? (
                <>
                  <div className="dms-pane-head">
                    <h3>All doctors</h3>
                    <span className="muted">Total <b>₹{money(data?.margin || 0)}</b>{loading ? ' · updating…' : ''}</span>
                  </div>
                  {outButtons('all', 'Every doctor, every report (summary first, each report its own page)')}
                  {data?.doctors.length ? (
                    <div className="dm-table-wrap">
                      <table className="sat-table dm-table">
                        <thead><tr><th>Doctor</th><th>Report</th><th>Kind</th><th className="num">Bills</th><th className="num">Margin</th></tr></thead>
                        <tbody>
                          {data.doctors.map((d) => [
                            ...d.reports.map((r, i) => (
                              <tr key={`${d.doctor}|${r.id}`} className="dms-click" onClick={() => { setDoctor(d.doctor); setRepId(r.id) }}>
                                <td>{i === 0 ? d.doctor : ''}</td><td>{r.name}</td>
                                <td><span className={`dms-kind ${r.kind}`}>{KIND_TEXT[r.kind]}</span></td>
                                <td className="num">{r.totals.bills}</td><td className="num">{money(r.totals.margin)}</td>
                              </tr>
                            )),
                            <tr key={`${d.doctor}|sub`} className="dms-sub"><td colSpan={4}>{d.doctor} total</td><td className="num">{money(d.margin)}</td></tr>,
                          ])}
                          <tr className="dms-total"><td colSpan={4}>All doctors</td><td className="num">{money(data.margin)}</td></tr>
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p className="dm-empty">No report yet. Press "+ New report".</p>
                  )}
                </>
              ) : (
                <>
                  <div className="dms-pane-head">
                    <h3>{doctor || 'Pick a doctor'}</h3>
                    {mine ? <span className="muted">{myReports.length} report{myReports.length === 1 ? '' : 's'} · total <b>₹{money(mine.margin)}</b>{loading ? ' · updating…' : ''}</span> : null}
                  </div>
                  <div className="dms-tabs" role="tablist">
                    {myReports.map((r) => (
                      <button key={r.id} type="button" role="tab" aria-selected={r.id === shownRep} className={`dms-tab${r.id === shownRep ? ' on' : ''}`} onClick={() => setRepId(r.id)}>
                        <span className="dms-tab-n">{r.name}</span>
                        <span className="dms-tab-m"><span className={`dms-kind ${r.kind}`}>{KIND_TEXT[r.kind]}</span><b>₹{money(r.totals.margin)}</b></span>
                      </button>
                    ))}
                    {doctor ? (
                      <button type="button" className="dms-tab dms-tab-add" onClick={() => setWiz(blankWiz([doctor]))}>+ New report for this doctor</button>
                    ) : null}
                  </div>
                  {!myReports.length ? (
                    <p className="dm-empty">{doctor ? 'This doctor has no report yet. Press "+ New report for this doctor".' : 'Pick a doctor on the left.'}</p>
                  ) : det ? (
                    <>
                      <div className="dms-repbar">
                        <div className="dms-rule"><span className={`dms-kind ${det.report.kind}`}>{KIND_TEXT[det.report.kind]}</span>{det.report.sentence}</div>
                        <div className="dms-repbar-acts">
                          <button type="button" className="btn btn-neutral btn-sm" onClick={() => openEdit(det.report.id, false)}>✎ Edit</button>
                          <button type="button" className="btn btn-neutral btn-sm" onClick={() => openEdit(det.report.id, true)}>Copy</button>
                          <button type="button" className="btn btn-neutral btn-sm dms-danger" onClick={() => void deleteReport(det.report.id)}>
                            {confirmDel === det.report.id ? 'Sure? Delete' : 'Delete'}
                          </button>
                        </div>
                      </div>
                      <div className="dm-cards dms-stats">
                        <div className="dm-stat"><span>Bills</span><b>{det.totals.bills}</b></div>
                        <div className="dm-stat"><span>Qty</span><b>{num(det.totals.qty)}</b></div>
                        <div className="dm-stat"><span>Sale</span><b>₹{money(det.totals.sale)}</b></div>
                        <div className="dm-stat dms-hl"><span>Doctor margin</span><b>₹{money(det.totals.margin)}</b></div>
                      </div>
                      <div className="dms-showrow">
                        <div className="dm-field">
                          <span className="dm-label">Show</span>
                          <div className="dm-seg dms-seg-auto">
                            {VIEWS.map((v) => (
                              <button key={v.key} type="button" className={view === v.key ? 'on' : ''} onClick={() => setView(v.key)}>{v.label}</button>
                            ))}
                          </div>
                        </div>
                        {outButtons('one', `This report (${VIEWS.find((v) => v.key === view)?.short})`)}
                        {myReports.length > 1 ? outButtons('doctor', `All ${myReports.length} reports of this doctor`) : null}
                      </div>
                      {det.rows.length ? (
                        <div className="dm-table-wrap">
                          <table className="sat-table dm-table">
                            <thead>
                              <tr>{det.columns.map((c, i) => <th key={i} className={numericCol(det, i) ? 'num' : ''}>{c}</th>)}</tr>
                            </thead>
                            <tbody>
                              {det.rows.map(([kind, cells], i) => kind === 'head' ? (
                                <tr key={i} className="dms-head"><td colSpan={det.columns.length}>{cells[0]}</td></tr>
                              ) : (
                                <tr key={i} className={kind === 'sub' ? 'dms-sub' : kind === 'total' ? 'dms-total' : ''}>
                                  {cells.map((c, j) => (
                                    <td key={j} className={typeof c === 'number' ? `num${c < 0 ? ' dms-neg' : ''}` : ''}>
                                      {typeof c === 'number' ? (COUNT_COLS.has(det.columns[j]) ? num(c) : money(c)) : c}
                                    </td>
                                  ))}
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      ) : (
                        <p className="dm-empty">No sale in these dates for this report.</p>
                      )}
                      {det.notes.map((n, i) => <p key={i} className="dms-note">{n}</p>)}
                    </>
                  ) : (
                    <p className="dm-empty">Loading…</p>
                  )}
                </>
              )}
            </section>
          </div>
        {wiz && meta ? (
          <ReportWizard
            wiz={wiz}
            setWiz={setWiz}
            meta={meta}
            from={from}
            to={to}
            onDates={onDates}
            onSave={async (rep) => {
              if (!config) return
              const reports = rep.id ? config.reports.map((r) => (r.id === rep.id ? rep : r)) : [...config.reports, rep]
              const saved = await saveConfig({ ...config, reports }, rep.id ? `"${rep.name}" saved.` : `"${rep.name}" made. It shows as a tab for ${rep.doctors.join(', ')}.`)
              if (!saved) return
              const kept = rep.id ? saved.reports.find((r) => r.id === rep.id) : saved.reports[saved.reports.length - 1]
              setWiz(null)
              if (kept) {
                setDoctor(kept.doctors.includes(doctor) ? doctor : kept.doctors[0])
                setRepId(kept.id)
              }
              setReload((n) => n + 1)
            }}
          />
        ) : null}
    </DmScreen>
  )
}

function ReportWizard({
  wiz,
  setWiz,
  meta,
  from,
  to,
  onDates,
  onSave,
}: {
  wiz: Wiz
  setWiz: (w: Wiz | null) => void
  meta: Meta
  from: string
  to: string
  onDates: (from: string, to: string) => void
  onSave: (rep: SavedReport) => Promise<void>
}) {
  const [batches, setBatches] = useState<Record<string, string[]>>({})
  const [draft, setDraft] = useState<Record<string, Totals> | null>(null)
  const [saving, setSaving] = useState(false)
  const [limit, setLimit] = useState(SHOWN_MEDS)
  // The "more below" line, as state: it appears only once a list step is on screen.
  const [moreEl, setMoreEl] = useState<HTMLDivElement | null>(null)
  const set = (patch: Partial<Wiz>) => setWiz({ ...wiz, ...patch })
  const editingName = wiz.editing ? meta.config.reports.find((r) => r.id === wiz.editing)?.name : ''

  const typeCount = useMemo(() => {
    const out: Record<string, number> = {}
    for (const m of meta.medicines) out[m.type.toLowerCase()] = (out[m.type.toLowerCase()] || 0) + 1
    return out
  }, [meta.medicines])
  // Types this shop has medicines of come first; the rest (none in stock lists) after them.
  const typesInUseFirst = useMemo(
    () => [...meta.types].sort((a, b) => Number((typeCount[b.toLowerCase()] || 0) > 0) - Number((typeCount[a.toLowerCase()] || 0) > 0)),
    [meta.types, typeCount],
  )

  // The batches of a picked medicine (the Selected medicines step), once each.
  const loadBatches = (product: string) => {
    if (batches[product]) return
    void call<{ products: { product: string; batches: { batch: string }[] }[] }>(
      `/api/reports/doctor-margin/products?find=${encodeURIComponent(product)}`,
    )
      .then((r) => {
        const p = r.products.find((x) => x.product === product)
        setBatches((b) => ({ ...b, [product]: (p?.batches || []).map((x) => x.batch) }))
      })
      .catch(() => undefined)
  }
  // Only the medicines listed in the side panel (Select all can pick hundreds).
  useEffect(() => {
    wiz.items.slice(0, SIDE_MEDS).forEach((it) => loadBatches(it.product))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wiz.items.length])

  // What the report would give each doctor in these dates (the side panel).
  const draftKey = JSON.stringify([wiz.kind, wiz.items, wiz.types, wiz.exclude, wiz.basis, wiz.value, wiz.doctors, wiz.editing, from, to])
  useEffect(() => {
    if (!stepOk(wiz, 3) || !from || !to || from > to) {
      setDraft(null)
      return
    }
    const r = wizToReport(wiz)
    const t = window.setTimeout(() => {
      void call<ScreenData>('/api/reports/doctor-margin', {
        mode: 'saved', from, to,
        draft: { ...r, id: r.id || '__draft__', basis: r.basis, value: r.basis === 'full_profit' ? 0 : r.value || 10 },
      })
        .then((d) => setDraft(d.draft || null))
        .catch(() => setDraft(null))
    }, 350)
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftKey])

  const find = wiz.find.trim().toUpperCase()
  const sameType = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()
  // The medicines on screen: a Types report offers only its ticked types; the type chip and the
  // find box narrow the list. "Select all" / "Leave out all" act on this whole list.
  const medPool = meta.medicines.filter((m) =>
    (wiz.kind !== 'types' || wiz.types.some((t) => sameType(t, m.type)))
    && (!wiz.typeFilter || sameType(m.type, wiz.typeFilter))
    && (!find || m.name.includes(find)))
  const shown = medPool.slice(0, limit)
  const more = medPool.length - shown.length
  // A new list starts short again; reaching its end draws the next medicines (every one can be
  // reached by scrolling, not only by typing).
  useEffect(() => setLimit(SHOWN_MEDS), [wiz.find, wiz.typeFilter, wiz.kind, wiz.step, wiz.types.length])
  useEffect(() => {
    const el = moreEl
    if (!el || more <= 0) return
    const io = new IntersectionObserver((seen) => {
      if (seen.some((x) => x.isIntersecting)) setLimit((n) => n + SHOWN_MEDS)
    })
    io.observe(el)
    return () => io.disconnect()
  }, [moreEl, more, shown.length])
  const moreRow = more > 0 ? (
    <div ref={setMoreEl} className="dms-more">
      <span className="muted">{more} more below — scroll down</span>
      <button type="button" className="btn btn-neutral btn-sm" onClick={() => setLimit(medPool.length)}>Show all {medPool.length}</button>
    </div>
  ) : null
  const picked = new Set(wiz.items.map((i) => i.product))
  const left = new Set(wiz.exclude)
  const poolPicked = medPool.filter((m) => picked.has(m.name)).length
  const poolLeft = medPool.filter((m) => left.has(m.name)).length
  // The type chips: the ticked types of a Types report, else every type the shop has medicines of.
  const chipTypes = wiz.kind === 'types'
    ? typesInUseFirst.filter((t) => wiz.types.includes(t))
    : typesInUseFirst.filter((t) => typeCount[t.toLowerCase()])

  const toggleMed = (name: string) => {
    if (picked.has(name)) set({ items: wiz.items.filter((i) => i.product !== name) })
    else {
      set({ items: [...wiz.items, { product: name, batches: [] }] })
      loadBatches(name)
    }
  }
  const pickAllShown = (on: boolean) => {
    const names = new Set(medPool.map((m) => m.name))
    set({
      items: on
        ? [...wiz.items, ...medPool.filter((m) => !picked.has(m.name)).map((m) => ({ product: m.name, batches: [] }))]
        : wiz.items.filter((i) => !names.has(i.product)),
    })
  }
  const toggleExclude = (name: string) =>
    set({ exclude: left.has(name) ? wiz.exclude.filter((x) => x !== name) : [...wiz.exclude, name] })
  const leaveOutAllShown = (on: boolean) => {
    const names = new Set(medPool.map((m) => m.name))
    set({
      exclude: on
        ? [...wiz.exclude, ...medPool.filter((m) => !left.has(m.name)).map((m) => m.name)]
        : wiz.exclude.filter((x) => !names.has(x)),
    })
  }
  const setTypes = (types: string[]) => {
    const keep = new Set(meta.medicines.filter((m) => types.some((x) => sameType(x, m.type))).map((m) => m.name))
    set({
      types,
      exclude: wiz.exclude.filter((x) => keep.has(x)),
      typeFilter: types.some((x) => sameType(x, wiz.typeFilter)) ? wiz.typeFilter : '',
    })
  }
  const toggleType = (t: string) => setTypes(wiz.types.includes(t) ? wiz.types.filter((x) => x !== t) : [...wiz.types, t])
  const filterRow = (placeholder: string) => (
    <div className="dms-filterrow">
      <input className="settings-input dms-find" placeholder={placeholder} value={wiz.find} onChange={(e) => set({ find: e.target.value })} />
      <button type="button" className={`dms-fchip${!wiz.typeFilter ? ' on' : ''}`} onClick={() => set({ typeFilter: '' })}>All types</button>
      {chipTypes.map((t) => (
        <button key={t} type="button" className={`dms-fchip${wiz.typeFilter === t ? ' on' : ''}`} onClick={() => set({ typeFilter: t })}>{t}</button>
      ))}
    </div>
  )
  /** What the list on screen is, beside the Select all buttons ("245 Tablet medicines"). */
  const poolWords = `${medPool.length}${wiz.typeFilter ? ` ${wiz.typeFilter}` : ''} medicine${medPool.length === 1 ? '' : 's'}${find ? ` matching "${wiz.find.trim()}"` : ''}`
  // The leave-out list of a Types / All medicines report.
  const leaveOut = (
    <>
      {filterRow('Find a medicine to leave out')}
      <div className="dms-bulk">
        <span className="muted">{poolWords}{poolLeft ? ` · ${poolLeft} left out` : ''}</span>
        <button type="button" className="btn btn-neutral btn-sm" disabled={!medPool.length || poolLeft === medPool.length} onClick={() => leaveOutAllShown(true)}>Leave out all {medPool.length}</button>
        <button type="button" className="btn btn-neutral btn-sm" disabled={!poolLeft} onClick={() => leaveOutAllShown(false)}>Put these back</button>
      </div>
      <div className="dms-medgrid">
        {shown.map((m) => (
          <button key={m.name} type="button" className={`dms-med out${left.has(m.name) ? ' on' : ''}`} onClick={() => toggleExclude(m.name)}>
            <b>{m.name}</b><small>{m.type || '—'}{left.has(m.name) ? ' · left out' : ''}</small>
          </button>
        ))}
      </div>
      {moreRow}
      {!medPool.length ? <p className="muted">No medicine found.</p> : null}
    </>
  )

  const canGo = (n: number) => [...Array(n - 1)].every((_, i) => stepOk(wiz, i + 1))
  const basisInfo = BASES.find((b) => b.key === wiz.basis)

  return (
    <div className="modal-backdrop dms-wiz-backdrop" role="presentation" onClick={() => setWiz(null)}>
      <div className="modal-card dms-wiz" role="dialog" aria-modal="true" aria-label="New doctor report" onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => e.key === 'Escape' && setWiz(null)}>
        <div className="modal-head">
          <h2>{wiz.editing ? `Edit report: ${editingName}` : 'New doctor report'}</h2>
          <button type="button" className="icon-btn" onClick={() => setWiz(null)} aria-label="Close">✕</button>
        </div>
        <div className="dms-steps">
          {STEPS.map((s, i) => (
            <button key={s} type="button" disabled={!canGo(i + 1)} className={`${wiz.step === i + 1 ? 'on' : ''}${i + 1 < wiz.step && stepOk(wiz, i + 1) ? ' done' : ''}`}
              onClick={() => set({ step: i + 1 })}>
              <span className="dms-step-n">{i + 1}</span><span>{s}</span>
            </button>
          ))}
        </div>
        <div className="dms-wiz-grid">
          <div className="dms-wiz-body" onScroll={(e) => {
            // Near the end of the list: the next medicines (as the "more below" line does).
            const el = e.currentTarget
            if (more > 0 && el.scrollTop + el.clientHeight > el.scrollHeight - 200) setLimit((n) => Math.max(n, shown.length + SHOWN_MEDS))
          }}>
            {wiz.step === 1 ? (
              <>
                <h3 className="dms-q">Which doctor is this report for?</h3>
                <p className="muted">Tick one or more. Each doctor gets it as his own tab, with his own figures.</p>
                <div className="dms-grid">
                  {meta.doctors.map((d) => (
                    <label key={d} className={`dms-check${wiz.doctors.includes(d) ? ' on' : ''}`}>
                      <input type="checkbox" checked={wiz.doctors.includes(d)}
                        onChange={() => set({ doctors: wiz.doctors.includes(d) ? wiz.doctors.filter((x) => x !== d) : [...wiz.doctors, d] })} />
                      <span>{d}</span>
                      <small>{meta.config.reports.filter((r) => r.doctors.includes(d)).length} report(s)</small>
                    </label>
                  ))}
                </div>
                {!meta.doctors.length ? <p className="dm-empty">No doctor yet. Add doctors or bills with a doctor first.</p> : null}
              </>
            ) : wiz.step === 2 ? (
              <>
                <h3 className="dms-q">What kind of report?</h3>
                <div className="dms-choices">
                  <button type="button" className={`dms-choice big${wiz.kind === 'meds' ? ' on' : ''}`} onClick={() => wiz.kind !== 'meds' && set({ kind: 'meds', items: [], types: [], exclude: [], find: '', typeFilter: '' })}>
                    <span className="dms-kind meds">Selected medicines</span>
                    <b>I will pick the medicines</b>
                    <small>Only the medicines picked are in the report. A medicine can be limited to one batch.</small>
                  </button>
                  <button type="button" className={`dms-choice big${wiz.kind === 'types' ? ' on' : ''}`} onClick={() => wiz.kind !== 'types' && set({ kind: 'types', items: [], types: [], exclude: [], find: '', typeFilter: '' })}>
                    <span className="dms-kind types">Types</span>
                    <b>I will tick the types</b>
                    <small>Every medicine of the ticked types (for example Tablet + Capsule + Syrup). Some medicines can be left out.</small>
                  </button>
                  <button type="button" className={`dms-choice big${wiz.kind === 'all' ? ' on' : ''}`} onClick={() => wiz.kind !== 'all' && set({ kind: 'all', items: [], types: [], exclude: [], find: '', typeFilter: '' })}>
                    <span className="dms-kind all">All medicines</span>
                    <b>Everything on his bills</b>
                    <small>One margin on every medicine the doctor writes (the Regular % way). Some medicines can be left out.</small>
                  </button>
                </div>
              </>
            ) : wiz.step === 3 && wiz.kind === 'meds' ? (
              <>
                <h3 className="dms-q">Click the medicines <span className="muted dms-q-note">· or pick a type and Select all</span></h3>
                {filterRow('Find a medicine (for example PAN)')}
                <div className="dms-bulk">
                  <span className="muted">{poolWords}{poolPicked ? ` · ${poolPicked} picked` : ''}</span>
                  <button type="button" className="btn btn-primary btn-sm" disabled={!medPool.length || poolPicked === medPool.length} onClick={() => pickAllShown(true)}>Select all {medPool.length}</button>
                  <button type="button" className="btn btn-neutral btn-sm" disabled={!poolPicked} onClick={() => pickAllShown(false)}>Clear these</button>
                  {wiz.items.length > poolPicked ? (
                    <button type="button" className="btn btn-neutral btn-sm" onClick={() => set({ items: [] })}>Clear all {wiz.items.length}</button>
                  ) : null}
                </div>
                <div className="dms-medgrid">
                  {shown.map((m) => (
                    <button key={m.name} type="button" className={`dms-med${picked.has(m.name) ? ' on' : ''}`} onClick={() => toggleMed(m.name)}>
                      <b>{m.name}</b><small>{m.type || '—'}</small>
                    </button>
                  ))}
                </div>
                {moreRow}
                {!medPool.length ? <p className="muted">No medicine found.</p> : null}
              </>
            ) : wiz.step === 3 && wiz.kind === 'all' ? (
              <>
                <h3 className="dms-q">Every medicine is in <span className="muted dms-q-note">· click one to leave it out</span></h3>
                {leaveOut}
              </>
            ) : wiz.step === 3 ? (
              <>
                <h3 className="dms-q">Which types?</h3>
                <div className="dms-bulk">
                  <span className="muted">{wiz.types.length} of {meta.types.length} ticked</span>
                  <button type="button" className="btn btn-primary btn-sm" disabled={wiz.types.length === meta.types.length} onClick={() => setTypes([...typesInUseFirst])}>Select all types</button>
                  <button type="button" className="btn btn-neutral btn-sm" disabled={!wiz.types.length} onClick={() => setTypes([])}>Clear</button>
                </div>
                <div className="dms-grid">
                  {typesInUseFirst.map((t) => (
                    <label key={t} className={`dms-check${wiz.types.includes(t) ? ' on' : ''}`}>
                      <input type="checkbox" checked={wiz.types.includes(t)} onChange={() => toggleType(t)} />
                      <span>{t}</span>
                      <small>{typeCount[t.toLowerCase()] || 0}</small>
                    </label>
                  ))}
                </div>
                {wiz.types.length ? (
                  <>
                    <h3 className="dms-q dms-q-sm">Medicines of these types <span className="muted">· click one to leave it out</span></h3>
                    {leaveOut}
                  </>
                ) : (
                  <p className="muted">Tick a type and its medicines show here.</p>
                )}
              </>
            ) : (
              <>
                <h3 className="dms-q">How is the doctor’s margin worked out?</h3>
                <div className="dms-choices">
                  {BASES.map((b) => (
                    <button key={b.key} type="button" className={`dms-choice${wiz.basis === b.key ? ' on' : ''}`} onClick={() => set({ basis: b.key })}>
                      <b>{b.label}</b><small>{b.help}</small>
                    </button>
                  ))}
                </div>
                <div className="dms-valrow">
                  {basisInfo && basisInfo.unit ? (
                    <label className="dm-field">
                      <span className="dm-label">How much? ({basisInfo.unit === '%' ? '%' : 'rupees per unit'})</span>
                      <input className="settings-input dm-num" type="number" min="0" step="0.5" value={wiz.value} placeholder={basisInfo.unit === '%' ? '10' : '5'}
                        onChange={(e) => set({ value: e.target.value })} />
                    </label>
                  ) : null}
                  <label className="dm-field dms-name">
                    <span className="dm-label">Report name (left empty: this)</span>
                    <input className="settings-input" value={wiz.name} placeholder={autoName(wiz)} onChange={(e) => set({ name: e.target.value })} />
                  </label>
                </div>
              </>
            )}
          </div>
          <aside className="dms-side">
            <div className="dms-side-b">
              <span className="dm-label">Doctor ({wiz.doctors.length})</span>
              {wiz.doctors.length ? wiz.doctors.map((d) => <div key={d} className="dms-pitem"><span>{d}</span></div>) : <span className="muted">Step 1.</span>}
            </div>
            <div className="dms-side-b">
              <span className="dm-label">Kind</span>
              {wiz.kind ? <span><span className={`dms-kind ${wiz.kind}`}>{KIND_TEXT[wiz.kind]}</span></span> : <span className="muted">Step 2.</span>}
            </div>
            {wiz.kind === 'meds' ? (
              <div className="dms-side-b">
                <span className="dm-label">Medicines ({wiz.items.length})</span>
                {wiz.items.length ? wiz.items.slice(0, SIDE_MEDS).map((it) => (
                  <div key={it.product} className="dms-pitem">
                    <span title={it.product}>{it.product}</span>
                    <select value={it.batches[0] || ''} aria-label="Batch" onFocus={() => loadBatches(it.product)}
                      onChange={(e) => set({ items: wiz.items.map((x) => (x.product === it.product ? { ...x, batches: e.target.value ? [e.target.value] : [] } : x)) })}>
                      <option value="">All batches</option>
                      {[...new Set([...(batches[it.product] || []), ...it.batches])].map((b) => <option key={b} value={b}>{b}</option>)}
                    </select>
                    <button type="button" className="dms-x" aria-label="Remove" onClick={() => toggleMed(it.product)}>✕</button>
                  </div>
                )) : <span className="muted">Click medicines on the left.</span>}
                {wiz.items.length > SIDE_MEDS ? <span className="muted dms-small">and {wiz.items.length - SIDE_MEDS} more (every batch).</span> : null}
              </div>
            ) : wiz.kind === 'types' || wiz.kind === 'all' ? (
              <>
                {wiz.kind === 'types' ? <div className="dms-side-b">
                  <span className="dm-label">Types ({wiz.types.length})</span>
                  {wiz.types.length ? wiz.types.map((t) => (
                    <div key={t} className="dms-pitem"><span>{t}</span><button type="button" className="dms-x" aria-label="Remove" onClick={() => toggleType(t)}>✕</button></div>
                  )) : <span className="muted">Tick types on the left.</span>}
                </div> : null}
                {wiz.exclude.length ? (
                  <div className="dms-side-b">
                    <span className="dm-label">Left out ({wiz.exclude.length})</span>
                    {wiz.exclude.slice(0, SIDE_MEDS).map((x) => (
                      <div key={x} className="dms-pitem out"><span>{x}</span><button type="button" className="dms-x" aria-label="Put back" onClick={() => toggleExclude(x)}>↺</button></div>
                    ))}
                    {wiz.exclude.length > SIDE_MEDS ? <span className="muted dms-small">and {wiz.exclude.length - SIDE_MEDS} more.</span> : null}
                  </div>
                ) : null}
              </>
            ) : null}
            <div className="dms-side-b">
              <span className="dm-label">Margin</span>
              {wiz.basis ? <span>{basisText(wiz.basis, wiz.value)}</span> : <span className="muted">Step 4.</span>}
            </div>
            <div className="dms-side-b">
              <span className="dm-label">Figures for</span>
              <select className="settings-input" aria-label="Period of the figures" value={periodOf(from, to)}
                onChange={(e) => {
                  const p = PERIODS.find((x) => x.id === e.target.value)
                  if (p) onDates(...p.range(todayLocal()))
                }}>
                <option value="">{from === to ? from : `${from} to ${to}`}</option>
                {PERIODS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
              </select>
            </div>
            {draft ? (
              <div className="dms-side-b">
                <span className="dm-label">In these dates{wiz.basis && wiz.basis !== 'full_profit' && !Number(wiz.value) ? ' (at 10 until a number is typed)' : ''}</span>
                {Object.entries(draft).filter(([d]) => wiz.doctors.includes(d) || draft[d].lines > 0).map(([d, t]) => (
                  <div key={d} className={`dms-prow${wiz.doctors.includes(d) ? ' on' : ''}`}>
                    <span>{wiz.doctors.includes(d) ? '✓ ' : ''}{d}</span>
                    <b>{wiz.basis ? `₹${money(t.margin)}` : `${t.bills} bills`}</b>
                  </div>
                ))}
                <span className="muted dms-small">✓ = this report’s doctors. The others show what they would get.</span>
              </div>
            ) : null}
          </aside>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-neutral" onClick={() => setWiz(null)}>Cancel</button>
          <span className="dm-foot-gap" />
          {wiz.step > 1 ? <button type="button" className="btn btn-neutral" onClick={() => set({ step: wiz.step - 1 })}>← Back</button> : null}
          {wiz.step < 4 ? (
            <button type="button" className="btn btn-primary" disabled={!stepOk(wiz, wiz.step)} onClick={() => set({ step: wiz.step + 1 })}>Next →</button>
          ) : (
            <button type="button" className="btn btn-primary" disabled={saving || ![1, 2, 3, 4].every((n) => stepOk(wiz, n))}
              onClick={async () => {
                setSaving(true)
                try {
                  await onSave(wizToReport(wiz))
                } finally {
                  setSaving(false)
                }
              }}>
              {saving ? 'Saving…' : wiz.editing ? 'Save changes' : 'Save report'}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
