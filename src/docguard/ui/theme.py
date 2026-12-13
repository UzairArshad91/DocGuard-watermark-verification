"""One stylesheet, two palettes."""

DARK = {
    "page": "#11161C", "panel": "#1A222B", "field": "#202B36", "line": "#31404D",
    "text": "#F3F6F8", "muted": "#95A4B2", "accent": "#55C2A3", "accent_hover": "#43A98E",
    "on_accent": "#10211D", "danger": "#E68181", "selected": "#24423D",
}
LIGHT = {
    "page": "#F3F6F8", "panel": "#FFFFFF", "field": "#EEF2F5", "line": "#D5DEE5",
    "text": "#17212B", "muted": "#566572", "accent": "#16866C", "accent_hover": "#116A56",
    "on_accent": "#FFFFFF", "danger": "#B83C3C", "selected": "#D8EDE7",
}

_TEMPLATE = """
* { font-family: "Segoe UI"; font-size: 14px; }
QWidget { color: @text; }
QMainWindow, QDialog, QMessageBox, #page { background: @page; }
#sidebar { background: @panel; border-right: 1px solid @line; }
#panel { background: @panel; border: 1px solid @line; border-radius: 12px; }
#brand { color: @accent; font-size: 15px; font-weight: 700; letter-spacing: 2px; }
#title { font-size: 24px; font-weight: 600; }
#muted { color: @muted; }
#error { color: @danger; }
#success { color: @accent; }
QLineEdit, QComboBox, QPlainTextEdit {
    background: @field; border: 1px solid @line; border-radius: 6px; padding: 8px 10px;
    selection-background-color: @accent; selection-color: @on_accent;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border-color: @accent; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView { background: @panel; border: 1px solid @line; }
QPushButton {
    background: @field; border: 1px solid @line; border-radius: 6px; padding: 8px 16px;
}
QPushButton:hover, QPushButton:focus { border-color: @accent; }
QPushButton:disabled { color: @muted; background: transparent; border-color: @line; }
#primary { background: @accent; color: @on_accent; border-color: @accent; font-weight: 600; }
#primary:hover { background: @accent_hover; }
#primary:disabled { background: @field; color: @muted; border-color: @line; }
#danger { color: @danger; }
#nav { background: transparent; border: none; text-align: left; padding: 10px 14px; }
#nav:hover, #nav:focus { background: @field; }
#nav:checked { background: @selected; font-weight: 600; }
QTableWidget {
    background: @panel; border: 1px solid @line; border-radius: 8px; outline: none;
}
QTableWidget::item { padding: 8px; border-bottom: 1px solid @line; }
QTableWidget::item:selected { background: @selected; color: @text; }
QHeaderView, QHeaderView::section { background: @panel; }
QHeaderView::section {
    color: @muted; border: none; border-bottom: 1px solid @line; padding: 8px; font-weight: 600;
}
QToolTip { background: @panel; color: @text; border: 1px solid @line; }
QScrollBar:vertical { background: transparent; width: 10px; }
QScrollBar::handle:vertical { background: @line; border-radius: 5px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
"""


def stylesheet(dark: bool) -> str:
    result = _TEMPLATE
    palette = DARK if dark else LIGHT
    # Longest names first, so "@accent" does not replace part of "@accent_hover".
    for name in sorted(palette, key=len, reverse=True):
        result = result.replace(f"@{name}", palette[name])
    return result
