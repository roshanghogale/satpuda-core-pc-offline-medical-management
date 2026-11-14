/**
 * The Doctor Margin Report as a screen, not a popup (owner, 3 Nov 2026: "popup chya jagi ankhi
 * jaga milel"). It covers Sales History below the main menu, so a report gets the whole window:
 * a header (Back, the title, the report modes as tabs), the body that scrolls, and an optional
 * bar of buttons at the bottom. Every mode (Doctor reports, Bill-wise profit, the older ones)
 * draws itself inside it. A main menu click hides it with the page; Back returns to the bills.
 */

import type { ReactNode } from 'react'
import '../styles/doctor-margin.css'

export function DmScreen({
  tabs,
  onClose,
  foot,
  bodyClass = '',
  children,
}: {
  /** The report modes (DoctorMarginDialog's mode tabs). */
  tabs: ReactNode
  /** Back to Sales History. */
  onClose: () => void
  /** The buttons along the bottom (export, print), when the mode has them. */
  foot?: ReactNode
  bodyClass?: string
  children: ReactNode
}) {
  return (
    <div className="dm-screen" role="region" aria-label="Doctor Margin Report">
      <header className="dm-screen-head">
        <button type="button" className="btn btn-neutral btn-sm dm-screen-back" onClick={onClose} title="Back to Sales History">
          ← Sales History
        </button>
        <h2>Doctor Margin</h2>
        <div className="dm-screen-tabs">{tabs}</div>
      </header>
      <div className={`dm-screen-body dm-body${bodyClass ? ` ${bodyClass}` : ''}`}>{children}</div>
      {foot ? <footer className="dm-screen-foot">{foot}</footer> : null}
    </div>
  )
}
