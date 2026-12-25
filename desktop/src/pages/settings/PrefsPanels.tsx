/** Appearance, Layout & Lists, Sales & Billing — mirrors Tk settings tabs. */

import { useRef, useState } from 'react'
import type { DesktopUiPrefs } from '../../api'
import {
  imageFileToBase64,
  uploadHomeBanner,
  saveSettingsSection,
  type SettingsBundle,
} from '../../settingsApi'
import { applyFontSize } from '../../theme'
import { ThresholdsPanel } from './InteractivePanels'
import { BannerWidthField } from './BannerWidthField'
import {
  Check,
  Field,
  Frame,
  Help,
  Note,
  PanelTitle,
  SaveBar,
  SaveBtn,
} from './SettingsChrome'
import { ListEditor } from './ListEditor'
import { ModernCombo } from '../ModernCombo'
import { FolderInput } from './FolderInput'
import '../../styles/prefs-settings.css'
import { PageSummariesPanel } from './PageSummariesPanel'
import { PurchaseFieldsPanel } from './PurchaseFieldsPanel'

type Opts = SettingsBundle['options']

const ROW_FIELDS = [
  ['billing_rows', 'Sales / Billing rows', 4, 30],
  ['inventory_rows', 'Inventory rows', 5, 50],
  ['sales_history_rows', 'Sales History rows', 5, 50],
  ['purchase_history_rows', 'Purchase History rows', 5, 50],
  ['purchase_rows', 'Purchase rows', 2, 20],
  ['customers_rows', 'Customers rows', 5, 50],
  ['doctors_rows', 'Doctors rows', 2, 20],
  ['suppliers_rows', 'Suppliers rows', 2, 20],
] as const

const SALES_PARTIAL_KEYS: Record<string, string[]> = {
  billing_layout: [
    'history_scope',
    'payment_mode_enabled',
    'payment_mode_position',
    'item_discount_mode',
    'billing_show_item_discount',
    'billing_show_margin_column',
    'billing_show_total_margin',
    'billing_margin_loss_warning',
    'billing_margin_display_mode',
    'billing_margin_cost_with_gst',
    'require_doctor_for_other_schedules',
    'default_doctor',
  ],
  batch_picker: ['batch_sort_order', 'show_zero_stock', 'hide_expiry_month'],
  sales_return: ['sales_return_lookup_days'],
  sales_bills: ['pdf_save_layout', 'sales_bill_save_dir'],
  upi_payment: ['upi_qr_enabled', 'upi_id', 'upi_qr_amount_mode'],
  autosave: ['autosave_enabled', 'autosave_interval_seconds'],
}

const SALES_SAVE_LABELS: Record<string, string> = {
  billing_layout: 'Save Billing Layout & FY',
  batch_picker: 'Save Batch Picker Settings',
  sales_return: 'Save Sales Return Settings',
  sales_bills: 'Save Sales Bill Settings',
  upi_payment: 'Save UPI Settings',
  autosave: 'Save Autosave Settings',
}

/** Settings > Sales & Billing: the doctor a new Sales bill starts with. */
function DefaultDoctorField({
  value,
  doctors,
  onChange,
}: {
  value: string
  doctors?: { name: string; phone?: string; reg_no?: string }[]
  onChange: (v: string) => void
}) {
  const names: { name: string; extra: string }[] = []
  const seen = new Set<string>()
  for (const d of doctors || []) {
    const name = String(d.name || '').trim()
    if (!name || seen.has(name.toUpperCase())) continue
    seen.add(name.toUpperCase())
    const extra = [d.phone, d.reg_no ? `Reg ${d.reg_no}` : '']
      .map((x) => String(x || '').trim())
      .filter(Boolean)
      .join(' · ')
    names.push({ name, extra })
  }
  names.sort((a, b) => a.name.localeCompare(b.name))
  const cur = value.trim()
  // A saved doctor since removed from the list still shows, so the box never
  // claims "None" while new bills keep starting with that name.
  const missing = Boolean(cur) && !seen.has(cur.toUpperCase())
  // The app's own list, not a native <select>: on the owner's PC (WebView2, Windows 11) the
  // native drop-down of this box opened as an empty black box. Typing filters the doctors;
  // only a picked doctor (or an emptied box = None) is taken, anything else typed goes back.
  const [draft, setDraft] = useState<string | null>(null)
  const commitTyped = () => {
    if (draft == null) return
    const t = draft.trim()
    if (!t) onChange('')
    else {
      const hit = names.find((n) => n.name.toUpperCase() === t.toUpperCase())
      if (hit) onChange(hit.name)
    }
    setDraft(null)
  }
  return (
    <div className="prefs-default-doctor">
      <Field label="Default doctor">
        <div className="prefs-inline">
          <ModernCombo
            className="settings-input"
            value={draft ?? cur}
            onChange={(v) => setDraft(v)}
            onPick={(it) => {
              setDraft(null)
              onChange(it.label)
            }}
            onBlur={commitTyped}
            items={names.map((n) => ({ id: n.name, label: n.name, meta: n.extra || undefined }))}
            minChars={0}
            filterLocal
            listLabel="Doctors"
            emptyText={names.length ? 'No doctor of that name' : 'No doctors saved yet'}
            placeholder="None — new bills start without a doctor"
            disabled={!doctors && !cur}
          />
          {cur ? (
            <button
              type="button"
              className="settings-action-btn prefs-btn-secondary prefs-btn-small"
              onClick={() => {
                setDraft(null)
                onChange('')
              }}
            >
              None
            </button>
          ) : null}
        </div>
      </Field>
      <p className="prefs-check-hint">
        {missing
          ? `${cur} is not in the doctors list any more; new bills still start with this name.`
          : doctors
            ? names.length
              ? 'Every new Sales bill starts with this doctor and their number. Clear or change it on a bill when needed.'
              : 'No doctors saved yet. Add them in Contacts > Doctors.'
            : 'Loading the doctors list…'}
      </p>
    </div>
  )
}

function pickKeys(
  src: Record<string, unknown>,
  keys: string[],
): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const k of keys) {
    if (k in src) out[k] = src[k]
  }
  return out
}

export function AppearancePanel({
  sectionId,
  appearance,
  setAppearance,
  opts,
  saving,
  onSaveAppearance,
  prefs,
  currentTheme,
  currentThemePack,
  onPrefsChange,
  onRequestRestart,
}: {
  sectionId: string
  appearance: Record<string, unknown>
  setAppearance: React.Dispatch<React.SetStateAction<Record<string, unknown>>>
  opts: Opts
  saving: boolean
  onSaveAppearance: () => void
  prefs: DesktopUiPrefs
  currentTheme?: string
  currentThemePack?: string
  onPrefsChange: (prefs: DesktopUiPrefs) => void
  onRequestRestart?: (message?: string) => void
}) {
  const [bannerBusy, setBannerBusy] = useState(false)
  const bannerInputRef = useRef<HTMLInputElement>(null)
  const [bannerNote, setBannerNote] = useState('')
  const qa = (appearance.quick_access || {}) as Record<string, boolean>
  const dash = (appearance.dashboard_sections || {}) as Record<string, boolean>
  const packOpts =
    opts.theme_packs && opts.theme_packs.length
      ? opts.theme_packs
      : [
          { value: 'classic', label: 'Classic — current palettes' },
          {
            value: 'accessible',
            label: 'Accessible — Gemini contrast + clearer chrome',
          },
          {
            value: 'modern',
            label: 'Modern — ChatGPT deep surfaces & accents',
          },
        ]

  /** Same story as the bill logo: the engine cannot open a picker, so the
   *  browser opens it and sends the bytes. The old call reached a tkinter
   *  import that is not in the shipped engine, and the shop got the raw
   *  "No module named 'tkinter'" in place of a banner. */
  const uploadBanner = async (file: File) => {
    setBannerBusy(true)
    setBannerNote('')
    try {
      const data = await imageFileToBase64(file)
      const res = await uploadHomeBanner(file.name, data)
      if (!res.ok) {
        setBannerNote(res.error || 'Could not use that picture.')
        return
      }
      const path = String(res.home_banner_path || res.path || '')
      setAppearance((a) => ({
        ...a,
        home_banner_path: path,
        home_banner_use_default: false,
      }))
      setBannerNote(res.message || 'Banner selected. Save Appearance to keep other settings.')
      window.dispatchEvent(new Event('satpuda:home-banner-changed'))
    } catch (e) {
      setBannerNote(e instanceof Error ? e.message : String(e))
    } finally {
      setBannerBusy(false)
    }
  }

  // The panel's Save in sight at the bottom (same markup as <SaveBar>), with
  // Restart App beside it as an outline button.
  const saveBtn = (
    <>
      <Help title="When changes apply">
        Theme and pack preview update instantly when you change the lists — no
        restart. Click Save Appearance to keep them after you close the app.
        Font size and the banner width also apply live. Quick Access and the
        Dashboard Sections apply as soon as you press Save Appearance.
      </Help>
      <div className="settings-savebar">
        <SaveBtn
          label={saving ? 'Saving…' : 'Save Appearance'}
          saving={saving}
          onClick={onSaveAppearance}
        />
        {onRequestRestart ? (
          <button
            type="button"
            className="settings-action-btn prefs-btn-secondary"
            onClick={() =>
              onRequestRestart(
                'Restart Satpuda to apply everything.',
              )
            }
          >
            Restart App…
          </button>
        ) : null}
      </div>
    </>
  )

  if (sectionId === 'theme') {
    return (
      <>
        <PanelTitle>Theme</PanelTitle>
        <Frame title="Theme">
          <Field label="Theme pack">
            <select
              className="settings-input"
              value={String(
                appearance.theme_pack ||
                  currentThemePack ||
                  prefs.theme_pack ||
                  'classic',
              )}
              onChange={(e) => {
                const theme_pack = e.target.value
                setAppearance((a) => ({ ...a, theme_pack }))
                onPrefsChange({ ...prefs, theme_pack })
              }}
            >
              {packOpts.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Theme">
            <select
              className="settings-input"
              value={String(
                appearance.theme || currentTheme || 'navy-light',
              )}
              onChange={(e) => {
                const theme = e.target.value
                setAppearance((a) => ({ ...a, theme }))
              }}
            >
              <optgroup label="Dark">
                {opts.themes
                  .filter((o) => String(o.value).endsWith('-dark'))
                  .map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
              </optgroup>
              <optgroup label="Light">
                {opts.themes
                  .filter((o) => String(o.value).endsWith('-light'))
                  .map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
              </optgroup>
            </select>
          </Field>
          <Check
            label="Show shortcut numbers on top navigation buttons"
            checked={Boolean(
              appearance.show_nav_shortcut_keys ?? prefs.show_nav_shortcut_keys,
            )}
            onChange={(v) => {
              setAppearance((a) => ({ ...a, show_nav_shortcut_keys: v }))
              onPrefsChange({ ...prefs, show_nav_shortcut_keys: v })
            }}
          />
          <div className="prefs-check-item">
            <Check
              label="Scroll long text in tables (marquee)"
              checked={Boolean(
                appearance.table_text_marquee ?? prefs.table_text_marquee,
              )}
              onChange={(v) => {
                setAppearance((a) => ({ ...a, table_text_marquee: v }))
                onPrefsChange({ ...prefs, table_text_marquee: v })
              }}
            />
            <p className="prefs-check-hint">
              When off (default), long medicine or customer names show ellipsis
              only. Turn on to animate scrolling in inventory and history lists.
            </p>
          </div>
          <Help title="About theme packs">
            Classic, Accessible (higher contrast) and Modern give the same
            colours a different look.
          </Help>
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'font') {
    return (
      <>
        <PanelTitle>Font Size</PanelTitle>
        <Frame title="Font Size">
          <Field label="Font size (7–20)">
            <input
              className="settings-input prefs-num"
              type="number"
              min={7}
              max={20}
              value={Number(appearance.font_size ?? 10)}
              onChange={(e) => {
                const font_size = Number(e.target.value)
                setAppearance((a) => ({
                  ...a,
                  font_size,
                }))
                applyFontSize(font_size)
              }}
            />
          </Field>
          <Note>
            Size {Number(appearance.font_size ?? 10)} — UI scales as you change
            the value; Save Appearance writes it permanently.
          </Note>
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'banner') {
    const useDefault = Boolean(appearance.home_banner_use_default)
    return (
      <>
        <PanelTitle>Home Banner</PanelTitle>
        <Frame title="Home Banner">
          <BannerWidthField
            appearance={appearance}
            setAppearance={setAppearance}
          />
          <Check
            label="Use the Satpuda banner"
            checked={useDefault}
            onChange={(v) =>
              setAppearance((a) => ({
                ...a,
                home_banner_use_default: v,
                ...(v ? { home_banner_path: '' } : {}),
              }))
            }
          />
          <div className="prefs-wide">
            <Field label="Custom banner path">
              <div className="settings-inline-row">
                <input
                  className="settings-input"
                  value={String(appearance.home_banner_path ?? '')}
                  readOnly
                  disabled={useDefault}
                  placeholder="Choose an image with Browse…"
                />
                <button
                  type="button"
                  className="settings-action-btn"
                  disabled={useDefault || bannerBusy}
                  // Straight from the click: an await first would spend the
                  // browser's user activation and the picker would not open.
                  onClick={() => bannerInputRef.current?.click()}
                >
                  Browse…
                </button>
                <input
                  ref={bannerInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/gif,image/webp,image/bmp"
                  style={{ display: 'none' }}
                  onChange={(e) => {
                    const f = e.target.files?.[0]
                    e.target.value = ''
                    if (f) void uploadBanner(f)
                  }}
                />
                <button
                  type="button"
                  className="settings-action-btn prefs-btn-secondary"
                  disabled={useDefault || bannerBusy}
                  onClick={() => {
                    void (async () => {
                      setBannerBusy(true)
                      setBannerNote('')
                      try {
                        const next = {
                          ...appearance,
                          home_banner_path: '',
                          home_banner_use_default: true,
                        }
                        setAppearance(next)
                        await saveSettingsSection('appearance', {
                          home_banner_use_default: true,
                          home_banner_path: '',
                          home_banner_size: Number(
                            appearance.home_banner_size ?? 1500,
                          ),
                        })
                        setBannerNote('Using the Satpuda banner.')
                        window.dispatchEvent(
                          new Event('satpuda:home-banner-changed'),
                        )
                      } catch (e) {
                        setBannerNote(
                          e instanceof Error ? e.message : String(e),
                        )
                      } finally {
                        setBannerBusy(false)
                      }
                    })()
                  }}
                >
                  Clear
                </button>
              </div>
            </Field>
          </div>
          {bannerNote ? <Note>{bannerNote}</Note> : null}
          <Help>
            Browse keeps a copy of the picture. After Browse or Clear, open Home to see the banner (or click
            Retry if it was blank).
          </Help>
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'quick_access') {
    return (
      <>
        <PanelTitle>Quick Access</PanelTitle>
        <Frame title="Quick Access buttons">
          <Note>Tick the Quick Access buttons that Home shows.</Note>
          <div className="settings-check-grid-3">
            {opts.quick_access.map((q) => (
              <Check
                key={q.key}
                label={q.label}
                checked={qa[q.key] !== false}
                onChange={(v) =>
                  setAppearance((a) => ({
                    ...a,
                    quick_access: { ...qa, [q.key]: v },
                  }))
                }
              />
            ))}
          </div>
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'dashboard') {
    return (
      <>
        <PanelTitle>Dashboard Sections</PanelTitle>
        <Note>
          These are for this computer only. To choose which figures each page's summary shows for the
          whole shop, use Settings → Layout &amp; Lists → Page Summaries.
        </Note>
        <Frame title="Home dashboard sections">
          <div className="settings-check-grid-3">
            {opts.dashboard_sections.map((d) => (
              <Check
                key={d.key}
                label={d.label}
                checked={dash[d.key] !== false}
                onChange={(v) =>
                  setAppearance((a) => ({
                    ...a,
                    dashboard_sections: { ...dash, [d.key]: v },
                  }))
                }
              />
            ))}
          </div>
        </Frame>
        {saveBtn}
      </>
    )
  }

  return <p className="muted">Unknown appearance section.</p>
}

export function LayoutListsPanel({
  sectionId,
  layoutLists,
  setLayoutLists,
  opts,
  bundle,
  saving,
  onSaveLayout,
  onThresholdsChange,
}: {
  sectionId: string
  layoutLists: Record<string, unknown>
  setLayoutLists: React.Dispatch<React.SetStateAction<Record<string, unknown>>>
  opts: Opts
  bundle: SettingsBundle
  saving: boolean
  onSaveLayout: () => void
  onThresholdsChange: (
    t: NonNullable<SettingsBundle['thresholds']>,
  ) => void
}) {
  const pages = opts.column_pages || []
  const [exportPage, setExportPage] = useState(pages[0]?.key || '')
  const [screenPage, setScreenPage] = useState(pages[0]?.key || '')
  const screenPageKey = screenPage || pages[0]?.key || ''

  const exportPageKey = exportPage || pages[0]?.key || ''
  // The export report's OWN columns. Using the screen list here meant an
  // export-only column such as "Returns" or "Month" never had a tick at all.
  const exportCols =
    opts.export_columns?.[exportPageKey] || opts.table_columns?.[exportPageKey] || []
  const exportVisRoot = (layoutLists.export_column_visibility || {}) as Record<
    string,
    Record<string, unknown>
  >
  // The store keeps export ticks per REPORT ({report: {col: bool}}); this panel
  // offers one set per page. It used to read and write the flat shape, so as
  // soon as any nested value existed -- the defaults, or the old Tk screen --
  // the engine kept only the nested entries and threw every tick made here
  // away. Read through the nested shape, and write into every report below.
  const exportPageVis: Record<string, boolean> = {}
  for (const [k, v] of Object.entries(exportVisRoot[exportPageKey] || {})) {
    if (typeof v === 'boolean') exportPageVis[k] = v
    else if (v && typeof v === 'object') {
      for (const [ck, cv] of Object.entries(v as Record<string, unknown>)) {
        if (typeof cv === 'boolean' && !(ck in exportPageVis)) exportPageVis[ck] = cv
      }
    }
  }

  if (sectionId === 'page_summaries') {
    return <PageSummariesPanel />
  }

  if (sectionId === 'purchase_fields') {
    return <PurchaseFieldsPanel />
  }

  if (sectionId === 'thresholds') {
    if (!bundle.thresholds) {
      return <p className="muted">Alert limits could not be loaded.</p>
    }
    return (
      <ThresholdsPanel
        thresholds={bundle.thresholds}
        onChange={onThresholdsChange}
      />
    )
  }

  const saveBtn = (
    <SaveBar label="Save Layout & Lists" saving={saving} onClick={onSaveLayout} />
  )

  if (sectionId === 'columns') {
    // One page at a time, picked from a dropdown, the way the Export dialog
    // lays out its choices (owner, 19 Oct 2026: every page's ticks at once
    // took the whole screen). Same column_visibility keys as before.
    const vis = (layoutLists.column_visibility || {}) as Record<
      string,
      Record<string, boolean>
    >
    const pageVis = vis[screenPageKey] || {}
    const cols = opts.table_columns?.[screenPageKey] || []
    // An unsaved key is not automatically "shown": a few columns ship
    // hidden, and rendering those ticked told the shop the opposite
    // of what the screen was doing.
    const shown = (key: string) =>
      pageVis[key] ?? opts.column_defaults?.[screenPageKey]?.[key] ?? true
    const shownCount = cols.filter((c) => shown(c.key)).length
    const exportShown = exportCols.filter((c) => exportPageVis[c.key] !== false).length
    const pageSelect = (value: string, onPick: (k: string) => void, label: string) => (
      <label className="prefs-colvis-page">
        <span>Page</span>
        <select
          className="settings-input"
          aria-label={label}
          value={value}
          onChange={(e) => onPick(e.target.value)}
        >
          {pages.map((p) => (
            <option key={p.key} value={p.key}>
              {p.label}
            </option>
          ))}
        </select>
      </label>
    )
    const onScreenTick = (colKey: string, v: boolean) =>
      setLayoutLists((l) => ({
        ...l,
        column_visibility: {
          ...((l.column_visibility as object) || {}),
          [screenPageKey]: {
            ...(((l.column_visibility as Record<string, Record<string, boolean>>) || {})[
              screenPageKey
            ] || {}),
            [colKey]: v,
          },
        },
      }))
    const onExportTick = (colKey: string, v: boolean) =>
      setLayoutLists((l) => {
        const root = {
          ...((l.export_column_visibility as Record<string, Record<string, unknown>>) || {}),
        }
        const reports = opts.export_reports?.[exportPageKey] || []
        const cur: Record<string, unknown> = {
          ...(root[exportPageKey] || {}),
        }
        // Same tick into every report for this page, because that
        // is the shape the engine reads and this panel has no
        // per-report control.
        for (const rk of reports) {
          const existing = cur[rk]
          cur[rk] = {
            ...(existing && typeof existing === 'object'
              ? (existing as Record<string, boolean>)
              : exportPageVis),
            [colKey]: v,
          }
        }
        // Drop any stray flat booleans left by the old shape.
        for (const k of Object.keys(cur)) {
          if (typeof cur[k] === 'boolean') delete cur[k]
        }
        root[exportPageKey] = cur
        return { ...l, export_column_visibility: root }
      })
    return (
      <>
        <PanelTitle>Column Visibility</PanelTitle>
        <div className="prefs-colvis">
          <fieldset className="export-fieldset prefs-colvis-box">
            <legend>On-screen table columns</legend>
            <div className="prefs-colvis-head">
              {pageSelect(screenPageKey, setScreenPage, 'On-screen columns page')}
              <span className="prefs-count">
                {shownCount} of {cols.length} shown
              </span>
            </div>
            <div className="prefs-colvis-grid">
              {cols.map((col) => (
                <label key={col.key} className="export-option prefs-colvis-opt">
                  <input
                    type="checkbox"
                    checked={shown(col.key)}
                    onChange={(e) => onScreenTick(col.key, e.target.checked)}
                  />
                  <span>{col.label}</span>
                </label>
              ))}
            </div>
            {!cols.length ? <Note>No on-screen columns for this page.</Note> : null}
          </fieldset>
          <fieldset className="export-fieldset prefs-colvis-box">
            <legend>Export report columns</legend>
            <div className="prefs-colvis-head">
              {pageSelect(exportPageKey, setExportPage, 'Export columns page')}
              <span className="prefs-count">
                {exportShown} of {exportCols.length} in the export
              </span>
            </div>
            <div className="prefs-colvis-grid">
              {exportCols.map((col) => (
                <label key={col.key} className="export-option prefs-colvis-opt">
                  <input
                    type="checkbox"
                    checked={exportPageVis[col.key] !== false}
                    onChange={(e) => onExportTick(col.key, e.target.checked)}
                  />
                  <span>{col.label}</span>
                </label>
              ))}
            </div>
            {!exportCols.length ? <Note>No columns for this page.</Note> : null}
          </fieldset>
        </div>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'rows') {
    return (
      <>
        <PanelTitle>Table Row Counts</PanelTitle>
        <Frame title="Visible rows">
          <Note>
            How many rows are visible in each page list (table height). Extra
            rows stay in the list — scroll inside the table. Save, then open
            the page to see the new height.
          </Note>
          <table className="settings-type-table">
            <thead>
              <tr>
                <th>List</th>
                <th>Rows visible</th>
                <th>Allowed</th>
              </tr>
            </thead>
            <tbody>
              {ROW_FIELDS.map(([k, lab, mn, mx]) => (
                <tr key={k}>
                  <td>{lab.replace(/ rows$/, '')}</td>
                  <td>
                    <input
                      className="settings-input"
                      type="number"
                      aria-label={lab}
                      min={mn}
                      max={mx}
                      value={Number(layoutLists[k] ?? 0)}
                      onChange={(e) =>
                        setLayoutLists((l) => ({
                          ...l,
                          [k]: Number(e.target.value),
                        }))
                      }
                    />
                  </td>
                  <td className="prefs-range">
                    {mn}–{mx}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'med_types') {
    const types = ((layoutLists.med_types as string[] | undefined) || [])
    return (
      <>
        <PanelTitle>Medicine Types</PanelTitle>
        <Frame title="Medicine types">
          <Note>
            The types a medicine can have, in the order the lists show them. Medicine
            Units and the alert thresholds have one row for each type here.
          </Note>
          <ListEditor
            items={types}
            noun="type"
            onChange={(next) => setLayoutLists((l) => ({ ...l, med_types: next }))}
          />
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'units') {
    const units = (layoutLists.units || {}) as Record<
      string,
      { unit?: string; default_qty?: number }
    >
    const setUnit = (mt: string, patch: { unit?: string; default_qty?: number }) =>
      setLayoutLists((l) => ({
        ...l,
        units: {
          ...((l.units as object) || {}),
          [mt]: { ...(units[mt] || { unit: '', default_qty: 0 }), ...patch },
        },
      }))
    return (
      <>
        <PanelTitle>Medicine Units</PanelTitle>
        <Frame title="Unit and default quantity, per medicine type">
          <Note>
            The unit shown beside the quantity on bills and lists, and the quantity a
            new line starts with (0 = empty).
          </Note>
          <table className="settings-type-table">
            <thead>
              <tr>
                <th>Medicine type</th>
                <th>Unit</th>
                <th>Default qty</th>
              </tr>
            </thead>
            <tbody>
              {((layoutLists.med_types as string[]) || []).map((mt) => {
                const cfg = units[mt] || { unit: '', default_qty: 0 }
                return (
                  <tr key={mt}>
                    <td>{mt}</td>
                    <td>
                      <input
                        className="settings-input wide"
                        aria-label={`${mt} unit`}
                        value={cfg.unit || ''}
                        onChange={(e) => setUnit(mt, { unit: e.target.value })}
                      />
                    </td>
                    <td>
                      <input
                        className="settings-input"
                        type="number"
                        aria-label={`${mt} default qty`}
                        value={cfg.default_qty ?? 0}
                        onChange={(e) =>
                          setUnit(mt, { default_qty: Number(e.target.value) })
                        }
                      />
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'schedules') {
    const all = ((layoutLists.schedules as string[] | undefined) || [])
    // A blank entry stands for "no schedule"; it is a tick box here, not an empty line.
    const blank = all.some((x) => !String(x).trim())
    const named = all.filter((x) => String(x).trim())
    const save = (next: string[], withBlank: boolean) =>
      setLayoutLists((l) => ({ ...l, schedules: withBlank ? ['', ...next] : next }))
    return (
      <>
        <PanelTitle>Schedules</PanelTitle>
        <Frame title="Schedules">
          <Note>The schedules a medicine can have (H, H1, X, …), in the order the lists show them.</Note>
          <ListEditor items={named} noun="schedule" upper onChange={(next) => save(next, blank)} />
          <Check
            label='Offer "no schedule" (blank) first in the list'
            checked={blank}
            onChange={(v) => save(named, v)}
          />
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'sales_margin') {
    return (
      <>
        <PanelTitle>Sales Margin Display</PanelTitle>
        <Frame title="Margin on sales">
          <Check
            label="Show margin column"
            checked={Boolean(layoutLists.billing_show_margin_column)}
            onChange={(v) =>
              setLayoutLists((l) => ({
                ...l,
                billing_show_margin_column: v,
              }))
            }
          />
          <Field label="Margin display">
            <select
              className="settings-input"
              value={String(layoutLists.billing_margin_display_mode || 'rupees')}
              onChange={(e) =>
                setLayoutLists((l) => ({
                  ...l,
                  billing_margin_display_mode: e.target.value,
                }))
              }
            >
              {(opts.margin_display_modes || opts.item_discount_modes || []).map(
                (o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ),
              )}
            </select>
          </Field>
          <Check
            label="Show total margin"
            checked={Boolean(layoutLists.billing_show_total_margin)}
            onChange={(v) =>
              setLayoutLists((l) => ({
                ...l,
                billing_show_total_margin: v,
              }))
            }
          />
          <Check
            label="Warn on loss"
            checked={Boolean(layoutLists.billing_margin_loss_warning)}
            onChange={(v) =>
              setLayoutLists((l) => ({
                ...l,
                billing_margin_loss_warning: v,
              }))
            }
          />
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'record_indicators') {
    return (
      <>
        <PanelTitle>Record Indicators</PanelTitle>
        <Frame title="Record indicators">
          <Field label="Display style">
            <select
              className="settings-input"
              value={String(
                (
                  (layoutLists.record_indicators || {}) as Record<
                    string,
                    unknown
                  >
                ).display_style || 'auto',
              )}
              onChange={(e) =>
                setLayoutLists((l) => ({
                  ...l,
                  record_indicators: {
                    ...((l.record_indicators as object) || {}),
                    display_style: e.target.value,
                  },
                }))
              }
            >
              {(opts.display_styles || []).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
        </Frame>
        {saveBtn}
      </>
    )
  }

  if (sectionId === 'app_mode') {
    return (
      <>
        <PanelTitle>App Mode</PanelTitle>
        <Frame title="App mode">
          <Field label="App mode">
            <select
              className="settings-input"
              value={String(layoutLists.app_mode || 'medical')}
              onChange={(e) =>
                setLayoutLists((l) => ({ ...l, app_mode: e.target.value }))
              }
            >
              {opts.app_modes.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
        </Frame>
        {saveBtn}
      </>
    )
  }

  return <p className="muted">Unknown layout section.</p>
}

export function SalesBillingPanel({
  sectionId,
  salesBilling,
  setSalesBilling,
  opts,
  saving,
  onSavePartial,
  doctors,
}: {
  sectionId: string
  salesBilling: Record<string, unknown>
  setSalesBilling: React.Dispatch<React.SetStateAction<Record<string, unknown>>>
  opts: Opts
  saving: boolean
  onSavePartial: (partialBody: Record<string, unknown>) => void
  /** Settings > Contacts > Doctors; undefined while it loads. */
  doctors?: { name: string; phone?: string; reg_no?: string }[]
}) {
  const keys = SALES_PARTIAL_KEYS[sectionId]
  const saveLabel = SALES_SAVE_LABELS[sectionId]
  if (!keys || !saveLabel) {
    return <p className="muted">Unknown sales &amp; billing section.</p>
  }

  const save = () => onSavePartial(pickKeys(salesBilling, keys))

  if (sectionId === 'billing_layout' || sectionId === 'sales_screen') {
    return (
      <>
        <PanelTitle>Billing Layout &amp; FY</PanelTitle>
        <Frame title="Financial Year (Sales / Purchase History)">
          <Note>
            Ongoing financial year: {String(salesBilling.current_fy_label || '—')}.
            History filters reset to this when you return to history screens.
          </Note>
          <Field label="Default history scope">
            <select
              className="settings-input"
              value={String(salesBilling.history_scope || 'current_fy')}
              onChange={(e) =>
                setSalesBilling((s) => ({ ...s, history_scope: e.target.value }))
              }
            >
              {(opts.history_scopes || []).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
        </Frame>
        <Frame title="Cash / Due (Payment Mode)">
          <Check
            label="Show Payment Mode field (Cash / Due)"
            checked={Boolean(salesBilling.payment_mode_enabled)}
            onChange={(v) =>
              setSalesBilling((s) => ({ ...s, payment_mode_enabled: v }))
            }
          />
          <Field label="Payment Mode position">
            <select
              className="settings-input"
              value={String(salesBilling.payment_mode_position || 'first')}
              onChange={(e) =>
                setSalesBilling((s) => ({
                  ...s,
                  payment_mode_position: e.target.value,
                }))
              }
            >
              {opts.payment_mode_positions.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
        </Frame>
        <Frame title="Discount per medicine">
          <Note>
            Stored bills always keep the discount in ₹. Percentage is converted
            when you add the line.
          </Note>
          <Check
            label="Show item discount column on Sales"
            checked={Boolean(
              salesBilling.billing_show_item_discount !== false,
            )}
            onChange={(v) =>
              setSalesBilling((s) => ({
                ...s,
                billing_show_item_discount: v,
              }))
            }
          />
          <Field label="Line discount input">
            <select
              className="settings-input"
              value={String(salesBilling.item_discount_mode || 'rupees')}
              disabled={salesBilling.billing_show_item_discount === false}
              onChange={(e) =>
                setSalesBilling((s) => ({
                  ...s,
                  item_discount_mode: e.target.value,
                }))
              }
            >
              {(opts.item_discount_modes || []).map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
        </Frame>
        <Frame title="Margin column (Sales screen only)">
          <Note>
            Percentage shows margin as % of MRP line value (same idea as Disc %).
            Rupees shows the absolute margin amount.
          </Note>
          <Check
            label="Show margin column per medicine"
            checked={Boolean(salesBilling.billing_show_margin_column)}
            onChange={(v) =>
              setSalesBilling((s) => ({
                ...s,
                billing_show_margin_column: v,
              }))
            }
          />
          <Field label="Margin cost (profit)">
            <select
              className="settings-input"
              value={salesBilling.billing_margin_cost_with_gst === true ? 'with_gst' : 'without_gst'}
              onChange={(e) =>
                setSalesBilling((s) => ({
                  ...s,
                  billing_margin_cost_with_gst: e.target.value === 'with_gst',
                }))
              }
            >
              <option value="without_gst">Purchase rate excluding GST</option>
              <option value="with_gst">Purchase rate including GST (landing cost)</option>
            </select>
          </Field>
          <Note>
            MRP already includes GST. "Including GST" adds each medicine's GST to its
            purchase rate before taking the margin, so the margin is lower and matches
            Medivision-style software.
          </Note>
          <Field label="Margin display">
            <select
              className="settings-input"
              value={String(salesBilling.billing_margin_display_mode || 'rupees')}
              onChange={(e) =>
                setSalesBilling((s) => ({
                  ...s,
                  billing_margin_display_mode: e.target.value,
                }))
              }
            >
              {(opts.margin_display_modes || opts.item_discount_modes || []).map(
                (o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ),
              )}
            </select>
          </Field>
          <Check
            label="Show total margin in billing summary"
            checked={Boolean(salesBilling.billing_show_total_margin)}
            onChange={(v) =>
              setSalesBilling((s) => ({
                ...s,
                billing_show_total_margin: v,
              }))
            }
          />
          <Check
            label="Warn when discount is larger than margin"
            checked={Boolean(salesBilling.billing_margin_loss_warning)}
            onChange={(v) =>
              setSalesBilling((s) => ({
                ...s,
                billing_margin_loss_warning: v,
              }))
            }
          />
        </Frame>
        <Frame title="Doctor name on Sales">
          {/* The note sits above the box, as it does in the old screen this
              shop learned the setting on. */}
          <Note>
            H1 and X always require a doctor name. Uncheck to allow saving other
            schedules (H, G, C, …) without a doctor.
          </Note>
          <Check
            label="Require doctor name for schedules other than H1 and X"
            /* Stored default is ON, so an absent value must read as ticked --
               Boolean(undefined) would show "off" while the sale still refused
               to save. */
            checked={salesBilling.require_doctor_for_other_schedules !== false}
            onChange={(v) =>
              setSalesBilling((s) => ({
                ...s,
                require_doctor_for_other_schedules: v,
              }))
            }
          />
          <DefaultDoctorField
            value={String(salesBilling.default_doctor ?? '')}
            doctors={doctors}
            onChange={(v) => setSalesBilling((s) => ({ ...s, default_doctor: v }))}
          />
        </Frame>
        <SaveBar label={saveLabel} saving={saving} onClick={save} />
      </>
    )
  }

  if (sectionId === 'batch_picker') {
    return (
      <>
        <PanelTitle>Batch Picker</PanelTitle>
        <Frame title="Batch Picker">
          <Field label="Batch sort order">
            <select
              className="settings-input"
              value={String(salesBilling.batch_sort_order || 'oldest_first')}
              onChange={(e) =>
                setSalesBilling((s) => ({
                  ...s,
                  batch_sort_order: e.target.value,
                }))
              }
            >
              {opts.batch_sort_orders.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
          <Check
            label="Show zero-stock batches in dropdown"
            checked={Boolean(salesBilling.show_zero_stock)}
            onChange={(v) =>
              setSalesBilling((s) => ({ ...s, show_zero_stock: v }))
            }
          />
          <Check
            label="Hide medicines in their expiry month (12/2026 is not sold from 1 December; off = sold until 31 December)"
            checked={Boolean(salesBilling.hide_expiry_month)}
            onChange={(v) =>
              setSalesBilling((s) => ({ ...s, hide_expiry_month: v }))
            }
          />
        </Frame>
        <SaveBar label={saveLabel} saving={saving} onClick={save} />
      </>
    )
  }

  if (sectionId === 'sales_return') {
    return (
      <>
        <PanelTitle>Sales Return</PanelTitle>
        <Frame title="Sales Return">
          <Field label="Lookup window (days)">
            <input
              className="settings-input prefs-num"
              type="number"
              min={1}
              max={365}
              value={Number(salesBilling.sales_return_lookup_days ?? 90)}
              onChange={(e) =>
                setSalesBilling((s) => ({
                  ...s,
                  sales_return_lookup_days: Number(e.target.value),
                }))
              }
            />
          </Field>
        </Frame>
        <SaveBar label={saveLabel} saving={saving} onClick={save} />
      </>
    )
  }

  if (sectionId === 'sales_bills') {
    return (
      <>
        <PanelTitle>Sales Bill Save</PanelTitle>
        <Frame title="Sales Bill Save">
          {/* Honest label. The file written beside each sale is laid out by the
              Print Sales 1 slot's copies, not by this control -- that is what
              apply_print_bill_layout does with print_slot_copies. Renaming it
              is better than a dropdown that changes nothing on the saved PDF. */}
          <Field label="PDF save layout (preview window)">
            <select
              className="settings-input"
              value={String(salesBilling.pdf_save_layout || 'two_copies')}
              onChange={(e) =>
                setSalesBilling((s) => ({
                  ...s,
                  pdf_save_layout: e.target.value,
                }))
              }
            >
              {opts.pdf_save_layouts.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
            </select>
          </Field>
          <div className="prefs-wide">
            <Field label="Save folder">
              <FolderInput
                value={String(salesBilling.sales_bill_save_dir ?? '')}
                title="Choose the folder sales bill PDFs are saved in"
                onChange={(v) =>
                  setSalesBilling((s) => ({
                    ...s,
                    sales_bill_save_dir: v,
                  }))
                }
              />
            </Field>
            <p className="prefs-check-hint">
              Inside this folder: Bills\YYYY-MM-DD (each bill in its bill date&apos;s folder),
              Purchase Bills, Returns and Exports (reports and exports, with the date and time in
              the file name).
            </p>
          </div>
        </Frame>
        <SaveBar label={saveLabel} saving={saving} onClick={save} />
      </>
    )
  }

  if (sectionId === 'upi_payment') {
    return (
      <>
        <PanelTitle>UPI Payment QR</PanelTitle>
        <Frame title="UPI Payment QR">
          <Check
            label="Enable UPI QR on sales"
            checked={Boolean(salesBilling.upi_qr_enabled)}
            onChange={(v) =>
              setSalesBilling((s) => ({ ...s, upi_qr_enabled: v }))
            }
          />
          <Field label="UPI ID">
            <input
              className="settings-input"
              value={String(salesBilling.upi_id ?? '')}
              onChange={(e) =>
                setSalesBilling((s) => ({ ...s, upi_id: e.target.value }))
              }
            />
          </Field>
          <Field label="Amount mode">
            <select
              className="settings-input"
              value={String(salesBilling.upi_qr_amount_mode || 'total')}
              onChange={(e) =>
                setSalesBilling((s) => ({
                  ...s,
                  upi_qr_amount_mode: e.target.value,
                }))
              }
            >
              {opts.upi_amount_modes.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </Field>
        </Frame>
        <SaveBar label={saveLabel} saving={saving} onClick={save} />
      </>
    )
  }

  // autosave
  return (
    <>
      <PanelTitle>Autosave</PanelTitle>
      <Frame title="Autosave">
        <Check
          label="Enable autosave"
          checked={Boolean(salesBilling.autosave_enabled)}
          onChange={(v) =>
            setSalesBilling((s) => ({ ...s, autosave_enabled: v }))
          }
        />
        <Field label="Interval (seconds)">
          <input
            className="settings-input prefs-num"
            type="number"
            min={30}
            max={3600}
            value={Number(salesBilling.autosave_interval_seconds ?? 120)}
            onChange={(e) =>
              setSalesBilling((s) => ({
                ...s,
                autosave_interval_seconds: Number(e.target.value),
              }))
            }
          />
        </Field>
      </Frame>
      <SaveBar label={saveLabel} saving={saving} onClick={save} />
    </>
  )
}
