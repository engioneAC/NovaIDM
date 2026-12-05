"""NovaIDM's two Qt palettes and shared widget styles."""

_STYLE = """
QWidget {{ background: {bg}; color: {text}; }}
QLabel, QCheckBox, QToolButton, QWidget#formRow {{ background: transparent; }}
QFrame#surface, QFrame#clipboardBanner, QToolBar {{
    background: {surface}; border: 1px solid {border}; border-radius: 8px;
}}
QFrame#clipboardBanner {{ border-color: {accent}; }}
QLabel#sectionTitle {{ font-size: 16px; font-weight: bold; }}
QLabel#muted {{ color: {muted}; }}
QLabel#pageTitle {{ font-size: 19px; font-weight: 700; }}
QLabel#pageSubtitle {{ font-size: 12px; color: {muted}; }}
QLabel#cardTitle {{ font-size: 13px; font-weight: 600; }}
QLabel#fieldHint {{ font-size: 11.5px; color: {muted}; }}
QLabel#calloutText {{ color: {accent_text}; }}
QLabel#badge {{ color: {accent_text}; padding: 4px 8px; }}
QLabel#badge[risk="high"] {{ background: {risk_bg}; color: {risk_text}; border-radius: 6px; }}
QLabel#badge[risk="caution"] {{ background: {caution_bg}; color: {caution_text}; border-radius: 6px; }}
QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QComboBox, QSpinBox,
QDoubleSpinBox, QTimeEdit, QTableView, QTreeView {{
    background: {surface}; border: 1px solid {border}; border-radius: 6px;
    selection-background-color: {selection}; selection-color: {text};
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {{
    min-height: 30px; padding: 4px 10px; border-radius: 7px;
}}
QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {{ padding-right: 22px; }}
QComboBox QLineEdit {{ background: transparent; border: 0; padding: 0; min-height: 0; }}
QPlainTextEdit, QTextEdit {{ padding: 5px; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus {{ border-color: {accent}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled,
QDoubleSpinBox:disabled, QTimeEdit:disabled {{ background: {alternate}; color: {muted}; }}
QComboBox QAbstractItemView {{
    background: {surface}; border: 1px solid {border};
    selection-background-color: {selection}; selection-color: {text}; outline: 0;
}}
QCheckBox {{ spacing: 8px; padding: 3px 0; }}
QCheckBox::indicator {{
    width: 17px; height: 17px; border-radius: 5px;
    border: 1px solid {border}; background: {surface};
}}
QCheckBox::indicator:checked, QCheckBox::indicator:indeterminate {{
    background: {accent}; border-color: {accent};
}}
QCheckBox::indicator:hover, QCheckBox:focus::indicator {{ border-color: {accent_hover}; }}
QCheckBox:disabled {{ color: {muted}; }}
QCheckBox::indicator:disabled {{ background: {alternate}; border-color: {border}; }}
QCheckBox::indicator:checked:disabled {{ background: {handle}; }}
QTableView {{ alternate-background-color: {alternate}; gridline-color: {alternate}; }}
QTableView::item, QTreeView::item {{ padding: 4px; }}
QTableView::item:selected, QTreeView::item:selected {{ background: {selection}; color: {text}; }}
QHeaderView {{ background: {surface}; }}
QHeaderView::section {{
    background: {alternate}; color: {muted}; border: 0; border-bottom: 1px solid {border};
    padding: 7px 9px; font-weight: 600;
}}
QPushButton, QToolButton {{ border: 1px solid {border}; border-radius: 7px; padding: 5px 9px; }}
QPushButton {{ background: {surface}; min-height: 30px; padding: 5px 14px; font-weight: 500; }}
QPushButton:hover, QToolButton:hover, QToolButton:checked {{ background: {selection}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {accent}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {alternate}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {muted}; background: {alternate}; }}
QPushButton#primary, QToolButton#primary {{
    background: {accent}; color: white; border-color: {accent}; font-weight: 700;
}}
QPushButton#primary:hover, QToolButton#primary:hover {{ background: {accent_hover}; }}
QPushButton#primary:pressed, QToolButton#primary:pressed {{ background: {accent_pressed}; }}
QPushButton#primary:disabled, QToolButton#primary:disabled {{
    background: {alternate}; color: {muted}; border-color: {border};
}}
QPushButton#primarySubtle {{ background: {accent_tint}; color: {accent_text}; border-color: {callout_border}; }}
QPushButton#primarySubtle:hover {{ background: {selection}; border-color: {accent}; }}
QPushButton#danger:enabled {{ color: {risk_text}; }}
QPushButton#danger:hover {{ background: {risk_bg}; border-color: {danger}; color: {risk_text}; }}
QFrame#settingsSidebar {{ background: {sidebar_bg}; border-right: 1px solid {border}; }}
QListWidget#settingsNav {{ background: transparent; border: 0; outline: 0; }}
QListWidget#settingsNav::item {{
    background: {sidebar_bg}; padding: 10px 14px; margin: 2px 10px; border-radius: 8px;
    border-left: 3px solid transparent;
}}
QListWidget#settingsNav::item:hover {{ background: {alternate}; }}
QListWidget#settingsNav::item:selected {{
    background: {nav_selected}; color: {accent_text}; font-weight: 600;
    border-left-color: {accent};
}}
QFrame#settingsCard {{ background: {surface}; border: 1px solid {border}; border-radius: 10px; }}
QFrame#settingsDivider {{ background: {border}; }}
QFrame#infoCallout {{
    background: {accent_tint}; border: 1px solid {callout_border};
    border-left: 3px solid {accent}; border-radius: 8px;
}}
QFrame#dialogFooter {{ background: {sidebar_bg}; border-top: 1px solid {border}; }}
QScrollArea#settingsScroll, QWidget#settingsViewport, QWidget#settingsPage {{
    background: transparent; border: 0;
}}
QTabWidget::pane {{ border: 1px solid {border}; border-radius: 6px; top: -1px; }}
QTabBar::tab {{ background: {alternate}; border: 1px solid {border}; padding: 7px 12px; }}
QTabBar::tab:selected {{ background: {surface}; border-bottom: 2px solid {accent}; }}
QMenu {{ background: {surface}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 6px 25px; }}
QMenu::item:selected {{ background: {selection}; }}
QMenu::item:disabled {{ color: {muted}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px; }}
QScrollBar:vertical {{ width: 10px; background: {bg}; margin: 0; }}
QScrollBar:horizontal {{ height: 10px; background: {bg}; margin: 0; }}
QScrollBar::handle {{ background: {handle}; border: 2px solid {bg}; border-radius: 5px; min-height: 24px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: {border}; }}
QProgressBar {{
    background: {alternate}; border: 1px solid {border}; border-radius: 5px;
    text-align: center; color: {text};
}}
QProgressBar::chunk {{ background: {progress}; border-radius: 4px; }}
QToolTip {{ background: {surface}; color: {text}; border: 1px solid {border}; padding: 4px; }}
"""

_DARK = dict(
    bg="#0f172a", surface="#162033", alternate="#1c2940", border="#29354d",
    text="#f1f5f9", muted="#94a3b8", sidebar_bg="#131d30",
    accent="#6366f1", accent_hover="#7477f5", accent_pressed="#4f46e5",
    accent_text="#c7d2fe", accent_tint="rgba(99, 102, 241, 41)", callout_border="#393f75",
    selection="#303a65", nav_selected="#252d54", handle="#586982", progress="#6366f1",
    danger="#ef4444", risk_bg="#422735", risk_text="#fca5a5",
    caution_bg="#483b28", caution_text="#ffe1a6",
)
_LIGHT = dict(
    bg="#f3f6fb", surface="#ffffff", alternate="#f8fafc", border="#dbe3ef",
    text="#0f172a", muted="#64748b", sidebar_bg="#f8fafc",
    accent="#4f46e5", accent_hover="#4338ca", accent_pressed="#3730a3",
    accent_text="#3730a3", accent_tint="#eef2ff", callout_border="#d5dafe",
    selection="#e0e7ff", nav_selected="#e8ecff", handle="#9baac0", progress="#6366f1",
    danger="#dc2626", risk_bg="#fef2f2", risk_text="#b91c1c",
    caution_bg="#fff0cc", caution_text="#6e501b",
)

DARK_THEME = _STYLE.format(**_DARK)
LIGHT_THEME = _STYLE.format(**_LIGHT)


def get_stylesheet(theme_name: str) -> str:
    return LIGHT_THEME if theme_name.strip().lower() == "light" else DARK_THEME
