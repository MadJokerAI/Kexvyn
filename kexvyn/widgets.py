"""Custom widgets. Designer shows these as plain boxes; the app draws the real thing."""
import html
from pathlib import Path

from PySide6.QtCore import QFile, QIODevice, QPointF, QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QFrame

from . import theme
from .color import LUMA, apply
from .text import render
from .video import Settings, clamp_area, has_text, logo_layer, text_layer

ACCENT = QColor("#3b82f6")
HANDLE = 12  # size of the corner handles on the bounce area
LEFT = Qt.MouseButton.LeftButton


def load_ui(name, parent=None):
    """Load a layout made in Qt Widgets Designer."""
    path = Path(__file__).resolve().parent / "ui" / name
    loader = QUiLoader()
    loader.registerCustomWidget(PreviewWidget)
    file = QFile(str(path))
    if not file.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError(f"Could not open {path}: {file.errorString()}")
    try:
        window = loader.load(file, parent)
    finally:
        file.close()
    if window is None:
        raise RuntimeError(f"Could not load {path}: {loader.errorString()}")
    theme.restyle(window)
    return window


def show_settings(view, rows):
    """ComfyUI settings as headings with a value below."""
    view.setHtml("".join(f"<p><b style='color: {ACCENT.name()}'>{html.escape(str(name))}</b><br>"
                         f"{html.escape(str(value)).replace(chr(10), '<br>')}</p>" for name, value in rows))


class PreviewWidget(QFrame):
    """The current video frame, with the logo and text drawn where the export will put them.

    While the video is stopped they can be dragged, and so can the bounce area.
    Layers are called "logo" and "text". The active one shows its route and handles."""

    placePicked = Signal(str, str)  # layer, start/end/appear/finish
    placeDragged = Signal(str, str, object)  # layer, place, (x, y) as fractions of the video
    areaDragged = Signal(str, object)  # layer, (x, y, width, height) as fractions of the video

    def __init__(self, parent=None):
        super().__init__(parent)
        self.frame = QImage()
        self.logo = QImage()
        self.settings = Settings()
        self.active = "logo"
        self.video_size = (1920, 1080)
        self.duration = 0.0
        self.luma = LUMA["bt709"]
        self.graded = (None, QImage())  # what it was made from, and the result
        self.time = None  # seconds while playing, None while stopped
        self.message = "Add a video to see it here"
        self.drag = None  # (layer, what, grab offset or the area's fixed corner)
        self.setMouseTracking(True)

    def set_settings(self, settings, logo):
        self.settings, self.logo = settings, logo
        self.update()

    def set_active(self, layer):
        self.active = layer
        self.update()

    def set_video(self, size, message="", duration=0.0, luma=LUMA["bt709"]):
        """Switch to another video. Its frames arrive through set_frame."""
        self.video_size, self.message, self.duration, self.luma = size, message, duration, luma
        self.frame, self.time, self.drag = QImage(), None, None
        self.update()

    def set_frame(self, image, time=None):
        self.frame, self.time = image, time
        self.update()

    # ----- geometry
    def video_rect(self):
        area = QRectF(self.contentsRect()).adjusted(10, 10, -10, -10)
        vw, vh = self.video_size
        scale = max(0.001, min(area.width() / vw, area.height() / vh))
        rect = QRectF(0, 0, vw * scale, vh * scale)
        rect.moveCenter(area.center())
        return rect

    def scale(self):
        return self.video_rect().width() / self.video_size[0]

    def to_screen(self, x, y, w, h):
        """Video pixels to widget coordinates."""
        video, scale = self.video_rect(), self.scale()
        return QRectF(video.x() + x * scale, video.y() + y * scale, w * scale, h * scale)

    def layers(self):
        """What is on the video, bottom first."""
        found = {}
        if self.settings.use_logo and not self.logo.isNull():
            found["logo"] = logo_layer(self.settings, *self.video_size)
        if has_text(self.settings):
            found["text"] = text_layer(self.settings, *self.video_size)
        return found

    def places(self, name):
        """The places that matter for the layer's movement, with their rectangles."""
        layer = self.layers().get(name)
        if layer is None or layer.motion.move == "Bounce":
            return {}
        m = layer.motion
        found = {"start": m.position}
        if m.move in ("Slide", "Slide2"):
            found["end"] = m.end
        if m.move == "Slide2":
            found |= {"appear": m.appear, "finish": m.finish}
        return {place: self.to_screen(*layer.box(where)) for place, where in found.items()}

    def area_rect(self, name):
        x, y, w, h = clamp_area(self.layers()[name].motion.area)
        vw, vh = self.video_size
        return self.to_screen(x * vw, y * vh, w * vw, h * vh)

    def handles(self, name):
        """Corner handles of the bounce area, each with the opposite corner that stays put."""
        r = self.area_rect(name)
        corners = ((r.topLeft(), r.bottomRight()), (r.topRight(), r.bottomLeft()),
                   (r.bottomRight(), r.topLeft()), (r.bottomLeft(), r.topRight()))
        result = []
        for corner, opposite in corners:
            box = QRectF(0, 0, HANDLE, HANDLE)
            box.moveCenter(corner)
            # inside the video, so the handles of a full-size area are not cut off
            box.moveLeft(max(r.left(), min(box.left(), r.right() - HANDLE)))
            box.moveTop(max(r.top(), min(box.top(), r.bottom() - HANDLE)))
            result.append((box, opposite))
        return result

    # ----- dragging
    def hit(self, pos):
        """(layer, what, anchor) under the mouse. The active layer wins, except that its
        bounce area comes last, because it can cover everything else."""
        layers = self.layers()
        if self.time is not None:
            return None
        bouncing = self.active in layers and layers[self.active].motion.move == "Bounce"
        if bouncing:
            for box, opposite in self.handles(self.active):
                if box.adjusted(-4, -4, 4, 4).contains(pos):
                    return self.active, "corner", opposite
        for name in sorted(layers, key=lambda n: n != self.active):
            for place, rect in reversed(self.places(name).items()):  # the one drawn last is on top
                if rect.contains(pos):
                    return name, place, pos - rect.topLeft()
        if bouncing:
            r = self.area_rect(self.active)
            if r.contains(pos):
                return self.active, "area", pos - r.topLeft()
        return None

    def mousePressEvent(self, event):
        if event.button() != LEFT:
            return
        self.drag = self.hit(event.position())
        if self.drag and self.drag[1] not in ("corner", "area"):
            self.placePicked.emit(*self.drag[:2])

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not event.buttons() & LEFT:
            hit = self.hit(pos)
            self.setCursor(Qt.CursorShape.ArrowCursor if hit is None else
                           Qt.CursorShape.CrossCursor if hit[1] == "corner" else Qt.CursorShape.SizeAllCursor)
            return
        if self.drag is None or self.time is not None:
            return
        name, what, anchor = self.drag
        layer = self.layers().get(name)
        if layer is None:
            return
        video = self.video_rect()

        def fraction(point):
            return (point.x() - video.x()) / video.width(), (point.y() - video.y()) / video.height()

        if what == "corner":
            fixed = fraction(anchor)
            moved = [max(0.0, min(1.0, v)) for v in fraction(pos)]
            low = [min(a, b) for a, b in zip(fixed, moved)]
            self.areaDragged.emit(name, clamp_area((*low, *(abs(a - b) for a, b in zip(fixed, moved)))))
        elif what == "area":
            self.areaDragged.emit(name, clamp_area((*fraction(pos - anchor), *layer.motion.area[2:])))
        else:
            x, y, _w, _h = layer.box(fraction(pos - anchor))  # keeps it within its limits
            self.placeDragged.emit(name, what, (x / layer.vw, y / layer.vh))

    def mouseReleaseEvent(self, event):
        self.drag = None

    # ----- painting
    def picture(self, size):
        """The frame with the Color tab applied, at the size it is shown (quicker than the full frame)."""
        s = self.settings
        if not s.use_color or s.grade.neutral:
            return self.frame
        source = (self.frame.cacheKey(), s.grade, self.luma, size.width(), size.height())
        if self.graded[0] != source:
            small = self.frame.scaled(size, mode=Qt.TransformationMode.SmoothTransformation)
            self.graded = (source, apply(small, s.grade, self.luma))
        return self.graded[1]

    def draw_layer(self, painter, name, layer, x, y, visible=1.0):
        """x, y is the top left of the turned picture, in video pixels."""
        image, opacity = (self.logo, self.settings.opacity) if name == "logo" else (
            render(self.settings.text, *self.video_size), 100)
        _x, _y, bw, bh = layer.box()
        w, h = layer.w * self.scale(), layer.h * self.scale()
        painter.save()
        painter.setOpacity(opacity / 100 * visible)
        painter.translate(self.to_screen(x, y, bw, bh).center())
        painter.rotate(layer.motion.angle)
        painter.drawImage(QRectF(-w / 2, -h / 2, w, h), image)
        painter.restore()

    def draw_editing(self, painter, name, layer):
        """Route and handles, only while the video is stopped."""
        places = self.places(name)
        dashes = QPen(ACCENT, 2, Qt.PenStyle.DashLine)
        painter.setPen(dashes)
        for a, b in (("start", "end"), ("appear", "finish")):
            if a in places and b in places:
                painter.drawLine(places[a].center(), places[b].center())
                for place in (a, b):
                    painter.drawRect(places[place])
                    label = QRectF(places[place].topLeft() - QPointF(0, 19), QSizeF(52, 18))
                    if label.top() < self.video_rect().top():  # no room above
                        label.moveTop(places[place].bottom() + 1)
                    painter.fillRect(label, ACCENT)
                    painter.setPen(QColor("#ffffff"))
                    painter.drawText(label, Qt.AlignmentFlag.AlignCenter, place.capitalize())
                    painter.setPen(dashes)
        if layer.motion.move == "Bounce":
            painter.drawRect(self.area_rect(name))
            for box, _opposite in self.handles(name):
                painter.fillRect(box, ACCENT)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        video = self.video_rect()
        if self.frame.isNull():
            painter.fillRect(video, theme.color("#2a2e37"))
            painter.setPen(theme.color("#8b93a3"))
            painter.drawText(video, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
        else:
            painter.drawImage(video, self.picture((video.size() * self.devicePixelRatioF()).toSize()))
        painter.setClipRect(video)
        layers = self.layers()
        for name, layer in layers.items():
            m = layer.motion
            if self.time is not None:
                for track in layer.tracks(self.duration):
                    self.draw_layer(painter, name, layer, *track.at(self.time))
            elif m.move == "Bounce":  # where the bounce begins
                x, y, _visible = layer.tracks(self.duration or 1.0)[0].at(0)
                self.draw_layer(painter, name, layer, x, y)
            else:
                stops = {"start": m.position, "end": m.end, "appear": m.appear, "finish": m.finish}
                for place in self.places(name):
                    x, y, _w, _h = layer.box(stops[place])
                    self.draw_layer(painter, name, layer, x, y, 1.0 if place == "start" else 0.6)
        if self.time is None and self.active in layers:
            self.draw_editing(painter, self.active, layers[self.active])
