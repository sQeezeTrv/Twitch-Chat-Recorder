"""Небольшие, необязательные анимации интерфейса на штатных средствах Qt."""

from ._common import *


class AnimatedStack(QStackedWidget):
    """QStackedWidget с коротким горизонтальным переходом между страницами."""

    DURATION_MS = 190

    def __init__(self, parent=None):
        super().__init__(parent)
        self._animations_enabled = False
        self._transition_group = None
        self._outgoing_widget = None

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._animations_enabled = True

    def setCurrentWidget(self, widget) -> None:
        self.setCurrentIndex(self.indexOf(widget))

    def _finish_transition(self) -> None:
        group = self._transition_group
        outgoing = self._outgoing_widget
        self._transition_group = None
        self._outgoing_widget = None
        if group is not None:
            group.stop()
            group.deleteLater()
        if outgoing is not None:
            outgoing.hide()
            outgoing.move(0, 0)
        current = self.currentWidget()
        if current is not None:
            current.move(0, 0)
            current.show()
            current.raise_()

    def setCurrentIndex(self, index: int) -> None:
        previous_index = self.currentIndex()
        if self._transition_group is not None:
            self._finish_transition()

        previous_widget = self.currentWidget()
        super().setCurrentIndex(index)
        if (
            not self._animations_enabled
            or index == previous_index
            or index < 0
            or previous_widget is None
        ):
            return

        current = self.currentWidget()
        if current is None:
            return

        width = max(1, self.width())
        direction = 1 if index > previous_index else -1
        incoming_start = QPoint(width * direction, 0)
        outgoing_end = QPoint(-width * direction, 0)
        origin = QPoint(0, 0)
        self._outgoing_widget = previous_widget

        previous_widget.setGeometry(self.rect())
        previous_widget.show()
        current.setGeometry(self.rect())
        current.move(incoming_start)
        current.show()
        previous_widget.raise_()

        group = QParallelAnimationGroup(self)
        outgoing = QPropertyAnimation(previous_widget, b"pos", group)
        outgoing.setDuration(self.DURATION_MS)
        outgoing.setStartValue(origin)
        outgoing.setEndValue(outgoing_end)
        outgoing.setEasingCurve(QEasingCurve.Type.OutCubic)

        incoming = QPropertyAnimation(current, b"pos", group)
        incoming.setDuration(self.DURATION_MS)
        incoming.setStartValue(incoming_start)
        incoming.setEndValue(origin)
        incoming.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._transition_group = group
        group.finished.connect(self._finish_transition)
        group.start()


def animate_scrollbar(scrollbar, target: int, owner: QWidget, duration: int = 190) -> None:
    """Плавно прокручивает полосу, не создавая таймеров или потоков."""
    animation = getattr(owner, "_scroll_animation", None)
    if animation is not None:
        animation.stop()
        animation.deleteLater()

    target = max(scrollbar.minimum(), min(int(target), scrollbar.maximum()))
    if scrollbar.value() == target:
        owner._scroll_animation = None
        return

    animation = QPropertyAnimation(scrollbar, b"value", owner)
    animation.setDuration(duration)
    animation.setStartValue(scrollbar.value())
    animation.setEndValue(target)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    owner._scroll_animation = animation
    animation.finished.connect(
        lambda o=owner, a=animation: (setattr(o, "_scroll_animation", None), a.deleteLater())
    )
    animation.start()




class _SnapshotOverlay(QWidget):
    """Непрозрачный снимок старого интерфейса для короткого crossfade."""

    def __init__(self, snapshot: QPixmap, parent: QWidget):
        super().__init__(parent)
        self._snapshot = snapshot
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(parent.rect())

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(self.rect(), self._snapshot)
        painter.end()


def animate_widget_snapshot(owner: QWidget, snapshot: QPixmap, duration: int = 220) -> None:
    """Растворяет снимок прежнего интерфейса поверх уже обновлённой темы."""
    previous = getattr(owner, "_theme_overlay", None)
    previous_animation = getattr(owner, "_theme_animation", None)
    if previous_animation is not None:
        previous_animation.stop()
        previous_animation.deleteLater()
    if previous is not None:
        previous.hide()
        previous.deleteLater()

    overlay = _SnapshotOverlay(snapshot, owner)
    effect = QGraphicsOpacityEffect(overlay)
    effect.setOpacity(1.0)
    overlay.setGraphicsEffect(effect)
    overlay.show()
    overlay.raise_()

    animation = QPropertyAnimation(effect, b"opacity", owner)
    animation.setDuration(duration)
    animation.setStartValue(1.0)
    animation.setEndValue(0.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    owner._theme_overlay = overlay
    owner._theme_animation = animation

    def cleanup():
        if getattr(owner, "_theme_overlay", None) is overlay:
            owner._theme_overlay = None
            owner._theme_animation = None
        overlay.deleteLater()
        animation.deleteLater()

    animation.finished.connect(cleanup)
    animation.start()
