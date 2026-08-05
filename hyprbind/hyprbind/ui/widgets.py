"""Мелкие переиспользуемые виджеты и стили."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from ..core import store  # noqa: E402

# Заголовки и подписи строк libadwaita разбираются как разметка Pango,
# поэтому любой текст от пользователя (команды с &&, имена приложений)
# обязан проходить через экранирование.
esc = GLib.markup_escape_text

CSS = b"""
.keycap {
    background: alpha(currentColor, 0.10);
    border: 1px solid alpha(currentColor, 0.18);
    border-bottom-width: 2px;
    border-radius: 6px;
    padding: 1px 7px;
    font-family: monospace;
    font-size: 0.85em;
    font-weight: bold;
}
.keycap-plus {
    opacity: 0.45;
    font-size: 0.8em;
}
.bind-mono {
    font-family: monospace;
}
.danger-text { color: @error_color; }
"""


def load_css() -> None:
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    display = Gdk.Display.get_default()
    if display is not None:
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


def keycap_box(combo_parts: list[str]) -> Gtk.Box:
    """Сочетание клавиш в виде «клавиш» — Super + Shift + Q."""
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3, valign=Gtk.Align.CENTER)
    for index, part in enumerate(combo_parts):
        if index:
            plus = Gtk.Label(label="+")
            plus.add_css_class("keycap-plus")
            box.append(plus)
        cap = Gtk.Label(label=part)
        cap.add_css_class("keycap")
        box.append(cap)
    return box


def bind_keycaps(bind: store.Bind) -> Gtk.Box:
    parts = [store.MOD_LABELS.get(m, m) for m in bind.ordered_mods] + [bind.key]
    return keycap_box(parts)


def icon_image(icon_name: str, size: int = 32) -> Gtk.Image:
    if icon_name.startswith("/"):
        image = Gtk.Image.new_from_file(icon_name)
    else:
        image = Gtk.Image.new_from_icon_name(icon_name)
    image.set_pixel_size(size)
    return image


def flat_button(icon_name: str, tooltip: str, css: str = "flat") -> Gtk.Button:
    button = Gtk.Button(icon_name=icon_name, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    for cls in css.split():
        button.add_css_class(cls)
    return button


def error_dialog(parent, heading: str, body: str, detail: str = "") -> Adw.AlertDialog:
    dialog = Adw.AlertDialog(heading=heading, body=body)
    if detail:
        buffer = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        buffer.get_buffer().set_text(detail)
        scroller = Gtk.ScrolledWindow(min_content_height=140, max_content_height=260)
        scroller.set_child(buffer)
        scroller.add_css_class("card")
        dialog.set_extra_child(scroller)
    dialog.add_response("ok", "Понятно")
    dialog.present(parent)
    return dialog
