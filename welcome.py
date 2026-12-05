"""The first-run welcome: three steps, no reading required.

1. Open your songs folder.
2. Play the demo - **sound only**, so nothing can be typed into the app itself
   (it has the focus on first launch).
3. Pick your game window - keys only go to the game after this.

The dialog is only ever shown by ``MainWindow.maybe_welcome`` so tests never get a
blocking modal dialog unless they ask for one.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout)

import paths
import version
from style import manager
from ui_helpers import hbox as _hbox
from widgets import Button

#: (title, hint, button label) - the three steps, in order.
STEPS = (
    ("Open your songs folder",
     "Songs are one .txt each. Drop yours in, then press Library to see them.",
     "Open songs folder"),
    ("Play the demo (sound only)",
     "Hear a demo through your speakers. Nothing is typed into any window.",
     "Play the demo"),
    ("Pick your game window",
     "Choose the game window the notes should go to. Until you do, nothing is typed.",
     "Pick window\u2026"),
)
STEP_BUTTONS = ("open_data_folder", "start_demo", "pick_focus_window")


def should_show(prefs) -> bool:
    """True on the first run (and after "Delete autopiano_settings.ini")."""
    return not prefs.flag("welcome/done", False)


def finish(prefs, always: bool = False) -> None:
    """Remember that the welcome ran (``always`` keeps it coming back)."""
    prefs.set_flag("welcome/done", not always)


class WelcomeDialog(QDialog):
    """The 3-step welcome window, built on the app's own widgets and theme."""

    def __init__(self, window, parent=None) -> None:
        super().__init__(parent or window)
        self.window = window
        self.setWindowTitle(f"Welcome to {version.APP_NAME}")
        self.setModal(True)
        self.setMinimumWidth(manager.metrics.px(560))
        outer = QVBoxLayout(self)
        manager.spaced(outer, (3, 3, 3, 3), 2)

        title = QLabel(f"{version.APP_NAME} {version.__version__}")
        title.setObjectName("display")
        outer.addWidget(title)
        intro = QLabel("Three short steps and you are playing. Everything is local: "
                       "no account, no internet needed.")
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        self.buttons: list[Button] = []
        for number, (step_title, hint, label) in enumerate(STEPS, start=1):
            outer.addWidget(self._step(number, step_title, hint, label))

        folder = QLabel(f"Songs and settings: {paths.data_dir()}")
        folder.setObjectName("hint")
        folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        folder.setWordWrap(True)
        outer.addWidget(folder)

        self.always_check = QCheckBox("Show this window every time")
        self.always_check.setToolTip("Leave it off to see the welcome only on the first run.")
        outer.addWidget(self.always_check)

        footer = _hbox(1)
        footer.addStretch(1)
        self.skip_btn = Button("Skip for now", variant="ghost")
        self.done_btn = Button("Done", variant="primary")
        self.skip_btn.clicked.connect(self._on_done)
        self.done_btn.clicked.connect(self._on_done)
        footer.addWidget(self.skip_btn)
        footer.addWidget(self.done_btn)
        outer.addLayout(footer)

    def _step(self, number: int, title: str, hint: str, label: str) -> QFrame:
        """One numbered row with its button."""
        frame = QFrame()
        frame.setObjectName("welcomeStep")
        row = QHBoxLayout(frame)
        manager.spaced(row, (2, 2, 2, 2), 1.5)
        badge = QLabel(str(number))
        badge.setObjectName("welcomeNumber")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(manager.metrics.px(30), manager.metrics.px(30))
        row.addWidget(badge)
        text = QVBoxLayout()
        manager.spaced(text, 0, 0.4)
        name = QLabel(title)
        name.setObjectName("rowtitle")
        note = QLabel(hint)
        note.setObjectName("hint")
        note.setWordWrap(True)
        text.addWidget(name)
        text.addWidget(note)
        row.addLayout(text, 1)
        button = Button(label, "play" if number == 2 else "import")
        button.clicked.connect(self._action(number - 1))
        row.addWidget(button)
        self.buttons.append(button)
        return frame

    def _action(self, index: int):
        def run() -> None:
            getattr(self.window, STEP_BUTTONS[index], lambda: None)()
        return run

    def _on_done(self) -> None:
        finish(self.window._prefs, self.always_check.isChecked())
        self.accept()


def show(window) -> WelcomeDialog:
    """Show the welcome modally and remember that it ran."""
    dialog = WelcomeDialog(window)
    window._welcome_dialog = dialog
    try:
        dialog.exec()
    finally:
        if not window._prefs.flag("welcome/done", False):
            finish(window._prefs)
        window._welcome_dialog = None
    return dialog
