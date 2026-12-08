"""Application stylesheet, built only from a :class:`~themes.Palette` and :class:`~tokens.Metrics`.

Custom-painted widgets (see ``widgets.py``) draw themselves; this sheet styles
the stock Qt widgets that remain: line edits, spin boxes, combo boxes, the sheet
editor, lists and trees, scroll bars, menus, tooltips and dialogs. Nothing here
is hard-coded - sizes come from ``Metrics`` and colours from ``Palette``.
"""

from __future__ import annotations

from themes import Palette, mix
from tokens import FONT_MONO, FONT_UI, Metrics


def _families(names: tuple[str, ...]) -> str:
    return ", ".join(f'"{n}"' for n in names)


def build_qss(p: Palette, m: Metrics) -> str:
    """Return the full application stylesheet."""
    ui, mono = _families(FONT_UI), _families(FONT_MONO)
    rc, rcard, rchip = m.r("control"), m.r("card"), m.r("chip")
    pad_v, pad_h = m.sp(0.5), m.sp(1.5)
    h_md = m.h("md")
    sel = p.accent_soft
    hover_row = mix(p.surface, p.text, 0.06)
    scroll_w = m.sp(1.5)
    return f"""
* {{ font-family: {ui}; font-size: {m.fs('body')}px; }}
QMainWindow, QDialog, QWidget#root {{ background: {p.bg}; }}
QWidget {{ color: {p.text2}; }}
QLabel {{ background: transparent; color: {p.text2}; }}
QLabel#display {{ color: {p.text}; font-size: {m.fs('display')}px; font-weight: 600; }}
QLabel#title {{ color: {p.text}; font-size: {m.fs('title')}px; font-weight: 600; }}
QLabel#cardtitle {{ color: {p.text}; font-size: {m.fs('title')}px; font-weight: 600; }}
QLabel#song {{ color: {p.text}; font-size: {m.fs('title')}px; font-weight: 600; }}
QLabel#value {{ color: {p.text}; font-weight: 600; }}
QLabel#accent {{ color: {p.accent}; font-weight: 600; }}
QLabel#dim, QLabel#subtitle, QLabel#footer {{ color: {p.dim}; font-size: {m.fs('caption')}px; }}
QLabel#rowtitle {{ color: {p.text}; font-weight: 500; }}
QFrame#sep {{ background: {p.border}; max-height: 1px; min-height: 1px; border: none; }}
QLabel#hint {{ color: {p.dim}; font-size: {m.fs('caption')}px; }}
QFrame#hintbar QLabel#hint {{ color: {p.text2}; }}
QLabel#pagesub {{ color: {p.text2}; font-size: {m.fs('small')}px; }}
QFrame#hintbar {{ background: {p.raised}; border: 1px solid {p.border}; border-radius: {rchip}px; }}
QLabel#scrubber {{ color: {p.accent}; font-family: {mono}; font-size: {m.fs('title')}px;
    background: {p.raised}; border: 1px solid {p.border}; border-radius: {rc}px;
    padding: {pad_v}px {pad_h}px; }}
QLabel#statvalue {{ color: {p.text}; font-size: {m.fs('title')}px; font-weight: 600; }}
QLabel#statlabel {{ color: {p.dim}; font-size: {m.fs('caption')}px; }}
QLabel#warn {{ color: {p.warn}; font-weight: 600; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {p.raised}; color: {p.text}; border: 1px solid {p.border};
    border-radius: {rc}px; padding: 0 {pad_h}px; min-height: {h_md - 2}px;
    selection-background-color: {sel}; selection-color: {p.text}; }}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {p.border_hi}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border: 1px solid {p.accent}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled
    {{ color: {p.dim}; background: {mix(p.surface, p.raised, 0.5)}; border-color: {p.border}; }}
QSpinBox, QDoubleSpinBox {{ padding-right: {m.sp(2.5)}px; max-height: {h_md - 2}px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button
    {{ width: {m.sp(2.5)}px; border: none; background: transparent; }}
QSpinBox::up-arrow, QSpinBox::down-arrow, QDoubleSpinBox::up-arrow, QDoubleSpinBox::down-arrow
    {{ width: 0; height: 0; image: none; }}
QComboBox {{ padding-right: {m.sp(3)}px; }}
QComboBox::drop-down {{ border: none; width: {m.sp(3)}px; }}
QComboBox::down-arrow {{ width: 0; height: 0; image: none; }}
QComboBox QAbstractItemView {{ background: {p.overlay}; color: {p.text2}; border: 1px solid {p.border_hi};
    border-radius: {rc}px; padding: {m.sp(0.5)}px; outline: 0;
    selection-background-color: {sel}; selection-color: {p.text}; }}
QComboBox QAbstractItemView::item {{ min-height: {m.h('sm')}px; padding: 0 {pad_h}px; border-radius: {rchip}px; }}

QPlainTextEdit {{ background: {p.raised}; color: {p.text2}; border: 1px solid {p.border};
    border-radius: {rc}px; padding: {m.sp(1)}px; font-family: {mono}; font-size: {m.fs('editor')}px;
    selection-background-color: {sel}; selection-color: {p.text}; }}
QPlainTextEdit:focus {{ border: 1px solid {p.accent}; }}

QTreeWidget, QListWidget {{ background: {p.raised}; color: {p.text2}; border: 1px solid {p.border};
    border-radius: {rc}px; padding: {m.sp(0.5)}px; outline: 0;
    selection-background-color: {sel}; selection-color: {p.text}; }}
QListWidget::item {{ min-height: {m.h('sm') + m.sp(0.5)}px; padding: 0 {m.sp(1)}px;
    border-radius: {rchip}px; }}
QTreeWidget::item {{ min-height: {m.h('sm') + m.sp(0.5)}px; padding: 0 {m.sp(0.5)}px; border-radius: 0; }}
QTreeWidget::item:hover, QListWidget::item:hover {{ background: {hover_row}; }}
QTreeWidget::item:selected, QListWidget::item:selected {{ background: {sel}; color: {p.text}; }}
QTreeWidget:focus, QListWidget:focus {{ border: 1px solid {p.accent}; }}

QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: {p.surface}; color: {p.dim}; border: none;
    border-bottom: 1px solid {p.border}; padding: 0 {m.sp(1)}px; min-height: {m.h('sm')}px;
    font-size: {m.fs('caption')}px; font-weight: 600; }}
QHeaderView::section:hover {{ color: {p.text}; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: {scroll_w}px; margin: {m.sp(0.5)}px 0; }}
QScrollBar::handle:vertical {{ background: {p.border_hi}; border-radius: {scroll_w // 2 - 1}px;
    min-height: {m.sp(3)}px; margin: 0 {m.sp(0.5)}px; }}
QScrollBar::handle:vertical:hover {{ background: {p.accent}; }}
QScrollBar:horizontal {{ background: transparent; height: {scroll_w}px; margin: 0 {m.sp(0.5)}px; }}
QScrollBar::handle:horizontal {{ background: {p.border_hi}; border-radius: {scroll_w // 2 - 1}px;
    min-width: {m.sp(3)}px; margin: {m.sp(0.5)}px 0; }}
QScrollBar::handle:horizontal:hover {{ background: {p.accent}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QToolTip {{ background: {p.overlay}; color: {p.text}; border: 1px solid {p.border_hi};
    padding: {m.sp(0.5)}px {m.sp(1)}px; border-radius: {rchip}px; }}
QMenu {{ background: {p.overlay}; color: {p.text2}; border: 1px solid {p.border_hi};
    border-radius: {rc}px; padding: {m.sp(0.5)}px; }}
QMenu::item {{ padding: {m.sp(1)}px {m.sp(2)}px; border-radius: {rchip}px; }}
QMenu::item:selected {{ background: {sel}; color: {p.text}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: {m.sp(0.5)}px {m.sp(1)}px; }}

QMessageBox, QDialog {{ background: {p.bg}; }}
QDialog QLabel {{ color: {p.text2}; }}
QMessageBox QPushButton, QDialogButtonBox QPushButton {{ background: {p.raised}; color: {p.text};
    border: 1px solid {p.border}; border-radius: {rc}px; padding: 0 {m.sp(2)}px; min-height: {h_md - 2}px;
    font-weight: 600; }}
QMessageBox QPushButton:hover, QDialogButtonBox QPushButton:hover {{ border-color: {p.accent};
    background: {mix(p.raised, p.accent, 0.14)}; }}
QMessageBox QPushButton:pressed, QDialogButtonBox QPushButton:pressed {{ background: {mix(p.raised, p.accent, 0.28)}; }}
QMessageBox QPushButton:default, QDialogButtonBox QPushButton:default {{ background: {p.accent};
    color: {p.on_accent}; border-color: {p.accent}; }}
QColorDialog, QFileDialog {{ background: {p.bg}; }}
"""
