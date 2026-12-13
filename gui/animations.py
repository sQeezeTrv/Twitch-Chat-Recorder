"""Небольшие, необязательные анимации интерфейса на штатных средствах Qt."""

from ._common import *


class AnimatedStack(QStackedWidget):
    """QStackedWidget с коротким плавным появлением новой страницы."""

    DURATION_MS = 175

    def __init__(self, parent=None):
        super().__init__(parent)
        self._animations_enabled = False
        self._fade_effects = {}

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._animations_enabled = True

    def setCurrentWidget(self, widget) -> None:
        self.setCurrentIndex(self.indexOf(widget))

    def setCurrentIndex(self, index: int) -> None:
        previous = self.currentIndex()
        super().setCurrentIndex(index)
        if not self._animations_enabled or index == previous or index < 0:
            return

        widget = self.widget(index)
        effect = self._fade_effects.get(widget)
        if effect is None:
            effect = QGraphicsOpacityEffect(widget)
            widget.setGraphicsEffect(effect)
            self._fade_effects[widget] = effect

        animation = getattr(widget, "_page_fade_animation", None)
        if animation is not None:
            animation.stop()
            animation.deleteLater()

        effect.setOpacity(0.0)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(self.DURATION_MS)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        widget._page_fade_animation = animation
        animation.finished.connect(
            lambda w=widget, a=animation: (setattr(w, "_page_fade_animation", None), a.deleteLater())
        )
        animation.start()


def animate_scrollbar(scrollbar, target: int, owner: QWidget, duration: int = 190) -> None:
    """Плавно прокручивает полосу, не создавая таймеров или потоков."""
    animation = getattr(owner, "_scroll_animation", None)
    if animation is not None:
        animation.stop()
        animation.deleteLater()

    target = max(scrollbar.minimum(), min(int(target), scrollbar.maximum()))
    if scrollbar.value() == target:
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
