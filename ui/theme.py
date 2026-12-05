"""Notion-inspired design tokens, semantic helpers, and Qt stylesheets for NovaIDM.

Follows DESIGN.md (Notion Analysis):
- Warm paper canvas (#f6f5f4) paired with pure white (#ffffff) surfaces
- Near-black ink hierarchy (#111110 / #31302e / #615d59 / #a39e98)
- Single structural accent: Notion Blue (#0075de, pressed #005bab)
- Decorative-only sticker palette for category dots, status pills, and segment accents
- Crisp shape contrast: 4px inputs, 5px nav rows, 8px utility buttons, pill CTAs, 12px cards
"""

from __future__ import annotations

from pathlib import Path

LIGHT_PALETTE = dict(
    is_dark=False,
    # Core surfaces
    canvas="#ffffff",
    canvas_soft="#f6f5f4",
    surface="#ffffff",
    surface_hover="#efeeec",
    surface_active="#e6e5e2",
    sidebar_bg="#f6f5f4",
    sidebar_hover="#ecebe8",
    sidebar_active="#e4e3df",
    # Ink hierarchy
    ink="#111110",
    ink_secondary="#31302e",
    ink_muted="#615d59",
    ink_faint="#a39e98",
    # Borders
    hairline="#e6e6e6",
    input_border="#dddddd",
    # Single structural accent (Notion Blue)
    primary="#0075de",
    primary_hover="#0067c4",
    primary_active="#005bab",
    primary_text="#005bab",
    primary_tint="#edf5fd",
    primary_border="#c2dff9",
    # Selection & scrollbar
    selection="#edf5fd",
    row_hover="#f9f8f7",
    handle="#cfcdc9",
    handle_hover="#b5b2ac",
    # Semantic / sticker tones
    danger="#d44c47",
    risk_bg="#fdecec",
    risk_text="#9e2a25",
    risk_border="#f4c7c5",
    caution_bg="#fdf1e8",
    caution_text="#793400",
    caution_border="#f4d4bc",
    success="#1aae39",
    success_bg="#eaf7ec",
    success_text="#136c25",
    # Progress & chart
    track="#ecebe8",
    chart_grid="#e6e6e6",
    chart_line="#0075de",
    chart_fill_top=(0, 117, 222, 46),
    chart_fill_bottom=(0, 117, 222, 4),
    # AI accent (decorative purple sticker)
    ai_bg="#f6f1fe",
    ai_border="#e5d5fb",
    ai_text="#391c57",
)

DARK_PALETTE = dict(
    is_dark=True,
    # Core surfaces (Notion warm charcoal dark)
    canvas="#191919",
    canvas_soft="#202020",
    surface="#252525",
    surface_hover="#2d2d2d",
    surface_active="#353535",
    sidebar_bg="#202020",
    sidebar_hover="#2a2a2a",
    sidebar_active="#323232",
    # Ink hierarchy
    ink="#f1f0ee",
    ink_secondary="#d4d2ce",
    ink_muted="#9b9a97",
    ink_faint="#6f6d6a",
    # Borders
    hairline="#2f2f2f",
    input_border="#3c3c3c",
    # Single structural accent (Notion Blue dark-adapted)
    primary="#2383e2",
    primary_hover="#3390ec",
    primary_active="#1b6ec2",
    primary_text="#7cb8f7",
    primary_tint="#1b2b3d",
    primary_border="#284c73",
    # Selection & scrollbar
    selection="#1f3145",
    row_hover="#222222",
    handle="#474747",
    handle_hover="#5c5c5c",
    # Semantic / sticker tones
    danger="#e05d58",
    risk_bg="#3b2324",
    risk_text="#f7a8a4",
    risk_border="#5e3234",
    caution_bg="#3b2b1d",
    caution_text="#f5c694",
    caution_border="#5c422a",
    success="#29b84a",
    success_bg="#1c3424",
    success_text="#8ce09e",
    # Progress & chart
    track="#2f2f2f",
    chart_grid="#2f2f2f",
    chart_line="#2383e2",
    chart_fill_top=(35, 131, 226, 75),
    chart_fill_bottom=(35, 131, 226, 6),
    # AI accent
    ai_bg="#2a2236",
    ai_border="#45335e",
    ai_text="#d6b6f6",
)

# Decorative-only Notion sticker palette for category dots & pills
CATEGORY_STICKERS = {
    "all":        dict(dot="#0075de", light_bg="#edf5fd", light_fg="#005bab", dark_bg="#1b2b3d", dark_fg="#7cb8f7"),
    "unfinished": dict(dot="#dd5b00", light_bg="#fdf1e8", light_fg="#793400", dark_bg="#3b2b1d", dark_fg="#f5c694"),
    "completed":  dict(dot="#1aae39", light_bg="#eaf7ec", light_fg="#136c25", dark_bg="#1c3424", dark_fg="#8ce09e"),
    "queue":      dict(dot="#9a6dd7", light_bg="#f5effd", light_fg="#391c57", dark_bg="#2d233b", dark_fg="#d6b6f6"),
    "Video":      dict(dot="#9a6dd7", light_bg="#f5effd", light_fg="#391c57", dark_bg="#2d233b", dark_fg="#d6b6f6"),
    "Music":      dict(dot="#e255a1", light_bg="#fdf0f7", light_fg="#8c1d5a", dark_bg="#3a2030", dark_fg="#f7a8d4"),
    "Documents":  dict(dot="#62aef0", light_bg="#eaf4fd", light_fg="#0b5394", dark_bg="#1c2f42", dark_fg="#93c9f8"),
    "Compressed": dict(dot="#dd5b00", light_bg="#fdf1e8", light_fg="#793400", dark_bg="#3b2b1d", dark_fg="#f5c694"),
    "Programs":   dict(dot="#2a9d99", light_bg="#e9f6f5", light_fg="#175c59", dark_bg="#1b3332", dark_fg="#7fd6d2"),
    "Images":     dict(dot="#1aae39", light_bg="#eaf7ec", light_fg="#136c25", dark_bg="#1c3424", dark_fg="#8ce09e"),
    "General":    dict(dot="#8b6236", light_bg="#f4efe9", light_fg="#523410", dark_bg="#302820", dark_fg="#d6bfa6"),
}

_CUSTOM_STICKER_CYCLE = (
    dict(dot="#2a9d99", light_bg="#e9f6f5", light_fg="#175c59", dark_bg="#1b3332", dark_fg="#7fd6d2"),
    dict(dot="#e255a1", light_bg="#fdf0f7", light_fg="#8c1d5a", dark_bg="#3a2030", dark_fg="#f7a8d4"),
    dict(dot="#62aef0", light_bg="#eaf4fd", light_fg="#0b5394", dark_bg="#1c2f42", dark_fg="#93c9f8"),
    dict(dot="#dd5b00", light_bg="#fdf1e8", light_fg="#793400", dark_bg="#3b2b1d", dark_fg="#f5c694"),
    dict(dot="#9a6dd7", light_bg="#f5effd", light_fg="#391c57", dark_bg="#2d233b", dark_fg="#d6b6f6"),
)

STATUS_STICKERS = {
    "downloading": dict(dot="#0075de", light_bg="#edf5fd", light_fg="#005bab", dark_bg="#1b2b3d", dark_fg="#7cb8f7"),
    "probing":     dict(dot="#62aef0", light_bg="#eaf4fd", light_fg="#0b5394", dark_bg="#1c2f42", dark_fg="#93c9f8"),
    "merging":     dict(dot="#9a6dd7", light_bg="#f5effd", light_fg="#391c57", dark_bg="#2d233b", dark_fg="#d6b6f6"),
    "completed":   dict(dot="#1aae39", light_bg="#eaf7ec", light_fg="#136c25", dark_bg="#1c3424", dark_fg="#8ce09e"),
    "paused":      dict(dot="#a39e98", light_bg="#f2f1ef", light_fg="#615d59", dark_bg="#2c2c2c", dark_fg="#a39e98"),
    "queued":      dict(dot="#2a9d99", light_bg="#e9f6f5", light_fg="#175c59", dark_bg="#1b3332", dark_fg="#7fd6d2"),
    "scheduled":   dict(dot="#dd5b00", light_bg="#fdf1e8", light_fg="#793400", dark_bg="#3b2b1d", dark_fg="#f5c694"),
    "error":       dict(dot="#d44c47", light_bg="#fdecec", light_fg="#9e2a25", dark_bg="#3b2324", dark_fg="#f7a8a4"),
}


_ACTIVE_THEME = "light"


def set_active_theme(theme_name: str) -> None:
    global _ACTIVE_THEME
    _ACTIVE_THEME = "dark" if str(theme_name or "").strip().lower() == "dark" else "light"


def is_dark_theme() -> bool:
    return _ACTIVE_THEME == "dark"


def active_palette() -> dict:
    return DARK_PALETTE if _ACTIVE_THEME == "dark" else LIGHT_PALETTE


def get_palette(theme_name: str = "light") -> dict:
    return DARK_PALETTE if str(theme_name or "").strip().lower() == "dark" else LIGHT_PALETTE


def get_category_sticker(key: str, dark: bool = False) -> tuple[str, str, str]:
    """Return (dot_color, pill_bg, pill_fg) for a category key."""
    spec = CATEGORY_STICKERS.get(key)
    if spec is None:
        idx = sum(ord(ch) for ch in str(key)) % len(_CUSTOM_STICKER_CYCLE)
        spec = _CUSTOM_STICKER_CYCLE[idx]
    if dark:
        return spec["dot"], spec["dark_bg"], spec["dark_fg"]
    return spec["dot"], spec["light_bg"], spec["light_fg"]


def get_status_sticker(status: str, dark: bool = False) -> tuple[str, str, str]:
    """Return (dot_color, pill_bg, pill_fg) for a task status."""
    spec = STATUS_STICKERS.get(status, STATUS_STICKERS["paused"])
    if dark:
        return spec["dot"], spec["dark_bg"], spec["dark_fg"]
    return spec["dot"], spec["light_bg"], spec["light_fg"]


_STYLE = """
* {{
    font-family: "Microsoft YaHei UI", "Segoe UI", "Inter", sans-serif;
}}

QMainWindow, QDialog, QStackedWidget {{
    background: {canvas};
    color: {ink};
}}

QWidget {{
    background: {canvas};
    color: {ink};
}}

QLabel, QCheckBox, QToolButton, QWidget#formRow {{
    background: transparent;
}}

/* ── App Shell Regions ───────────────────────────────────────────────────── */
QFrame#sidebarPanel {{
    background: {sidebar_bg};
    border-right: 1px solid {hairline};
}}

QWidget#sidebarBrand {{
    background: {sidebar_bg};
}}

QFrame#canvasPanel {{
    background: {canvas};
}}

QFrame#topHeaderBar {{
    background: {canvas};
    border-bottom: 1px solid {hairline};
}}

QFrame#aiPanel {{
    background: {canvas};
    border-left: 1px solid {hairline};
}}

QFrame#aiHeader {{
    background: {canvas};
    border-bottom: 1px solid {hairline};
}}

QFrame#surface, QFrame#inspectorCard {{
    background: {canvas_soft};
    border: 1px solid {hairline};
    border-radius: 12px;
}}

QFrame#emptyCard {{
    background: {canvas_soft};
    border: 1px solid {hairline};
    border-radius: 16px;
}}

QFrame#clipboardBanner {{
    background: {primary_tint};
    border: 1px solid {primary_border};
    border-left: 3px solid {primary};
    border-radius: 8px;
}}

QFrame#headerDivider {{
    background: {hairline};
}}

QFrame#sidebarDivider, QFrame#settingsDivider {{
    background: {hairline};
}}

/* ── Typography Roles ────────────────────────────────────────────────────── */
QLabel#brandTitle {{
    font-size: 15px;
    font-weight: 700;
    color: {ink};
    letter-spacing: -0.2px;
}}

QLabel#brandTag {{
    font-size: 11px;
    font-weight: 600;
    color: {ink_muted};
    background: {surface_active};
    border-radius: 4px;
    padding: 1px 6px;
}}

QLabel#eyebrow {{
    font-size: 11px;
    font-weight: 600;
    color: {ink_faint};
    letter-spacing: 0.4px;
}}

QLabel#breadcrumb {{
    font-size: 13px;
    font-weight: 500;
    color: {ink_secondary};
}}

QLabel#viewTitle {{
    font-size: 22px;
    font-weight: 700;
    color: {ink};
    letter-spacing: -0.4px;
}}

QLabel#sectionTitle {{
    font-size: 15px;
    font-weight: 700;
    color: {ink};
    letter-spacing: -0.2px;
}}

QLabel#pageTitle {{
    font-size: 19px;
    font-weight: 700;
    color: {ink};
    letter-spacing: -0.3px;
}}

QLabel#pageSubtitle {{
    font-size: 12.5px;
    color: {ink_muted};
}}

QLabel#cardTitle {{
    font-size: 13.5px;
    font-weight: 600;
    color: {ink};
}}

QLabel#fieldHint, QLabel#muted {{
    font-size: 12px;
    color: {ink_muted};
}}

QLabel#emptyTitle {{
    font-size: 16px;
    font-weight: 600;
    color: {ink};
}}

QLabel#emptySubtitle {{
    font-size: 13px;
    color: {ink_muted};
}}

QLabel#calloutText {{
    font-size: 12.5px;
    color: {primary_text};
}}

QLabel#metricPill {{
    background: {canvas_soft};
    color: {ink_secondary};
    border: 1px solid {hairline};
    border-radius: 10px;
    min-height: 20px;
    padding: 2px 10px;
    font-size: 12px;
    font-weight: 500;
}}

QLabel#badge, QToolButton#badge {{
    background: {canvas_soft};
    color: {ink_secondary};
    border: 1px solid {hairline};
    border-radius: 9px;
    min-height: 18px;
    padding: 2px 9px;
    font-size: 12px;
    font-weight: 500;
}}

QLabel#badge[state="online"], QToolButton#badge[state="online"] {{
    background: {success_bg};
    color: {success_text};
    border-color: transparent;
}}

QLabel#badge[state="offline"], QToolButton#badge[state="offline"] {{
    background: {risk_bg};
    color: {risk_text};
    border-color: transparent;
}}

QToolButton#badge[state="offline"]:hover, QToolButton#badge[state="offline"]:focus {{
    border-color: {risk_border};
}}

QLabel#badge[state="ai"] {{
    background: {ai_bg};
    color: {ai_text};
    border-color: {ai_border};
}}

QLabel#badge[risk="high"] {{
    background: {risk_bg};
    color: {risk_text};
    border-color: {risk_border};
    border-radius: 6px;
}}

QLabel#badge[risk="caution"] {{
    background: {caution_bg};
    color: {caution_text};
    border-color: {caution_border};
    border-radius: 6px;
}}

QLabel#badge[risk="safe"], QLabel#badge[risk="low"] {{
    background: {success_bg};
    color: {success_text};
    border-color: transparent;
    border-radius: 6px;
}}

/* ── Inputs (DESIGN.md: tight 4px radius, 1px border, clean white surface) ── */
QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QComboBox,
QSpinBox, QDoubleSpinBox, QTimeEdit {{
    background: {surface};
    color: {ink};
    border: 1px solid {input_border};
    border-radius: 4px;
    selection-background-color: {primary_tint};
    selection-color: {ink};
}}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {{
    min-height: 28px;
    padding: 3px 9px;
}}

QLineEdit#sidebarSearch {{
    background: {surface};
    border: 1px solid {hairline};
    border-radius: 6px;
    min-height: 28px;
    padding: 3px 10px;
    font-size: 12.5px;
}}

QLineEdit#sidebarSearch:focus {{
    border-color: {primary};
}}

QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {{
    padding-right: 22px;
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: 0;
}}

QComboBox::down-arrow, QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{arrow_down}");
    width: 10px;
    height: 6px;
}}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{arrow_up}");
    width: 10px;
    height: 6px;
}}

QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 18px;
    border: 0;
    border-left: 1px solid {hairline};
    border-top-right-radius: 4px;
    background: {canvas_soft};
}}

QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 18px;
    border: 0;
    border-left: 1px solid {hairline};
    border-top: 1px solid {hairline};
    border-bottom-right-radius: 4px;
    background: {canvas_soft};
}}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background: {surface_hover};
}}

QComboBox QLineEdit {{
    background: transparent;
    border: 0;
    padding: 0;
    min-height: 0;
}}

QPlainTextEdit, QTextEdit {{
    padding: 6px 8px;
}}

QTextBrowser#aiTranscript {{
    background: {canvas};
    border: 0;
    padding: 4px 2px;
}}

QPlainTextEdit#aiInput {{
    background: {canvas_soft};
    border: 1px solid {hairline};
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 13px;
}}

QPlainTextEdit#aiInput:focus {{
    background: {surface};
    border-color: {primary};
}}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus {{
    border-color: {primary};
}}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled,
QDoubleSpinBox:disabled, QTimeEdit:disabled {{
    background: {canvas_soft};
    color: {ink_faint};
}}

QComboBox QAbstractItemView {{
    background: {surface};
    color: {ink};
    border: 1px solid {hairline};
    border-radius: 6px;
    padding: 3px;
    selection-background-color: {selection};
    selection-color: {ink};
    outline: 0;
}}

/* ── Checkboxes ──────────────────────────────────────────────────────────── */
QCheckBox {{
    spacing: 8px;
    padding: 3px 0;
    color: {ink_secondary};
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {input_border};
    background: {surface};
}}

QCheckBox::indicator:checked, QCheckBox::indicator:indeterminate {{
    background: {primary};
    border-color: {primary};
}}

QCheckBox::indicator:hover, QCheckBox:focus::indicator {{
    border-color: {primary};
}}

QCheckBox:disabled {{
    color: {ink_faint};
}}

QCheckBox::indicator:disabled {{
    background: {canvas_soft};
    border-color: {hairline};
}}

/* ── Sidebar Navigation Tree ─────────────────────────────────────────────── */
QTreeWidget#sidebarTree {{
    background: {sidebar_bg};
    border: 0;
    outline: 0;
    font-size: 13px;
    color: {ink_secondary};
}}

QTreeWidget#sidebarTree::item {{
    height: 30px;
    padding: 2px 8px;
    margin: 1px 0;
    border-radius: 5px;
    color: {ink_secondary};
}}

QTreeWidget#sidebarTree::item:hover {{
    background: {sidebar_hover};
    color: {ink};
}}

QTreeWidget#sidebarTree::item:selected {{
    background: {sidebar_active};
    color: {ink};
    font-weight: 600;
}}

QTreeWidget#sidebarTree::branch {{
    background: transparent;
}}

/* ── Notion Database Table ───────────────────────────────────────────────── */
QTableView, QTableWidget {{
    background: {canvas};
    border: 1px solid {hairline};
    border-radius: 8px;
    gridline-color: {hairline};
    selection-background-color: {selection};
    selection-color: {ink};
    outline: 0;
}}

QTableWidget#taskTable {{
    background: {canvas};
    border: 0;
    border-top: 1px solid {hairline};
    border-radius: 0;
    alternate-background-color: {canvas};
    selection-background-color: {selection};
    selection-color: {ink};
}}

QTableView::item, QTableWidget::item {{
    padding: 6px 10px;
    border-bottom: 1px solid {hairline};
}}

QTableWidget#taskTable::item:hover {{
    background: {row_hover};
}}

QTableView::item:selected, QTableWidget::item:selected {{
    background: {selection};
    color: {ink};
}}

QHeaderView {{
    background: {canvas};
    border: 0;
}}

QHeaderView::section {{
    background: {canvas_soft};
    color: {ink_muted};
    border: 0;
    border-bottom: 1px solid {hairline};
    padding: 8px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}

QTableWidget#taskTable QHeaderView::section {{
    background: {canvas};
    color: {ink_muted};
    border-bottom: 1px solid {hairline};
    padding: 9px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}

/* ── Buttons (DESIGN.md: 8px utility buttons, full-pill Notion Blue CTAs) ── */
QPushButton, QToolButton {{
    background: {surface};
    color: {ink_secondary};
    border: 1px solid {hairline};
    border-radius: 8px;
    padding: 5px 12px;
    font-weight: 500;
    font-size: 13px;
}}

QPushButton {{
    min-height: 28px;
}}

QPushButton:hover, QToolButton:hover {{
    background: {surface_hover};
    color: {ink};
}}

QPushButton:pressed, QToolButton:pressed {{
    background: {surface_active};
}}

QPushButton:focus, QToolButton:focus {{
    border-color: {primary};
}}

QPushButton:disabled, QToolButton:disabled {{
    color: {ink_faint};
    background: {canvas_soft};
    border-color: {hairline};
}}

/* Primary structural button (Notion Blue) */
QPushButton#primary, QToolButton#primary {{
    background: {primary};
    color: #ffffff;
    border: 1px solid {primary};
    border-radius: 8px;
    font-weight: 600;
    padding: 5px 15px;
}}

QPushButton#primary:hover, QToolButton#primary:hover {{
    background: {primary_hover};
    border-color: {primary_hover};
    color: #ffffff;
}}

QPushButton#primary:pressed, QToolButton#primary:pressed {{
    background: {primary_active};
    border-color: {primary_active};
    color: #ffffff;
}}

QPushButton#primary:disabled, QToolButton#primary:disabled {{
    background: {canvas_soft};
    color: {ink_faint};
    border-color: {hairline};
}}

/* Signature Pill CTA (DESIGN.md button-primary: rounded-full) */
QPushButton#primaryPill, QToolButton#primaryPill {{
    background: {primary};
    color: #ffffff;
    border: 1px solid {primary};
    border-radius: 16px;
    min-height: 30px;
    padding: 4px 16px;
    font-weight: 600;
    font-size: 13px;
}}

QPushButton#primaryPill:hover, QToolButton#primaryPill:hover {{
    background: {primary_hover};
    border-color: {primary_hover};
    color: #ffffff;
}}

QPushButton#primaryPill:pressed, QToolButton#primaryPill:pressed {{
    background: {primary_active};
    border-color: {primary_active};
    color: #ffffff;
}}

QPushButton#primarySubtle {{
    background: {primary_tint};
    color: {primary_text};
    border: 1px solid {primary_border};
    border-radius: 8px;
    font-weight: 500;
}}

QPushButton#primarySubtle:hover {{
    background: {primary_border};
}}

/* Ghost / quiet header & sidebar controls */
QToolButton#headerGhost, QPushButton#headerGhost, QToolButton#aiToggle {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 9px;
    min-height: 26px;
    color: {ink_secondary};
    font-size: 12.5px;
    font-weight: 500;
}}

QToolButton#headerGhost:hover, QPushButton#headerGhost:hover, QToolButton#aiToggle:hover {{
    background: {surface_hover};
    color: {ink};
}}

QToolButton#headerGhost:pressed, QPushButton#headerGhost:pressed, QToolButton#aiToggle:pressed {{
    background: {surface_active};
}}

QToolButton#headerGhost:checked {{
    background: transparent;
    color: {ink};
    font-weight: 600;
}}

QToolButton#aiToggle:checked {{
    background: {ai_bg};
    color: {ai_text};
    border-color: {ai_border};
    font-weight: 600;
}}

QToolButton#headerGhost:disabled, QPushButton#headerGhost:disabled, QToolButton#aiToggle:disabled {{
    color: {ink_faint};
    background: transparent;
    border-color: transparent;
}}

QPushButton#sidebarBtn {{
    background: transparent;
    border: 0;
    border-radius: 5px;
    padding: 6px 10px;
    min-height: 26px;
    text-align: left;
    color: {ink_secondary};
    font-size: 12.5px;
    font-weight: 500;
}}

QPushButton#sidebarBtn:hover {{
    background: {sidebar_hover};
    color: {ink};
}}

QPushButton#sidebarBtn:pressed {{
    background: {sidebar_active};
}}

QToolButton#iconGhost {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 3px 7px;
    min-height: 24px;
    color: {ink_muted};
    font-size: 12.5px;
}}

QToolButton#iconGhost:hover {{
    background: {sidebar_hover};
    color: {ink};
}}

/* Filter chips (inline Notion database views) */
QPushButton#filterChip {{
    background: transparent;
    color: {ink_muted};
    border: 1px solid transparent;
    border-radius: 13px;
    min-height: 24px;
    padding: 2px 11px;
    font-size: 12px;
    font-weight: 500;
}}

QPushButton#filterChip:hover {{
    background: {canvas_soft};
    color: {ink};
}}

QPushButton#filterChip:checked {{
    background: {primary_tint};
    color: {primary_text};
    border-color: {primary_border};
    font-weight: 600;
}}

/* AI Prompt chips */
QPushButton#promptChip {{
    background: {canvas_soft};
    color: {ink_secondary};
    border: 1px solid {hairline};
    border-radius: 8px;
    min-height: 28px;
    padding: 4px 9px;
    font-size: 12px;
    font-weight: 500;
    text-align: left;
}}

QPushButton#promptChip:hover {{
    background: {surface_hover};
    border-color: {input_border};
    color: {ink};
}}

QPushButton#danger:enabled {{
    color: {risk_text};
    border-color: {risk_border};
}}

QPushButton#danger:hover {{
    background: {risk_bg};
    border-color: {danger};
    color: {risk_text};
}}

/* ── Settings & Dialog Chrome ────────────────────────────────────────────── */
QFrame#settingsSidebar {{
    background: {sidebar_bg};
    border-right: 1px solid {hairline};
}}

QListWidget#settingsNav {{
    background: {sidebar_bg};
    border: 0;
    outline: 0;
}}

QListWidget#settingsNav::item {{
    background: transparent;
    color: {ink_secondary};
    padding: 9px 12px;
    margin: 2px 10px;
    border-radius: 5px;
    border-left: 3px solid transparent;
    font-size: 13px;
}}

QListWidget#settingsNav::item:hover {{
    background: {sidebar_hover};
    color: {ink};
}}

QListWidget#settingsNav::item:selected {{
    background: {sidebar_active};
    color: {ink};
    font-weight: 600;
    border-left-color: {primary};
}}

QFrame#settingsCard {{
    background: {surface};
    border: 1px solid {hairline};
    border-radius: 12px;
}}

QFrame#infoCallout {{
    background: {primary_tint};
    border: 1px solid {primary_border};
    border-left: 3px solid {primary};
    border-radius: 8px;
}}

QFrame#dialogHeader {{
    background: {canvas};
    border-bottom: 1px solid {hairline};
}}

QFrame#dialogFooter {{
    background: {canvas_soft};
    border-top: 1px solid {hairline};
}}

QScrollArea#settingsScroll, QWidget#settingsViewport, QWidget#settingsPage {{
    background: {canvas_soft};
    border: 0;
}}

/* ── Tabs, Menus, StatusBar, Scrollbars ──────────────────────────────────── */
QTabWidget::pane {{
    background: {canvas};
    border: 1px solid {hairline};
    border-radius: 8px;
    top: -1px;
}}

QTabBar::tab {{
    background: {canvas_soft};
    color: {ink_muted};
    border: 1px solid {hairline};
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 14px;
    margin-right: 3px;
    font-weight: 500;
}}

QTabBar::tab:hover {{
    color: {ink};
    background: {surface_hover};
}}

QTabBar::tab:selected {{
    background: {canvas};
    color: {ink};
    font-weight: 600;
    border-bottom: 2px solid {primary};
}}

QMenu {{
    background: {surface};
    color: {ink};
    border: 1px solid {hairline};
    border-radius: 8px;
    padding: 4px;
}}

QMenu::item {{
    padding: 6px 22px 6px 12px;
    border-radius: 5px;
    font-size: 12.5px;
}}

QMenu::item:selected {{
    background: {surface_hover};
    color: {ink};
}}

QMenu::item:disabled {{
    color: {ink_faint};
}}

QMenu::separator {{
    height: 1px;
    background: {hairline};
    margin: 4px 6px;
}}

QStatusBar {{
    background: {canvas_soft};
    color: {ink_muted};
    border-top: 1px solid {hairline};
    padding: 2px 8px;
}}

QStatusBar::item {{
    border: 0;
}}

QScrollBar:vertical {{
    width: 9px;
    background: transparent;
    margin: 2px 0;
}}

QScrollBar:horizontal {{
    height: 9px;
    background: transparent;
    margin: 0 2px;
}}

QScrollBar::handle {{
    background: {handle};
    border: 2px solid transparent;
    border-radius: 4px;
    min-height: 28px;
    min-width: 28px;
}}

QScrollBar::handle:hover {{
    background: {handle_hover};
}}

QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0;
    height: 0;
}}

QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent;
}}

QSplitter::handle {{
    background: {hairline};
    width: 1px;
    height: 1px;
}}

QProgressBar {{
    background: {track};
    border: 0;
    border-radius: 4px;
    text-align: center;
    color: {ink_secondary};
    font-size: 11px;
    font-weight: 600;
}}

QProgressBar::chunk {{
    background: {primary};
    border-radius: 4px;
}}

QToolTip {{
    background: {surface};
    color: {ink};
    border: 1px solid {hairline};
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
}}
"""

def _stylesheet(palette: dict, theme: str) -> str:
    icons = Path(__file__).resolve().parent.parent / "assets" / "icons"
    return _STYLE.format(
        **palette,
        arrow_down=(icons / f"chevron-down-{theme}.svg").as_posix(),
        arrow_up=(icons / f"chevron-up-{theme}.svg").as_posix(),
    )


DARK_THEME = _stylesheet(DARK_PALETTE, "dark")
LIGHT_THEME = _stylesheet(LIGHT_PALETTE, "light")


def get_stylesheet(theme_name: str) -> str:
    return DARK_THEME if str(theme_name or "").strip().lower() == "dark" else LIGHT_THEME
