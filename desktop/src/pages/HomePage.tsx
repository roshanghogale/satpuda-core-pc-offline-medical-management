import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react'
import {
  bannerUrl,
  fetchDashboard,
  type DashboardCard,
  type DashboardResponse,
  type HomeQuickAction,
} from '../api'
import { ensureLocalEngine } from '../backend'
import { IS_DEMO } from '../demoMode'
import type { AppNavigate } from '../App'
import { HomeExportDialog } from '../components/HomeExportDialog'
import { registerVoicePage, type VoiceHandler } from '../voice/voiceBus'
import { usePageHotkeys } from '../hooks/usePageHotkeys'
import { QuickActionIcon } from '../quickActionIcons'
import { useBusinessMode } from '../wholesale/mode'
import { WholesaleReportsDialog } from '../wholesale/WholesaleReportsDialog'
import { Panel } from './pageChrome'
import { SummaryCustomize } from '../components/SummaryCustomize'
import { usePageSummary } from '../pageSummaries'
import { fetchStartupAlerts } from '../pagesApi'
import {
  BANNER_PREVIEW_EVENT,
  bannerCssWidth,
  rememberBannerFrameWidth,
} from '../homeBanner'

type Props = {
  onNavigate: AppNavigate
  syncRefreshNonce?: number
  /** Required on purpose. Every page stays mounted once visited, so a page
   *  that does not know whether it is on screen keeps answering the
   *  keyboard from behind another one. An optional prop defaulting to true
   *  let exactly that omission through the compiler. */
  active: boolean
  /** The open store's name: it heads the Home page (it is not in the top bar any more). */
  storeName?: string
}

type QaStyle =
  | 'success'
  | 'primary'
  | 'info'
  | 'secondary'
  | 'danger'
  | 'warning'
  | 'indigo'

const FALLBACK_QUICK_ACTIONS: HomeQuickAction[] = [
  { key: 'new_bill', label: 'New Bill', style: 'success' },
  { key: 'new_purchase', label: 'New Purchase', style: 'primary' },
  { key: 'search_medicine', label: 'Search Medicine', style: 'info' },
  { key: 'contacts', label: 'Contacts', style: 'secondary' },
  { key: 'payments', label: 'Payments', style: 'secondary' },
  { key: 'ledger', label: 'Ledger', style: 'danger' },
  { key: 'alerts', label: 'Alerts', style: 'warning' },
  { key: 'gst_reports', label: 'GST Reports', style: 'success' },
  { key: 'cash_register', label: 'Cash & Expenses', style: 'warning' },
  { key: 'accounts', label: 'Accounts', style: 'info' },
  { key: 'general_products', label: 'General Products', style: 'indigo' },
]

function qaStyle(style: string): QaStyle {
  const allowed: QaStyle[] = [
    'success',
    'primary',
    'info',
    'secondary',
    'danger',
    'warning',
    'indigo',
  ]
  return allowed.includes(style as QaStyle) ? (style as QaStyle) : 'primary'
}

/** Home -> Alerts opens the alerts window with everything due now (19 Oct 2026); it has
 *  "Open Alert & Monitoring" for the full screen. Nothing to show (or no answer): the
 *  Alert & Monitoring screen, as before. */
function openAlertsWindow(onNavigate: AppNavigate) {
  const toSettings = () => onNavigate('settings', { settingsTab: 'alerts', settingsToggle: 'low' })
  void fetchStartupAlerts({ force: true })
    .then((res) => {
      if (res.ok && res.tabs?.length) {
        window.dispatchEvent(
          new CustomEvent('satpuda:show-startup-alerts', { detail: { tabs: res.tabs, title: 'Alerts' } }),
        )
      } else toSettings()
    })
    .catch(toSettings)
}

function handleQuickAction(key: string, onNavigate: AppNavigate) {
  switch (key) {
    case 'new_bill':
      onNavigate('sales')
      break
    case 'new_purchase':
      onNavigate('purchase')
      break
    case 'general_products':
      onNavigate('general_products')
      break
    case 'search_medicine':
    case 'export_inventory':
      onNavigate('inventory')
      break
    case 'export_sales':
      onNavigate('sales_history')
      break
    case 'export_purchases':
      onNavigate('purchase_history')
      break
    case 'contacts':
      onNavigate('settings', { settingsTab: 'contacts', settingsSection: 'doctors' })
      break
    case 'payments':
      onNavigate('payment')
      break
    case 'ledger':
      onNavigate('settings', {
        settingsTab: 'ledger',
        settingsToggle: 'supplier',
      })
      break
    case 'alerts':
      openAlertsWindow(onNavigate)
      break
    case 'cash_register':
      // The day's cash register (Settings > Cash & Expenses, pages/CashRegisterPage.tsx).
      onNavigate('settings', { settingsTab: 'cash_register' })
      break
    case 'accounts':
      // Trial Balance / Profit & Loss / Balance Sheet (Settings > Accounts, pages/AccountsPage.tsx).
      onNavigate('settings', { settingsTab: 'accounts' })
      break
    case 'export_all':
      onNavigate('settings', {
        settingsTab: 'data_system',
        settingsSection: 'export',
      })
      break
    default:
      break
  }
}

const HOME_TODAY_LABELS = ['Today Sales', 'Today Collected', 'Today Bills', 'Customer Due', 'Supplier Due', 'Stock Value']
const HOME_PERIOD_LABELS = ['Month Sales', 'Month Collected', 'Month Bills', 'Year Sales', 'Year Collected', 'Year Bills']

/** "Year Sales (2026-27)" -> year_sales: the card's name in the shop's summary choice. */
function homeCardKey(label: string): string {
  return label.replace(/\(.*\)/g, '').trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '')
}

function StatCell({ card }: { card: DashboardCard }) {
  return (
    <div className="dash-cell">
      <div className="dash-value">{card.value}</div>
      <div className="dash-label">{card.label}</div>
    </div>
  )
}

export function HomePage({ onNavigate, syncRefreshNonce = 0, active, storeName = '' }: Props) {
  const [todayCards, setTodayCards] = useState<DashboardCard[]>([])
  const [periodCards, setPeriodCards] = useState<DashboardCard[]>([])
  const homeSummary = usePageSummary('home')
  const [quickActions, setQuickActions] = useState<HomeQuickAction[]>(
    FALLBACK_QUICK_ACTIONS,
  )
  const [error, setError] = useState('')
  const [wholesaleOpen, setWholesaleOpen] = useState(false)
  const { isWholesale } = useBusinessMode()
  // Kept apart from `error`: that one is worded for a dead local engine and
  // tells you to restart the app. This one means the app is fine and the
  // server is not, and the numbers on screen are zeroes from an empty
  // in-memory database rather than a quiet day.
  const [serverError, setServerError] = useState('')
  const [bannerSrc, setBannerSrc] = useState('')
  const [bannerFailed, setBannerFailed] = useState(false)
  const [exportOpen, setExportOpen] = useState(false)
  // Both of these arrive on the dashboard payload. Neither had a reader before:
  // the banner width only ever resized the old Tk home page, and the Dashboard
  // Sections checkboxes had no consumer at all outside Tk.
  const [bannerWidth, setBannerWidth] = useState(0)
  // Share of the panel (10-100) once the shop chose one; 0 = bannerWidth, an
  // older pixel save, still decides. previewPct is what Settings is typing now.
  const [bannerPct, setBannerPct] = useState(0)
  const [previewPct, setPreviewPct] = useState(0)
  const bannerFrameRef = useRef<HTMLElement>(null)
  const [sections, setSections] = useState<Record<string, boolean>>({})
  // undefined = not read yet (an older engine has no ranking); null = Online copy not ready.
  const [topProducts, setTopProducts] = useState<DashboardResponse['top_products'] | undefined>(undefined)

  usePageHotkeys({
    // The hook has always taken this; no page passed it, so F5 and the
    // rest fired on every page that had ever been opened.
    enabled: active,
    onExport: () => setExportOpen(true),
    onLetter: (k) => {
      if (k === 'b') onNavigate('sales')
      else if (k === 'p') onNavigate('purchase')
      else if (k === 'i') onNavigate('inventory')
      else if (k === 'e') setExportOpen(true)
      else if (k === 'g') onNavigate('settings', { settingsTab: 'gst_reports' })
    },
  })

  const refreshBanner = () => {
    setBannerFailed(false)
    setBannerSrc(bannerUrl())
  }

  const loadDashboard = useCallback(async () => {
    try {
      const dash = await fetchDashboard()
      setTodayCards(dash.today_cards || dash.cards.slice(0, 6))
      setPeriodCards(dash.period_cards || dash.cards.slice(6))
      // Array.isArray, not `?.length`: turning every button OFF gives an EMPTY
      // array, which is falsy -- so the all-off case never reached here and the
      // hardcoded fallback set came back instead of nothing.
      if (Array.isArray(dash.quick_actions)) {
        setQuickActions(dash.quick_actions)
      }
      if (typeof dash.home_banner_size === 'number') {
        setBannerWidth(Math.max(300, Math.min(4000, dash.home_banner_size)))
      }
      if (typeof dash.home_banner_width_pct === 'number') {
        setBannerPct(dash.home_banner_width_pct)
      }
      setPreviewPct(0) // what is saved is what shows now
      if (dash.dashboard_sections) setSections(dash.dashboard_sections)
      if ('top_products' in dash) setTopProducts(dash.top_products ?? null)
      setServerError(dash.server_error || '')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      setError('')
      setServerError('')
      setBannerFailed(false)
      setBannerSrc('')
      const engine = await ensureLocalEngine()
      if (cancelled) return
      if (!engine.ok) {
        setError(engine.error)
        return
      }
      // Only request the image after the local engine is up (avoids a permanent
      // "Banner image not available" from the first failed fetch).
      setBannerSrc(bannerUrl())
      await loadDashboard()
    }
    load()
    const onAppearanceSaved = () => {
      if (cancelled) return
      refreshBanner()
      // Quick Access, the banner width and the Dashboard Sections all live on
      // this payload, and nothing refetched it -- so every one of them only
      // took effect after the whole app was restarted.
      void loadDashboard()
    }
    // Settings -> Banner width, as the operator types: redraw now, not only
    // after Save Appearance. Save then reloads the payload above.
    const onBannerPreview = (e: Event) => {
      setPreviewPct(Number((e as CustomEvent<{ pct?: number }>).detail?.pct) || 0)
    }
    window.addEventListener('satpuda:home-banner-changed', onAppearanceSaved)
    window.addEventListener(BANNER_PREVIEW_EVENT, onBannerPreview)
    return () => {
      cancelled = true
      window.removeEventListener('satpuda:home-banner-changed', onAppearanceSaved)
      window.removeEventListener(BANNER_PREVIEW_EVENT, onBannerPreview)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Settings says "drawn at N px of the M px beside Quick Actions"; M is this
  // panel, and only Home can measure it. Hidden (display:none) reads 0: skipped.
  useEffect(() => {
    const el = bannerFrameRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => {
      if (el.clientWidth > 0) rememberBannerFrameWidth(el.clientWidth)
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // Only while Home is on screen. It stays mounted behind the Sales page, and every
  // bill saved there re-read the year's bills and receipts for these tiles, unseen,
  // on the shop's mobile data (17 Oct 2026). A change made while Home was hidden is
  // shown the moment Home is opened again.
  const dashSeenNonce = useRef(0)
  useEffect(() => {
    if (!syncRefreshNonce || !active) return
    if (dashSeenNonce.current === syncRefreshNonce) return
    dashSeenNonce.current = syncRefreshNonce
    void (async () => {
      try {
        const dash = await fetchDashboard()
        setTodayCards(dash.today_cards || dash.cards.slice(0, 6))
        setPeriodCards(dash.period_cards || dash.cards.slice(6))
        if ('top_products' in dash) setTopProducts(dash.top_products ?? null)
      } catch {
        /* ignore background refresh */
      }
    })()
  }, [syncRefreshNonce, active])

  // ── Voice (test build): "export ughad", "dashboard refresh" ──
  const voiceHandlerRef = useRef<VoiceHandler>(async () => null)
  voiceHandlerRef.current = async (cmd) => {
    if (cmd.intent !== 'page_action') return null
    const act = String(cmd.args?.action || '')
    if (act === 'export') {
      setExportOpen(true)
      return { ok: true, say: 'Export ughadla' }
    }
    if (act === 'refresh') {
      refreshBanner()
      await loadDashboard()
      return { ok: true, say: 'Home dashboard refresh kela' }
    }
    return { ok: false, say: `Home var "${act}" he kaam voice var nahi` }
  }
  useEffect(() => registerVoicePage('home', () => voiceHandlerRef.current), [])

  // Settings → Layout & Lists → Page Summaries, or the button beside the cards (25 Oct 2026):
  // the shop picks which figures show; the figures themselves never change.
  const todayAll = todayCards.length
    ? todayCards
    : HOME_TODAY_LABELS.map((label) => ({ label, value: '…' }))
  const periodAll = periodCards.length
    ? periodCards
    : HOME_PERIOD_LABELS.map((label) => ({ label, value: '…' }))
  const todayShown = todayAll.filter((c) => homeSummary.field(homeCardKey(c.label)))
  const periodShown = periodAll.filter((c) => homeSummary.field(homeCardKey(c.label)))
  return (
    <div className="home-page">
      {/* Never in the demo: there is no local engine there, and this told a
          sales prospect to "Restart with npm run tauri:dev". */}
      {error && !IS_DEMO ? (
        <div className="error">
          Could not open your shop data: {error}. Close and reopen the app.
        </div>
      ) : null}

      {!error && serverError ? (
        <div className="error">
          {serverError} The figures below are not your shop's — they are
          zeroes from an empty database. Do not read them as today's business.
        </div>
      ) : null}

      <div className="home-body">
        <Panel title="Quick Actions" className="qa-frame">
          <div className="qa-col">
            {quickActions.length ? (
              quickActions.map((a, i) => (
                <button
                  key={a.key}
                  type="button"
                  className={`qa-btn qa-${qaStyle(a.style)}`}
                  data-nav-order={i + 1}
                  onClick={() => (a.key === 'gst_reports' ? onNavigate('settings', { settingsTab: 'gst_reports' }) : handleQuickAction(a.key, onNavigate))}
                >
                  <QuickActionIcon actionKey={a.key} size={16} />
                  <span className="qa-label">{a.label}</span>
                </button>
              ))
            ) : (
              <p className="muted qa-empty">
                No quick actions enabled. Turn them on in Settings → Appearance →
                Quick Access.
              </p>
            )}
            {isWholesale ? (
              <button
                type="button"
                className="qa-btn qa-success"
                data-nav-order={quickActions.length + 1}
                onClick={() => setWholesaleOpen(true)}
              >
                <QuickActionIcon actionKey="gst_reports" size={16} />
                <span className="qa-label">Wholesale Reports</span>
              </button>
            ) : null}
          </div>
        </Panel>

        <section
          className="panel banner-frame"
          // Settings -> Appearance -> Banner width, handed to the stylesheet.
          // An inline width on the <img> was not enough: .home-banner-img
          // capped it with max-height, so every value from roughly the panel
          // width up to the 4000 maximum drew the same picture. The variable
          // lets the rule keep "fill the panel" as its no-setting default while
          // the saved number decides the size. The number is a percentage of
          // this panel now (homeBanner.ts): pixels above the panel's width all
          // drew the same banner. An old pixel save still arrives as px.
          ref={bannerFrameRef}
          style={
            bannerWidth || bannerPct || previewPct
              ? ({
                  '--home-banner-width': bannerCssWidth(
                    previewPct || bannerPct,
                    bannerWidth,
                  ),
                } as CSSProperties)
              : undefined
          }
        >
          {storeName.trim() ? (
            <div className="home-store-chip" title={`Open store: ${storeName}`}>
              <span className="home-store-label">Store</span>
              <strong className="home-store-name">{storeName}</strong>
              {isWholesale ? <span className="ws-badge">WHOLESALE</span> : null}
            </div>
          ) : null}
          {bannerSrc && !bannerFailed ? (
            <img
              className="home-banner-img"
              src={bannerSrc}
              alt="Home banner"
              onError={() => setBannerFailed(true)}
            />
          ) : (
            <div className="banner-fallback muted">
              {bannerSrc
                ? 'Banner image not available'
                : 'Loading banner…'}
              {bannerFailed ? (
                <button
                  type="button"
                  className="btn btn-neutral btn-sm"
                  style={{ marginTop: 8 }}
                  onClick={refreshBanner}
                >
                  Retry
                </button>
              ) : null}
            </div>
          )}
        </section>
      </div>

      {sections.home_dashboard !== false ? (
      <Panel
        title="Dashboard"
        className={homeSummary.show ? '' : 'dash-off'}
        headRight={<SummaryCustomize page="home" />}
        bare={!homeSummary.show}
      >
        {homeSummary.show ? (
        <>
        {todayShown.length ? (
        <div className="dash-row">
          {todayShown.map((c) => (
            <StatCell key={c.label} card={c} />
          ))}
        </div>
        ) : null}
        {todayShown.length && periodShown.length ? <hr className="dash-sep" /> : null}
        {periodShown.length ? (
        <div className="dash-row dash-row-period">
          {periodShown.map((c) => (
            <StatCell key={c.label} card={c} />
          ))}
        </div>
        ) : null}
        </>
        ) : null}
      </Panel>
      ) : null}

      {/* Best Selling ranking (owner, 30 Dec 2026): today's top five, or the latest day with
          sales; the full report with supplier-wise purchases is Alert & Monitoring -> Top
          Selling. Hidden with the dashboard figures (Settings -> Appearance -> Dashboard
          Sections), so the counter screen shows no takings. */}
      {sections.home_dashboard !== false && homeSummary.show && topProducts !== undefined ? (
        <Panel
          title={`Best Selling${topProducts?.label ? ` — ${topProducts.label}` : ''}`}
          className="home-top-panel"
          headRight={
            <div className="home-top-head">
              {topProducts?.rows.length ? (
                <span className="muted">
                  {topProducts.bills ?? 0} bill{(topProducts.bills ?? 0) === 1 ? '' : 's'} · ₹
                  {Number(topProducts.sales || 0).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                </span>
              ) : null}
              <button
                type="button"
                className="btn btn-neutral btn-sm"
                onClick={() => onNavigate('settings', { settingsTab: 'alerts', settingsToggle: 'top' })}
              >
                Full report →
              </button>
            </div>
          }
        >
          {topProducts === null ? (
            <p className="muted home-top-empty">
              The best-selling list needs this PC&apos;s copy of the shop&apos;s books; it is being made. Open Home again in a minute.
            </p>
          ) : topProducts.unavailable ? (
            <p className="muted home-top-empty">
              This PC works Online: the shop&apos;s books are on the server, and this build cannot read them for the
              best-selling list yet. An Offline-first PC of the shop shows it.
            </p>
          ) : !topProducts.rows.length ? (
            <p className="muted home-top-empty">No sales in the last 7 days.</p>
          ) : (
            <div className="home-top">
              {topProducts.rows.map((r) => (
                <div key={`${r.rank}-${r.name}-${r.pack}`} className={`home-top-cell${r.rank === 1 ? ' top1' : ''}`}>
                  <span className="home-top-rank">{r.rank}</span>
                  <div className="home-top-text">
                    <div className="home-top-name" title={`${r.name}${r.pack ? ` (${r.pack})` : ''}`}>
                      {r.name}
                      {r.pack ? <span className="muted"> · {r.pack}</span> : null}
                    </div>
                    <div className="home-top-qty">
                      {/* "1100 tab = 11 strips": the units bold, the strips beside them */}
                      <b>{r.qty_text.split(' = ')[0]}</b>
                      {r.qty_text.includes(' = ') ? <span> ({r.qty_text.split(' = ')[1]})</span> : null} · ₹
                      {Number(r.sales || 0).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                    </div>
                    <div className="home-top-qty">
                      {r.bills} bill{r.bills === 1 ? '' : 's'}
                    </div>
                    <div className="home-top-sup" title={r.supplier || 'Unknown supplier'}>
                      {r.supplier || 'Unknown supplier'}
                      {r.suppliers_n > 1 ? ` +${r.suppliers_n - 1}` : ''}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Panel>
      ) : null}
      <HomeExportDialog open={exportOpen} onClose={() => setExportOpen(false)} />
      <WholesaleReportsDialog open={wholesaleOpen} onClose={() => setWholesaleOpen(false)} />
    </div>
  )
}
