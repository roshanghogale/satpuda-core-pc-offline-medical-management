/** Settings -> Alert & Monitoring -> Top Selling (owner, 30 Dec 2026):
 *  "Daily Best Selling Products & Supplier Analysis".
 *
 *  Any day, week, month or date range: every product ranked by what sold (units, or rupees),
 *  with its sold quantity, bills and total sales, the supplier it was last bought from and,
 *  opened, every supplier it was ever bought from with their quantity and purchase rate.
 *  Day-wise totals under the ranking when the period has more than one day. Export / Print
 *  through the same box as the other alert lists.
 *
 *  Every figure comes from the engine (core/top_selling_report.py), read from the sales,
 *  purchase and medicine books as they are; nothing is stored twice.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { usePageHotkeys } from '../../hooks/usePageHotkeys'
import {
  fetchTopSelling,
  type TopSellingPeriod,
  type TopSellingProduct,
  type TopSellingReport,
} from '../../settingsApi'
import { Help, Note, PanelTitle, SaveBtn } from '../settings/SettingsChrome'
import { MenuButton, money, rupees, type MenuItem } from './AlertBoard'
import { runAlertExport, type AlertExportHow, type AlertSection } from './alertExport'
import '../../styles/alerts.css'

const LIMITS = [10, 25, 50, 100, 0]
const RANK_COLUMNS = ['Rank', 'Medicine', 'Pack', 'Type', 'Sold Qty', 'Bills', 'Total Sales', 'Share %', 'Supplier', 'Suppliers']
const SUPPLIER_COLUMNS = [
  'Medicine',
  'Pack',
  'Supplier',
  'Purchases',
  'Purchased Qty',
  'Free Qty',
  'Last Rate',
  'Lowest Rate',
  'Highest Rate',
  'Last Purchase',
  'Bill No',
]
const DAY_COLUMNS = ['Date', 'Bills', 'Sold Qty', 'Total Sales', 'Top product', 'Top Qty', 'Top Sales']

function iso(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function todayIso(): string {
  return iso(new Date())
}

function addDays(isoDay: string, n: number): string {
  const d = new Date(`${isoDay}T00:00:00`)
  d.setDate(d.getDate() + n)
  return iso(d)
}

function monthOf(isoDay: string): string {
  return isoDay.slice(0, 7)
}

function addMonths(ym: string, n: number): string {
  const [y, m] = ym.split('-').map(Number)
  const d = new Date(y, m - 1 + n, 1)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

/** 'YYYY-MM-DD' -> '30 Dec 2026' (the engine's own label is used once it answers). */
/** The financial year (April to March) an ISO day falls in, by its first calendar year. */
function fyOf(isoDay: string): number {
  const d = new Date(`${isoDay}T00:00:00`)
  return d.getMonth() + 1 >= 4 ? d.getFullYear() : d.getFullYear() - 1
}

/** The running financial year and the six before it, newest first. */
function fyChoices(): number[] {
  const now = fyOf(todayIso())
  return Array.from({ length: 7 }, (_, i) => now - i)
}

function showDay(isoDay: string): string {
  const d = new Date(`${isoDay}T00:00:00`)
  if (Number.isNaN(d.getTime())) return isoDay
  return d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
}

function pct(v: number): string {
  return `${Number(v || 0).toFixed(1)}%`
}

function rateText(r: { last_rate: number; min_rate: number; max_rate: number; opening_stock?: boolean }): string {
  if (r.opening_stock) return 'opening stock'
  if (!r.last_rate && !r.min_rate) return '—'
  return money(r.last_rate)
}

export function TopSellingPanel() {
  const [period, setPeriod] = useState<TopSellingPeriod>('day')
  const [day, setDay] = useState(todayIso)
  // any day of the week (the engine takes Monday to Sunday around it)
  const [week, setWeek] = useState(todayIso)
  const [month, setMonth] = useState(() => monthOf(todayIso()))
  // the financial year's first calendar year: 2026 = April 2026 to March 2027
  const [fy, setFy] = useState(() => fyOf(todayIso()))
  const [from, setFrom] = useState(() => addDays(todayIso(), -6))
  const [to, setTo] = useState(todayIso)
  const [order, setOrder] = useState<'qty' | 'sales'>('qty')
  const [limit, setLimit] = useState(25)
  const [search, setSearch] = useState('')
  const [report, setReport] = useState<TopSellingReport | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  const [open, setOpen] = useState<Record<number, boolean>>({})
  const [selected, setSelected] = useState<number | null>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const helpRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const close = (e: MouseEvent) => {
      const box = helpRef.current?.querySelector('details')
      if (box?.open && !helpRef.current?.contains(e.target as Node)) box.open = false
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])

  const value =
    period === 'day' ? day : period === 'week' ? week : period === 'month' ? month : period === 'year' ? String(fy) : `${from}..${to}`

  const load = useCallback(async () => {
    setLoading(true)
    setErr('')
    try {
      const rep = await fetchTopSelling({ period, value, limit, order })
      if (!rep.ok) {
        setErr(rep.error || 'The report could not be read.')
        return
      }
      setReport(rep)
      setOpen({})
      setSelected(null)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setLoading(false)
    }
  }, [period, value, limit, order])

  useEffect(() => {
    if (period === 'range' && (!from || !to)) return
    void load()
  }, [load, period, from, to])

  usePageHotkeys({ onSave: () => void load() })

  /** ◀ / ▶: the previous / next day, week, month or a range of the same length. */
  function step(n: number) {
    if (period === 'day') setDay((d) => addDays(d, n))
    else if (period === 'week') setWeek((d) => addDays(d, 7 * n))
    else if (period === 'month') setMonth((m) => addMonths(m, n))
    else if (period === 'year') setFy((y) => y + n)
    else {
      const len = Math.round((new Date(`${to}T00:00:00`).getTime() - new Date(`${from}T00:00:00`).getTime()) / 86400000) + 1
      setFrom((f) => addDays(f, len * n))
      setTo((t) => addDays(t, len * n))
    }
  }

  function goToday() {
    const t = todayIso()
    setDay(t)
    setWeek(t)
    setMonth(monthOf(t))
    setFy(fyOf(t))
    setFrom(addDays(t, -6))
    setTo(t)
  }

  const products = useMemo(() => {
    const all = report?.products || []
    const words = search.trim().toLowerCase().split(/\s+/).filter(Boolean)
    if (!words.length) return all
    return all.filter((p) => {
      const text = [p.name, p.pack, p.type, p.supplier, ...p.suppliers.map((s) => s.supplier)].join(' ').toLowerCase()
      return words.every((w) => text.includes(w))
    })
  }, [report, search])

  const multiSupplier = useMemo(() => products.filter((p) => p.suppliers_n > 1).length, [products])
  // the share bars are drawn against the biggest share on screen, so they read at a glance
  const maxShare = useMemo(() => Math.max(0, ...products.map((p) => Number(p.share_pct) || 0)), [products])

  /** "December 2026" / "Week of 28 Dec 2026" / the engine's own label. */
  const heading = useMemo(() => {
    if (!report) return ''
    if (period === 'month') {
      const d = new Date(`${month}-01T00:00:00`)
      return Number.isNaN(d.getTime()) ? report.label : d.toLocaleDateString('en-IN', { month: 'long', year: 'numeric' })
    }
    if (period === 'week') return `Week ${report.label}`
    if (period === 'year') return `${report.label} (Apr ${fy} - Mar ${fy + 1})`
    return report.label
  }, [report, period, month, fy])

  function rankRows(list: TopSellingProduct[]): unknown[][] {
    return list.map((p) => [
      p.rank,
      p.name,
      p.pack,
      p.type,
      p.qty_text,
      p.bills,
      p.sales,
      p.share_pct,
      p.supplier || 'Unknown supplier',
      p.suppliers_n,
    ])
  }

  function supplierRows(list: TopSellingProduct[]): unknown[][] {
    const out: unknown[][] = []
    for (const p of list) {
      for (const s of p.suppliers) {
        out.push([
          p.name,
          p.pack,
          s.supplier,
          s.purchases,
          s.qty,
          s.free_qty,
          s.last_rate,
          s.min_rate,
          s.max_rate,
          s.last_date ? showDay(s.last_date) : s.opening_stock ? 'opening stock' : '',
          s.last_bill,
        ])
      }
      if (!p.suppliers.length) out.push([p.name, p.pack, 'Unknown supplier', 0, 0, 0, '', '', '', '', ''])
    }
    return out
  }

  function dayRows(): unknown[][] {
    return (report?.by_day || []).map((d) => [d.day, d.bills, d.qty, d.sales, d.top_name ? `${d.top_name}${d.top_pack ? ` (${d.top_pack})` : ''}` : '', d.top_qty_text, d.top_sales])
  }

  const title = `Top Selling - ${report?.label || showDay(day)}`
  const subtitle = `${order === 'sales' ? 'by sales value' : 'by quantity'}${limit ? `, top ${limit}` : ''}`

  function sections(what: 'rank' | 'suppliers' | 'all'): AlertSection[] {
    const out: AlertSection[] = []
    if (what === 'rank' || what === 'all') {
      out.push({ title: `${title} (${subtitle})`, columns: RANK_COLUMNS, rows: rankRows(products) })
    }
    if (what === 'suppliers' || what === 'all') {
      out.push({ title: `Supplier-wise purchases — ${report?.label || ''}`, columns: SUPPLIER_COLUMNS, rows: supplierRows(products) })
    }
    if (what === 'all' && (report?.by_day.length || 0) > 1) {
      out.push({ title: `Day-wise — ${report?.label || ''}`, columns: DAY_COLUMNS, rows: dayRows() })
    }
    return out
  }

  async function doExport(how: AlertExportHow, what: 'rank' | 'suppliers' | 'all') {
    setBusy(true)
    setErr('')
    setMsg('')
    try {
      setMsg(
        await runAlertExport({
          title,
          sections: sections(what),
          how,
          pageLayout: 'landscape',
          fileName: `Top_Selling_${report?.from || day}${report && report.to !== report.from ? `_${report.to}` : ''}`,
        }),
      )
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const n = products.length
  const exportItems: MenuItem[] = [
    { key: 'h1', heading: `Ranking (${n})` },
    { key: 'pdf', label: 'PDF', disabled: !n, onPick: () => void doExport('pdf', 'rank') },
    { key: 'xlsx', label: 'Excel', disabled: !n, onPick: () => void doExport('xlsx', 'rank') },
    { key: 'csv', label: 'CSV', disabled: !n, onPick: () => void doExport('csv', 'rank') },
    { key: 's1', separator: true },
    { key: 'h2', heading: 'Ranking + supplier-wise purchases' },
    { key: 'all_pdf', label: 'PDF', hint: 'every list', disabled: !n, onPick: () => void doExport('pdf', 'all') },
    { key: 'all_xlsx', label: 'Excel', hint: 'one sheet each', disabled: !n, onPick: () => void doExport('xlsx', 'all') },
    { key: 'sup_csv', label: 'Supplier-wise — CSV', disabled: !n, onPick: () => void doExport('csv', 'suppliers') },
  ]
  const printItems: MenuItem[] = [
    { key: 'h', heading: 'Print the ranking' },
    { key: 'printer', label: 'Normal printer', hint: 'A4 landscape', onPick: () => void doExport('printer', 'rank') },
    { key: 'dm_a4', label: 'Dot matrix', hint: 'A4', onPick: () => void doExport('dm_a4', 'rank') },
    { key: 'dm_a5', label: 'Dot matrix', hint: 'A5', onPick: () => void doExport('dm_a5', 'rank') },
    { key: 's', separator: true },
    { key: 'all_printer', label: 'With supplier-wise', hint: 'normal printer', onPick: () => void doExport('printer', 'all') },
  ]

  const totals = report?.totals
  const stats: { label: string; value: string; tone?: string }[] = totals
    ? [
        { label: 'Products', value: String(totals.products) },
        { label: 'Bills', value: String(totals.bills) },
        { label: 'Units sold', value: String(totals.qty) },
        { label: 'Total sales', value: rupees(totals.sales), tone: 'info' },
        { label: 'From 2+ suppliers', value: String(multiSupplier) },
      ]
    : []

  const allOpen = n > 0 && products.every((p) => open[p.rank])

  return (
    <>
      <div className="alx-head-row">
        <div className="alx-head-text">
          <PanelTitle>Top Selling{heading ? ` — ${heading}` : ''}</PanelTitle>
          <Note>
            Best-selling products of a day, week, month or date range, with the supplier each was bought
            from. Click a row for its supplier-wise quantity and purchase rate. F5 refreshes.
          </Note>
        </div>
        <div className="alx-summary">
          {stats.map((s) => (
            <div key={s.label} className={`alx-stat ${s.tone || ''}`}>
              <b>{s.value}</b>
              <span>{s.label}</span>
            </div>
          ))}
        </div>
        <div className="alx-head-help" ref={helpRef}>
          <Help title="How this is counted">
            Sold quantity is in the units the bill counts (tablets for strip medicines, with the strips
            beside it); the period&apos;s sales returns come off it and off the total sales. Total sales is
            the sum of the bill lines. Rank by quantity or by sales value. Supplier is the one the product
            was last bought from; opened, the row lists every supplier it was ever bought from with the
            number of purchase bills, packs bought (plus free), the rate per pack on the newest bill and the
            lowest and highest ever paid — the spread shows where it was bought cheaper. A product with no
            purchase bill shows the supplier written on its opening stock. Deleted bills and unsaved drafts
            are left out. Nothing is written: the report reads the sales, purchase and stock books as they are.
          </Help>
        </div>
      </div>
      <div className="alx-panel tsp">
        <div className="iset-bar tsp-bar">
          <label className="iset-field short">
            <span>Period</span>
            <select className="settings-input" value={period} onChange={(e) => setPeriod(e.target.value as TopSellingPeriod)}>
              <option value="day">Day</option>
              <option value="week">Week</option>
              <option value="month">Month</option>
              <option value="year">Year (Apr - Mar)</option>
              <option value="range">Date range</option>
            </select>
          </label>
          {period === 'day' ? (
            <label className="iset-field date">
              <span>Date</span>
              <input type="date" className="settings-input" value={day} max={todayIso()} onChange={(e) => e.target.value && setDay(e.target.value)} />
            </label>
          ) : null}
          {period === 'week' ? (
            <label className="iset-field date">
              <span>Any day of the week</span>
              <input type="date" className="settings-input" value={week} onChange={(e) => e.target.value && setWeek(e.target.value)} />
            </label>
          ) : null}
          {period === 'month' ? (
            <label className="iset-field mid">
              <span>Month</span>
              <input type="month" className="settings-input" value={month} onChange={(e) => e.target.value && setMonth(e.target.value)} />
            </label>
          ) : null}
          {period === 'year' ? (
            <label className="iset-field mid">
              <span>Financial year</span>
              <select className="settings-input" value={fy} onChange={(e) => setFy(Number(e.target.value))}>
                {fyChoices().map((y) => (
                  <option key={y} value={y}>
                    {y}-{String(y + 1).slice(2)}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {period === 'range' ? (
            <>
              <label className="iset-field date">
                <span>From</span>
                <input type="date" className="settings-input" value={from} onChange={(e) => e.target.value && setFrom(e.target.value)} />
              </label>
              <label className="iset-field date">
                <span>To</span>
                <input type="date" className="settings-input" value={to} onChange={(e) => e.target.value && setTo(e.target.value)} />
              </label>
            </>
          ) : null}
          <div className="tsp-step" role="group" aria-label="Previous / next period">
            <button type="button" className="settings-action-btn iset-secondary" title="Previous" onClick={() => step(-1)}>
              ◀
            </button>
            <button type="button" className="settings-action-btn iset-secondary" title="Next" onClick={() => step(1)}>
              ▶
            </button>
            <button type="button" className="settings-action-btn iset-secondary" onClick={goToday}>
              Today
            </button>
          </div>
          <label className="iset-field short">
            <span>Rank by</span>
            <select className="settings-input" value={order} onChange={(e) => setOrder(e.target.value as 'qty' | 'sales')}>
              <option value="qty">Quantity sold</option>
              <option value="sales">Sales value</option>
            </select>
          </label>
          <label className="iset-field short">
            <span>Show</span>
            <select className="settings-input" value={limit} onChange={(e) => setLimit(Number(e.target.value))}>
              {LIMITS.map((l) => (
                <option key={l} value={l}>
                  {l ? `Top ${l}` : 'All products'}
                </option>
              ))}
            </select>
          </label>
          <label className="iset-field grow">
            <span>Search</span>
            <input
              ref={searchRef}
              className="settings-input"
              value={search}
              placeholder="Medicine, pack, supplier…"
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          <div className="iset-bar-actions">
            <SaveBtn label={loading ? 'Reading…' : 'Refresh (F5)'} saving={loading} onClick={() => void load()} />
          </div>
        </div>
        {err ? <p className="iset-callout warn">{err}</p> : null}
        {msg ? <p className="iset-callout">{msg}</p> : null}

        <div className="alx-table-wrap tsp-wrap">
          <table className="alx-table tsp-table">
            <thead>
              <tr>
                <th className="num">#</th>
                <th>Medicine</th>
                <th>Pack</th>
                <th>Type</th>
                <th className="num">Sold Qty</th>
                <th className="num">Bills</th>
                <th className="num">Total Sales</th>
                <th className="num">Share</th>
                <th>Supplier (last bought from)</th>
                <th className="num" title="Suppliers this product was bought from">
                  Suppliers
                </th>
              </tr>
            </thead>
            <tbody>
              {!products.length ? (
                <tr>
                  <td className="alx-empty" colSpan={10}>
                    {loading
                      ? 'Reading the bills…'
                      : search.trim()
                        ? `Nothing matches “${search.trim()}”.`
                        : report
                          ? `No sales ${report.label ? `on ${report.label}` : 'in this period'}.`
                          : ''}
                  </td>
                </tr>
              ) : (
                products.map((p) => {
                  const isOpen = Boolean(open[p.rank])
                  const spread = p.suppliers_n > 1 && p.rate_high > p.rate_low
                  return [
                    <tr
                      key={p.rank}
                      className={`alx-row tsp-row${selected === p.rank ? ' is-selected' : ''}${isOpen ? ' is-open' : ''}`}
                      onClick={() => {
                        setSelected(p.rank)
                        setOpen((o) => ({ ...o, [p.rank]: !o[p.rank] }))
                      }}
                    >
                      <td className="num">
                        <span className={`tsp-rank${p.rank <= 3 ? ` top${p.rank}` : ''}`}>{p.rank}</span>
                      </td>
                      <td className="alx-name">
                        <span className={`alx-caret${isOpen ? '' : ' shut'}`} aria-hidden>
                          ▾
                        </span>{' '}
                        {p.name}
                        {p.returned_qty ? (
                          <span className="tsp-note" title="Returned in this period (already deducted)">
                            {' '}
                            −{p.returned_qty} returned
                          </span>
                        ) : null}
                      </td>
                      <td>{p.pack}</td>
                      <td>{p.type}</td>
                      <td className="num">{p.qty_text}</td>
                      <td className="num">{p.bills}</td>
                      <td className="num">{money(p.sales)}</td>
                      <td className="num">
                        <span className="tsp-share">
                          <span
                            className="tsp-share-bar"
                            style={{ width: `${maxShare > 0 ? Math.min(100, (100 * p.share_pct) / maxShare) : 0}%` }}
                          />
                          {pct(p.share_pct)}
                        </span>
                      </td>
                      <td>{p.supplier || <span className="alx-dim">Unknown supplier</span>}</td>
                      <td className="num">
                        {p.suppliers_n}
                        {spread ? (
                          <span className="alx-pill warn" title="Bought at different rates: see the supplier rows">
                            ₹{money(p.rate_low)}–{money(p.rate_high)}
                          </span>
                        ) : null}
                      </td>
                    </tr>,
                    isOpen ? (
                      <tr key={`${p.rank}-s`} className="tsp-detail">
                        <td colSpan={10}>
                          {p.suppliers.length ? (
                            <table className="tsp-sub">
                              <thead>
                                <tr>
                                  <th>Supplier</th>
                                  <th className="num">Purchase bills</th>
                                  <th className="num">Packs bought</th>
                                  <th className="num">Free</th>
                                  <th className="num">Last rate / pack</th>
                                  <th className="num">Lowest</th>
                                  <th className="num">Highest</th>
                                  <th>Last purchase</th>
                                  <th>Bill no</th>
                                </tr>
                              </thead>
                              <tbody>
                                {p.suppliers.map((s) => (
                                  <tr key={s.supplier}>
                                    <td className="alx-name">{s.supplier}</td>
                                    <td className="num">{s.opening_stock ? '—' : s.purchases}</td>
                                    <td className="num">{s.opening_stock ? '—' : s.qty}</td>
                                    <td className="num">{s.opening_stock ? '—' : s.free_qty || ''}</td>
                                    <td className={`num${p.suppliers_n > 1 && s.last_rate && s.last_rate === p.rate_low ? ' tsp-cheapest' : ''}`}>
                                      {rateText(s)}
                                    </td>
                                    <td className="num">{s.min_rate ? money(s.min_rate) : ''}</td>
                                    <td className="num">{s.max_rate ? money(s.max_rate) : ''}</td>
                                    <td>{s.last_date ? showDay(s.last_date) : s.opening_stock ? 'opening stock' : ''}</td>
                                    <td>{s.last_bill}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          ) : (
                            <p className="alx-dim tsp-none">No purchase bill of this product on this PC, and no supplier on its stock rows.</p>
                          )}
                        </td>
                      </tr>
                    ) : null,
                  ]
                })
              )}
            </tbody>
          </table>
        </div>

        {(report?.by_day.length || 0) > 1 ? (
          <details className="tsp-days">
            <summary>
              Day-wise totals — {report?.by_day.length} days with sales
            </summary>
            <div className="alx-table-wrap">
              <table className="alx-table">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th className="num">Bills</th>
                    <th className="num">Units sold</th>
                    <th className="num">Total Sales</th>
                    <th>Top product of the day</th>
                    <th className="num">Its Qty</th>
                    <th className="num">Its Sales</th>
                  </tr>
                </thead>
                <tbody>
                  {report?.by_day.map((d) => (
                    <tr key={d.date} className="alx-row">
                      <td>{d.day}</td>
                      <td className="num">{d.bills}</td>
                      <td className="num">{d.qty}</td>
                      <td className="num">{money(d.sales)}</td>
                      <td className="alx-name">
                        {d.top_name}
                        {d.top_pack ? <span className="alx-dim"> ({d.top_pack})</span> : null}
                      </td>
                      <td className="num">{d.top_qty_text}</td>
                      <td className="num">{money(d.top_sales)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        ) : null}

        <div className="alx-panel-bar">
          <span className="alx-foot-msg">
            {busy
              ? 'Working…'
              : report
                ? `${n} product${n === 1 ? '' : 's'}${search.trim() ? ` of ${report.products.length}` : ''} · ${subtitle}`
                : ''}
          </span>
          <button
            type="button"
            className="btn btn-neutral"
            disabled={!n}
            onClick={() => {
              const next: Record<number, boolean> = {}
              if (!allOpen) for (const p of products) next[p.rank] = true
              setOpen(next)
            }}
          >
            {allOpen ? 'Collapse all' : 'Expand all suppliers'}
          </button>
          <span className="alx-foot-sep" />
          <MenuButton label="Export" items={exportItems} disabled={busy || !n} />
          <MenuButton label="Print" items={printItems} disabled={busy || !n} />
        </div>
      </div>
    </>
  )
}
