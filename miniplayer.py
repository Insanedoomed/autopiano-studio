"""Mini Player: a tiny always-on-top window with transport, progress and the title.

It never touches input: its buttons call the same ``MainWindow`` slots as the big
play / pause / stop buttons (which go to the engine). It does not take keyboard
focus (``WindowDoesNotAcceptFocus``), so clicking it does not pull focus away
from the game - which is where the keys must keep going.
"""

from __future__ import annotations

from typing import Protocol

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QWidget

from engine import PAUSED, PLAYING, STOPPED, format_clock
from paintutil import accent_brush, qc
from style import manager
from widgets import Button

MINI_W, MINI_H = 380, 76          # px at 100 % UI scale


class MiniHost(Protocol):
    """What the mini player needs from the main window."""

    def mini_snapshot(self) -> tuple[str, str, float, float, float]: ...
    def play(self) -> None: ...
    def toggle_pause(self) -> None: ...
    def stop(self) -> None: ...
    def leave_mini(self) -> None: ...


class MiniPlayer(QWidget):
    """The Mini Player window."""

    moved = Signal()

    def __init__(self, host: MiniHost) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
        self._host = host
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("Auto Piano Mini")
        manager.sized(self, w=MINI_W, h=MINI_H)
        self._snap: tuple[str, str, float, float, float] = (STOPPED, "No song playing", 0.0, 0.0, 0.0)
        self._drag: tuple[QPoint, QPoint] | None = None

        lay = QHBoxLayout(self)
        manager.spaced(lay, (2, 1, 1.5, 2.5), 0.5)
        lay.addStretch(1)
        self.play_btn = Button("", "play", variant="primary", round_=True, size="md")
        self.play_btn.setToolTip("Play / pause")
        self.play_btn.clicked.connect(self._on_play)
        self.stop_btn = Button("", "stop", variant="ghost", round_=True)
        self.stop_btn.setToolTip("Stop")
        self.stop_btn.clicked.connect(host.stop)
        self.back_btn = Button("", "expand", variant="ghost", round_=True)
        self.back_btn.setToolTip("Back to the full window")
        self.back_btn.clicked.connect(host.leave_mini)
        for b in (self.play_btn, self.stop_btn, self.back_btn):
            lay.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)

        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self.refresh)
        manager.changed.connect(self.update)

    # ---- public ----------------------------------------------------------------

    def snapshot(self) -> tuple[str, str, float, float, float]:
        """The values currently shown: (state, title, fraction, elapsed, remaining)."""
        return self._snap

    def refresh(self) -> None:
        """Pull state from the main window and repaint if it changed."""
        snap = self._host.mini_snapshot()
        if snap != self._snap:
            self._snap = snap
            self.play_btn.set_icon_name("pause" if snap[0] == PLAYING else "play")
            self.update()

    def place(self, pos: tuple[int, int] | None) -> None:
        """Move to ``pos`` (when it is on a screen) or to the top-right corner."""
        if pos is not None:
            point = QPoint(*pos)
            if any(s.availableGeometry().contains(point + QPoint(20, 10)) for s in QGuiApplication.screens()):
                self.move(point)
                return
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.width() - 24, screen.top() + 24)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    # ---- interaction -------------------------------------------------------------

    def _on_play(self) -> None:
        if self._snap[0] == STOPPED:
            self._host.play()
        else:
            self._host.toggle_pause()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = (event.globalPosition().toPoint(), self.pos())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None:
            start, origin = self._drag
            self.move(origin + event.globalPosition().toPoint() - start)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None:
            self._drag = None
            self.moved.emit()

    # ---- painting -----------------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        pal, m = manager.palette, manager.metrics
        state, title, frac, elapsed, remaining = self._snap
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(qc(pal.surface))
        p.setPen(QPen(qc(pal.border_hi), 1))
        p.drawRoundedRect(r, m.r("card"), m.r("card"))
        left, top = m.sp(2), m.sp(1.5)
        text_w = self.play_btn.x() - left - m.sp(1)
        tfont = manager.font("title", semibold=True)
        p.setFont(tfont)
        p.setPen(qc(pal.text))
        p.drawText(QRectF(left, top, text_w, m.px(22)), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QFontMetrics(tfont).elidedText(title, Qt.TextElideMode.ElideRight, int(text_w)))
        status = {PLAYING: "Playing", PAUSED: "Paused"}.get(state, "Stopped")
        clock = f"{format_clock(elapsed)} / -{format_clock(remaining)}" if state != STOPPED else status
        p.setFont(manager.font("caption", mono=True))
        p.setPen(qc(pal.accent if state == PLAYING else pal.text2))
        p.drawText(QRectF(left, top + m.px(22), text_w, m.px(18)),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   f"{status}   {clock}" if state != STOPPED else status)
        # progress
        bar = QRectF(left, self.height() - m.sp(2) - m.px(4), self.width() - 2 * left, m.px(4))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qc(pal.border, 0.9))
        p.drawRoundedRect(bar, bar.height() / 2, bar.height() / 2)
        if frac > 0:
            fill = QRectF(bar.x(), bar.y(), max(bar.height(), bar.width() * min(1.0, frac)), bar.height())
            p.setBrush(accent_brush(pal, QRectF(bar.x(), bar.y(), bar.width(), bar.height())))
            p.drawRoundedRect(fill, bar.height() / 2, bar.height() / 2)
        p.end()
