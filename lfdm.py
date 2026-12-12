#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Sistema LFDM - TUI de pedidos.

Uso:
    python lfdm.py
    python lfdm.py --check
    python lfdm.py --dry-run
    python lfdm.py --demo-ticket

Compatible con Python 2.7 y Python 3.4+. Solo biblioteca estandar.
"""
from __future__ import print_function

import argparse
import locale
import os
import sys
import textwrap
import time

try:
    import fcntl
except ImportError:
    fcntl = None

try:
    import curses
except ImportError:
    curses = None

import lfdm_core as core

VERSION = core.VERSION
PY2 = core.PY2


class InstanceLock(object):
    """Evita dos instancias escribiendo la misma base."""

    def __init__(self, path):
        self.path = path
        self.handle = None

    def acquire(self):
        if fcntl is None:
            return True
        try:
            self.handle = open(self.path, "a+")
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.handle.seek(0)
            self.handle.truncate()
            self.handle.write(str(os.getpid()))
            self.handle.flush()
            return True
        except (IOError, OSError):
            if self.handle is not None:
                try:
                    self.handle.close()
                except IOError:
                    pass
                self.handle = None
            return False

    def release(self):
        if self.handle is None:
            return
        try:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        except (IOError, OSError):
            pass
        try:
            self.handle.close()
        except IOError:
            pass
        self.handle = None


class App(object):
    def __init__(self, cfg, db_path, dry_run=False, base_dir=None):
        self.cfg = cfg
        self.db = db_path
        self.dry_run = dry_run
        self.base_dir = base_dir or core.BASE_DIR
        self.order = core.Order(cfg["tipo_default"])
        self.focus = "items"
        self.cursor = 0
        self.button = 0
        self.offset = 0
        self.status = ""
        if all(item["monto"] == 0 for item in cfg["items"]):
            self.status = "Aviso: todos los precios de config.json estan en 0."

    def reset_order(self):
        self.order = core.Order(self.cfg["tipo_default"])


BUTTONS = [
    ("CONFIRMAR E IMPRIMIR", "confirm"),
    ("MODIFICAR MONTO", "total"),
    None,
    ("BORRAR ULTIMO PEDIDO", "delete_last"),
    ("EDITAR ULTIMO PEDIDO", "edit_last"),
    ("VER LISTA", "list"),
]


def menu_entries(cfg):
    entries = []
    for group_name, items in cfg["menu"]:
        entries.append(("group", group_name, None))
        for item in items:
            entries.append(("item", None, item))
    return entries


def first_item_entry(entries):
    for index, entry in enumerate(entries):
        if entry[0] == "item":
            return index
    return 0


def next_item_entry(entries, index, delta):
    candidate = index + delta
    while 0 <= candidate < len(entries):
        if entries[candidate][0] == "item":
            return candidate
        candidate += delta
    return index


def entry_for_item(cfg, code):
    for index, entry in enumerate(menu_entries(cfg)):
        if entry[0] == "item" and entry[2]["codigo"] == code:
            return index
    return 0


def next_button(index, delta):
    candidate = index + delta
    while 0 <= candidate < len(BUTTONS):
        if BUTTONS[candidate] is not None:
            return candidate
        candidate += delta
    return index


def _put(win, y, x, text, attr=0, width=None):
    if curses is None:
        return
    if text is None:
        return
    text = core.to_text(text)
    height, screen_width = win.getmaxyx()
    if y < 0 or y >= height or x < 0 or x >= screen_width:
        return
    if width is None:
        width = screen_width - x
    if width <= 0:
        return
    text = text[:width]
    if PY2:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        try:
            win.addstr(y, x, text.encode(encoding, "replace"), attr)
        except (TypeError, UnicodeError, curses.error):
            pass
    else:
        try:
            win.addstr(y, x, text, attr)
        except curses.error:
            pass


def _center(win, y, text, attr=0):
    height, width = win.getmaxyx()
    text = core.to_text(text)
    x = max(0, (width - len(text)) // 2)
    _put(win, y, x, text, attr, width - x)


def _draw_box(win, top, left, height, width, title=None):
    if height < 3 or width < 4:
        return
    _put(win, top, left, "+" + "-" * (width - 2) + "+")
    for row in range(1, height - 1):
        _put(win, top + row, left, "|")
        _put(win, top + row, left + width - 1, "|")
    _put(win, top + height - 1, left, "+" + "-" * (width - 2) + "+")
    if title:
        _put(win, top, left + 2, " " + title[:width - 6] + " ", curses.A_BOLD, width - 4)


def _modal_size(win, wanted_width, wanted_height):
    height, width = win.getmaxyx()
    box_width = min(wanted_width, max(20, width - 4))
    box_height = min(wanted_height, max(3, height - 2))
    top = max(1, (height - box_height) // 2)
    left = max(1, (width - box_width) // 2)
    return top, left, box_height, box_width


def _screen_too_small(win):
    height, width = win.getmaxyx()
    if height < 24 or width < 80:
        win.erase()
        _center(win, height // 2 - 1, "La terminal es demasiado chica.", curses.A_BOLD)
        _center(win, height // 2, "Se necesita al menos 80x24 (actual %dx%d)." % (width, height))
        _center(win, height // 2 + 2, "Presione una tecla para reintentar.")
        win.refresh()
        win.getch()
        return True
    return False


def draw_main(win, app):
    cfg = app.cfg
    height, width = win.getmaxyx()
    win.erase()

    title = "Sistema LFDM"
    if app.order.is_editing():
        title += "  -  EDITANDO FILA %d" % (app.order.source_row + 1)
    _center(win, 0, title, curses.A_BOLD)
    _put(win, 1, 0, "-" * width)

    split = max(44, (width * 2) // 3)
    if split > width - 28:
        split = width - 28
    left_x = 2
    left_width = split - left_x - 1
    right_x = split + 2
    right_width = width - right_x - 1
    for row in range(2, height - 2):
        _put(win, row, split, "|")

    entries = menu_entries(cfg)
    visible = height - 4
    if app.cursor < app.offset:
        app.offset = app.cursor
    if app.cursor >= app.offset + visible:
        app.offset = app.cursor - visible + 1
    max_offset = max(0, len(entries) - visible)
    if app.offset > max_offset:
        app.offset = max_offset

    row = 2
    for index in range(app.offset, min(len(entries), app.offset + visible)):
        kind, group_name, item = entries[index]
        if kind == "group":
            _put(win, row, left_x, " " + group_name.upper(), curses.A_BOLD, left_width)
        else:
            count = app.order.count(item["codigo"])
            mark = "[%d]" % count if count else "[ ]"
            base = " %s %s %s" % (mark, item["codigo"], item["nombre"])
            price = core.format_money(item["monto"])
            if len(base) + len(price) + 1 <= left_width:
                text = base + " " * (left_width - len(base) - len(price)) + price
            else:
                text = base[:left_width]
            if len(text) < left_width:
                text += " " * (left_width - len(text))
            attr = curses.A_REVERSE if (app.focus == "items" and index == app.cursor) else 0
            _put(win, row, left_x, text, attr, left_width)
        row += 1

    for index, button in enumerate(BUTTONS):
        if button is None:
            continue
        label = button[0]
        attr = curses.A_REVERSE if (app.focus == "buttons" and index == app.button) else 0
        text = label[:right_width]
        if len(text) < right_width:
            text += " " * (right_width - len(text))
        _put(win, 3 + index, right_x, text, attr, right_width)

    selected_item = entries[app.cursor][2] if entries and entries[app.cursor][0] == "item" else None
    _put(win, 9, right_x, "-" * right_width)
    if selected_item is not None:
        _put(win, 10, right_x, "DETALLE " + selected_item["codigo"], curses.A_BOLD, right_width)
        indexes = app.order.line_indexes(selected_item["codigo"])
        detail_lines = []
        if selected_item.get("subitems"):
            if not indexes:
                detail_lines.append("Sin unidades")
            else:
                for position, line_index in enumerate(indexes):
                    line = app.order.lines[line_index]
                    if line.subitems:
                        detail = ", ".join(core.subitem_names(cfg, line.subitems))
                    else:
                        detail = "(sin subitem)"
                    detail_lines.extend(
                        _wrap_text("U%d: %s" % (position + 1, detail), right_width)
                    )
        else:
            detail_lines.append("Sin subitems")
            detail_lines.append("Precio " + core.format_money(selected_item["monto"]))
        max_detail_rows = max(1, height - 16)
        if len(detail_lines) > max_detail_rows:
            detail_lines = detail_lines[:max_detail_rows - 1] + ["..."]
        for offset, detail in enumerate(detail_lines):
            _put(win, 11 + offset, right_x, detail, 0, right_width)

    total = app.order.total(cfg)
    total_label = "MANUAL" if app.order.total_override is not None else "TOTAL"
    total_text = "%s %s" % (total_label, core.format_money(total))
    if len(total_text) > right_width:
        total_text = total_text[-right_width:]
    _put(win, height - 4, right_x, " " * max(0, right_width - len(total_text)) + total_text, curses.A_BOLD, right_width)
    _put(win, height - 5, right_x, "-" * right_width)

    if app.status:
        status = app.status
    elif app.order.units():
        status = "Unidades: %d   Tipo: %s" % (app.order.units(), app.order.tipo)
    else:
        status = "Pedido vacio. Elija un item con Enter."
    if app.order.is_editing():
        status += "   (Esc descarta)"
    _put(win, height - 2, 1, status, 0, width - 2)

    if app.focus == "items":
        help_text = "Flechas mover  Enter detalles  E subitems  Supr quitar  Tab botones  Q salir"
    else:
        help_text = "Flechas mover  Enter aceptar  Tab items  Q salir"
    _put(win, height - 1, 1, help_text, curses.A_DIM, width - 2)
    win.refresh()


def _safe_flow(win, app, function, *args):
    try:
        return function(win, app, *args)
    except core.LfdmError as exc:
        show_message(win, "ERROR", [core.to_text(exc)])
    except Exception as exc:  # noqa: BLE001 - la TUI no debe caerse
        log_error(app, exc)
        show_message(win, "ERROR INESPERADO", [core.to_text(exc)])
    return None


def log_error(app, exc):
    try:
        import traceback
        path = os.path.join(app.base_dir, "lfdm-error.log")
        with open(path, "a") as handle:
            handle.write("\n[%s]\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            traceback.print_exc(file=handle)
    except Exception:
        pass


def _tui_loop(win, cfg, db_path, dry_run, base_dir):
    if curses is None:
        raise core.LfdmError("curses no esta disponible.")
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    win.keypad(True)
    app = App(cfg, db_path, dry_run, base_dir)
    entries = menu_entries(cfg)
    app.cursor = first_item_entry(entries)
    app.button = 0

    while True:
        if _screen_too_small(win):
            continue
        draw_main(win, app)
        key = win.getch()
        if key == -1:
            continue
        if key == curses.KEY_RESIZE:
            continue

        if key in (ord("q"), ord("Q")):
            if not app.order.units() and not app.order.is_editing():
                break
            if ask_yes_no(win, "Hay un pedido sin guardar. Salir igual?", default=False):
                break
            continue

        if key in (3,):
            break

        if key in (curses.KEY_LEFT,):
            app.focus = "items"
            app.status = ""
            continue
        if key in (curses.KEY_RIGHT,):
            app.focus = "buttons"
            app.status = ""
            continue
        if key in (9,):
            app.focus = "buttons" if app.focus == "items" else "items"
            app.status = ""
            continue

        if app.focus == "items":
            if key == curses.KEY_UP:
                app.cursor = next_item_entry(entries, app.cursor, -1)
                app.status = ""
            elif key == curses.KEY_DOWN:
                app.cursor = next_item_entry(entries, app.cursor, 1)
                app.status = ""
            elif key in (10, 13, curses.KEY_ENTER, 32):
                item = entries[app.cursor][2]
                _safe_flow(win, app, add_item_flow, item)
            elif key in (ord("e"), ord("E")):
                item = entries[app.cursor][2]
                _safe_flow(win, app, edit_subitems_flow, item)
            elif key in (curses.KEY_BACKSPACE, 127, 8, curses.KEY_DC):
                item = entries[app.cursor][2]
                if app.order.remove_last(item["codigo"]):
                    app.status = "Se quito una unidad de %s." % item["nombre"]
                else:
                    app.status = "No hay unidades de %s." % item["nombre"]
            elif key == 27:
                if app.order.is_editing() or app.order.units():
                    if ask_yes_no(win, "Descartar el pedido actual?", default=False):
                        app.reset_order()
                        app.status = "Pedido descartado."
                else:
                    app.status = ""
        else:
            if key == curses.KEY_UP:
                app.button = next_button(app.button, -1)
            elif key == curses.KEY_DOWN:
                app.button = next_button(app.button, 1)
            elif key in (10, 13, curses.KEY_ENTER, 32):
                action = BUTTONS[app.button][1]
                if action == "confirm":
                    _safe_flow(win, app, confirm_flow)
                elif action == "total":
                    _safe_flow(win, app, modify_total_flow)
                elif action == "delete_last":
                    _safe_flow(win, app, delete_last_flow)
                elif action == "edit_last":
                    _safe_flow(win, app, edit_last_flow)
                elif action == "list":
                    _safe_flow(win, app, view_list_flow)


def run_tui(cfg, db_path, dry_run=False, base_dir=None):
    if curses is None:
        write_stderr("lfdm: curses no esta disponible en este Python.\n")
        return 2
    lock = InstanceLock(db_path + ".lock")
    if not lock.acquire():
        write_stderr("lfdm: ya hay otra instancia abierta usando %s.\n" % db_path)
        return 2
    try:
        curses.wrapper(_tui_loop, cfg, db_path, dry_run, base_dir or core.BASE_DIR)
    except KeyboardInterrupt:
        return 130
    except curses.error as exc:
        write_stderr("lfdm: error de terminal: " + core.to_text(exc) + "\n")
        return 1
    finally:
        lock.release()
    return 0


# --- dialogos -------------------------------------------------------------

def _wrap_text(text, width):
    text = core.to_text(text)
    result = []
    for raw in text.splitlines() or [""]:
        parts = textwrap.wrap(
            raw,
            width=max(1, width),
            break_long_words=True,
            break_on_hyphens=False,
        )
        result.extend(parts or [""])
    return result


def show_message(win, title, lines):
    height, screen_width = win.getmaxyx()
    box_width = min(64, max(24, screen_width - 6))
    wrapped = []
    for line in lines:
        wrapped.extend(_wrap_text(line, box_width - 4))
    max_lines = max(1, height - 8)
    if len(wrapped) > max_lines:
        wrapped = wrapped[:max_lines - 1] + ["..."]
    box_height = len(wrapped) + 5
    top, left, box_height, box_width = _modal_size(win, box_width, box_height)
    win.erase()
    _draw_box(win, top, left, box_height, box_width, title)
    for index, line in enumerate(wrapped):
        _put(win, top + 2 + index, left + 2, line, 0, box_width - 4)
    _put(win, top + box_height - 2, left + 2, "Presione una tecla.", curses.A_DIM, box_width - 4)
    win.refresh()
    win.getch()


def ask_yes_no(win, question, default=False):
    selected = 0 if default else 1
    box_width = min(60, max(30, win.getmaxyx()[1] - 6))
    wrapped = _wrap_text(question, box_width - 4)
    box_height = len(wrapped) + 6
    top, left, box_height, box_width = _modal_size(win, box_width, box_height)

    while True:
        win.erase()
        _draw_box(win, top, left, box_height, box_width, "CONFIRMAR")
        for index, line in enumerate(wrapped):
            _put(win, top + 2 + index, left + 2, line, 0, box_width - 4)
        options_y = top + box_height - 3
        yes_attr = curses.A_REVERSE if selected == 0 else 0
        no_attr = curses.A_REVERSE if selected == 1 else 0
        _put(win, options_y, left + 6, "  SI  ", yes_attr)
        _put(win, options_y, left + 20, "  NO  ", no_attr)
        _put(win, top + box_height - 2, left + 2,
             "Izquierda/derecha elige. Enter acepta. Esc = %s."
             % ("SI" if default else "NO"), curses.A_DIM, box_width - 4)
        win.refresh()
        key = win.getch()
        if key in (curses.KEY_LEFT, curses.KEY_RIGHT, 9, ord("a"), ord("A")):
            selected = 1 - selected
        elif key in (ord("s"), ord("S")):
            return True
        elif key in (ord("n"), ord("N")):
            return False
        elif key in (10, 13, curses.KEY_ENTER):
            return selected == 0
        elif key in (27,):
            return default
        elif key == curses.KEY_RESIZE:
            top, left, box_height, box_width = _modal_size(win, box_width, box_height)


def ask_digits(win, title, prompt, initial="", max_len=9, replace_on_type=False):
    buffer = initial
    touched = False
    box_width = min(60, max(30, win.getmaxyx()[1] - 6))
    box_height = 6
    top, left, box_height, box_width = _modal_size(win, box_width, box_height)
    try:
        curses.curs_set(1)
    except curses.error:
        pass
    try:
        while True:
            win.erase()
            _draw_box(win, top, left, box_height, box_width, title)
            _put(win, top + 2, left + 2, prompt, 0, box_width - 4)
            field_x = left + 2 + len(prompt)
            field_width = max(1, box_width - 4 - len(prompt))
            _put(win, top + 2, field_x, buffer[:field_width], curses.A_BOLD, field_width)
            _put(win, top + 4, left + 2,
                 "Enter acepta. Supr borra. Esc cancela.", curses.A_DIM, box_width - 4)
            win.move(top + 2, min(field_x + len(buffer), left + box_width - 2))
            win.refresh()
            key = win.getch()
            if key in (10, 13, curses.KEY_ENTER):
                return buffer
            if key in (27,):
                return None
            if key in (curses.KEY_BACKSPACE, 127, 8):
                buffer = buffer[:-1]
                touched = True
            elif key in (curses.KEY_DC, ord("c"), ord("C")):
                buffer = ""
                touched = True
            elif 48 <= key <= 57:
                if replace_on_type and not touched:
                    buffer = ""
                if len(buffer) < max_len:
                    buffer += chr(key)
                    touched = True
            elif key == curses.KEY_RESIZE:
                top, left, box_height, box_width = _modal_size(win, box_width, box_height)
    finally:
        try:
            curses.curs_set(0)
        except curses.error:
            pass


def ask_quantity(win):
    while True:
        raw = ask_digits(
            win,
            "DETALLES",
            "Unidades (1-99), vacio = 1: ",
            initial="",
            max_len=2,
        )
        if raw is None:
            return None
        if raw.strip() == "":
            return 1
        try:
            quantity = int(raw)
        except ValueError:
            quantity = 0
        if 1 <= quantity <= 99:
            return quantity
        show_message(win, "CANTIDAD INVALIDA", ["Ingrese un numero entre 1 y 99."])


def choose_subitems(win, cfg, item, preselect=None, suffix=None):
    sub_codes = list(item.get("subitems", []))
    if not sub_codes:
        return []

    selected = set(preselect or [])
    cursor = 0
    message = ""
    ok_index = len(sub_codes)
    entry_count = len(sub_codes) + 1
    box_width = min(60, max(34, win.getmaxyx()[1] - 6))
    box_height = min(entry_count + 8, win.getmaxyx()[0] - 2)
    top, left, box_height, box_width = _modal_size(win, box_width, box_height)
    visible = max(1, box_height - 7)
    offset = 0

    while True:
        if cursor < offset:
            offset = cursor
        if cursor >= offset + visible:
            offset = cursor - visible + 1
        win.erase()
        _draw_box(win, top, left, box_height, box_width, "SUBITEMS")
        _put(win, top + 1, left + 2, item["nombre"], curses.A_BOLD, box_width - 4)
        if suffix:
            _put(win, top + 2, left + 2, suffix, curses.A_DIM, box_width - 4)
        for row in range(visible):
            index = offset + row
            if index > ok_index:
                break
            if index == ok_index:
                text = "[ AGREGAR ]"
                attr = curses.A_BOLD if index == cursor else 0
                if index == cursor:
                    attr |= curses.A_REVERSE
                _put(win, top + 4 + row, left + 3, text, attr, box_width - 5)
                continue
            code = sub_codes[index]
            sub = cfg["subitems_by_code"].get(code)
            name = sub["nombre"] if sub else code
            text = "[%s] %s %s" % ("x" if code in selected else " ", code, name)
            attr = curses.A_REVERSE if index == cursor else 0
            _put(win, top + 4 + row, left + 3, text, attr, box_width - 5)
        if message:
            _put(win, top + box_height - 3, left + 2, message, curses.A_BOLD, box_width - 4)
        _put(win, top + box_height - 2, left + 2,
             "Enter marca/desmarca. Elija AGREGAR. Esc cancela.",
             curses.A_DIM, box_width - 4)
        win.refresh()
        key = win.getch()
        if key == curses.KEY_UP:
            cursor = max(0, cursor - 1)
            message = ""
        elif key == curses.KEY_DOWN:
            cursor = min(ok_index, cursor + 1)
            message = ""
        elif key in (10, 13, curses.KEY_ENTER):
            if cursor == ok_index:
                if selected:
                    return [code for code in sub_codes if code in selected]
                message = "Obligatorio: seleccione al menos un subitem."
                try:
                    win.beep()
                except curses.error:
                    pass
            else:
                code = sub_codes[cursor]
                if code in selected:
                    selected.remove(code)
                else:
                    selected.add(code)
                message = ""
        elif key in (27,):
            return None
        elif key == curses.KEY_RESIZE:
            top, left, box_height, box_width = _modal_size(win, box_width, box_height)
            visible = max(1, box_height - 7)


def choose_unit(win, cfg, order, item, indexes):
    cursor = 0
    box_width = min(62, max(36, win.getmaxyx()[1] - 6))
    box_height = min(len(indexes) + 6, win.getmaxyx()[0] - 2)
    top, left, box_height, box_width = _modal_size(win, box_width, box_height)
    visible = max(1, box_height - 5)
    offset = 0

    while True:
        if cursor < offset:
            offset = cursor
        if cursor >= offset + visible:
            offset = cursor - visible + 1
        win.erase()
        _draw_box(win, top, left, box_height, box_width, "ELEGIR UNIDAD")
        _put(win, top + 1, left + 2, item["nombre"], curses.A_BOLD, box_width - 4)
        for row in range(visible):
            position = offset + row
            if position >= len(indexes):
                break
            line_index = indexes[position]
            line = order.lines[line_index]
            if line.subitems:
                detail = ", ".join(core.subitem_names(cfg, line.subitems))
            else:
                detail = "(sin subitem)"
            text = "Unidad %d: %s" % (position + 1, detail)
            attr = curses.A_REVERSE if position == cursor else 0
            _put(win, top + 3 + row, left + 3, text, attr, box_width - 5)
        _put(win, top + box_height - 2, left + 2,
             "Enter edita. Esc cancela.", curses.A_DIM, box_width - 4)
        win.refresh()
        key = win.getch()
        if key == curses.KEY_UP:
            cursor = max(0, cursor - 1)
        elif key == curses.KEY_DOWN:
            cursor = min(len(indexes) - 1, cursor + 1)
        elif key in (10, 13, curses.KEY_ENTER):
            return indexes[cursor]
        elif key in (27,):
            return None


def confirm_dialog(win, cfg, order):
    summary = []
    visible_summary = max(1, win.getmaxyx()[0] - 20)
    for line in order.lines[:visible_summary]:
        item = cfg["items_by_code"].get(line.item_code)
        name = item["nombre"] if item else line.item_code
        if line.subitems:
            name += " c/ " + ", ".join(core.subitem_names(cfg, line.subitems))
        summary.append("- " + name)
    if len(order.lines) > visible_summary:
        summary.append("... y %d mas" % (len(order.lines) - visible_summary))

    types = [tipo["nombre"] for tipo in cfg["tipos_venta"]]
    selected = 0
    if order.tipo in types:
        selected = types.index(order.tipo)
    print_on = True

    box_width = min(64, max(40, win.getmaxyx()[1] - 6))
    box_height = len(summary) + len(types) + 12
    top, left, box_height, box_width = _modal_size(win, box_width, box_height)
    title = "GUARDAR CAMBIOS" if order.is_editing() else "CONFIRMAR PEDIDO"

    while True:
        win.erase()
        _draw_box(win, top, left, box_height, box_width, title)
        row = top + 2
        _put(win, row, left + 2, "RESUMEN", curses.A_BOLD)
        row += 1
        for text in summary:
            _put(win, row, left + 2, text, 0, box_width - 4)
            row += 1
        row += 1
        _put(win, row, left + 2, "TIPO DE VENTA", curses.A_BOLD)
        row += 1
        for index, name in enumerate(types):
            attr = curses.A_REVERSE if index == selected else 0
            marker = "(x)" if index == selected else "( )"
            _put(win, row, left + 3, "%s %s" % (marker, name), attr, box_width - 5)
            row += 1
        row += 1
        print_text = "Imprimir ticket: %s  (tecla I)" % ("SI" if print_on else "NO")
        _put(win, row, left + 2, print_text, curses.A_BOLD, box_width - 4)
        row += 1
        total_label = "TOTAL MANUAL" if order.total_override is not None else "TOTAL"
        total_text = total_label + " " + core.format_money(order.total(cfg))
        _put(win, row, left + 2, " " * max(0, box_width - 4 - len(total_text)) + total_text,
             curses.A_BOLD, box_width - 4)
        _put(win, top + box_height - 2, left + 2,
             "Flechas tipo. I imprimir. Enter confirma. Esc cancela.",
             curses.A_DIM, box_width - 4)
        win.refresh()
        key = win.getch()
        if key == curses.KEY_UP:
            selected = (selected - 1) % len(types)
        elif key == curses.KEY_DOWN:
            selected = (selected + 1) % len(types)
        elif key in (ord("i"), ord("I")):
            print_on = not print_on
        elif key in (10, 13, curses.KEY_ENTER):
            return types[selected], print_on
        elif key in (27,):
            return None
        elif key == curses.KEY_RESIZE:
            top, left, box_height, box_width = _modal_size(win, box_width, box_height)


# --- acciones -------------------------------------------------------------

def add_item_flow(win, app, item):
    quantity = ask_quantity(win)
    if quantity is None:
        return
    cfg = app.cfg
    if not item.get("subitems"):
        for _ in range(quantity):
            app.order.add(item["codigo"], [])
        app.status = "Agregado: %s x%d" % (item["nombre"], quantity)
        return

    previous = []
    added = 0
    for unit in range(1, quantity + 1):
        suffix = "Unidad %d de %d" % (unit, quantity) if quantity > 1 else None
        subitems = choose_subitems(
            win,
            cfg,
            item,
            preselect=previous if unit > 1 else [],
            suffix=suffix,
        )
        if subitems is None:
            if added:
                app.status = "Se agregaron %d unidad(es) de %s." % (added, item["nombre"])
            return
        app.order.add(item["codigo"], subitems)
        added += 1
        previous = list(subitems)
    app.status = "Agregado: %s x%d" % (item["nombre"], quantity)


def edit_subitems_flow(win, app, item):
    if not item.get("subitems"):
        show_message(win, "SIN SUBITEMS", ["%s no admite subitems." % item["nombre"]])
        return
    indexes = app.order.line_indexes(item["codigo"])
    if not indexes:
        show_message(win, "SIN UNIDADES", ["No hay unidades de %s en el pedido." % item["nombre"]])
        return
    if len(indexes) == 1:
        line_index = indexes[0]
    else:
        line_index = choose_unit(win, app.cfg, app.order, item, indexes)
        if line_index is None:
            return
    line = app.order.lines[line_index]
    suffix = None
    if len(indexes) > 1:
        suffix = "Unidad %d de %d" % (indexes.index(line_index) + 1, len(indexes))
    subitems = choose_subitems(win, app.cfg, item, preselect=line.subitems, suffix=suffix)
    if subitems is None:
        return
    if not subitems and line.subitems:
        if not ask_yes_no(
            win,
            "Quitar los subitems de esta unidad de %s?" % item["nombre"],
            default=False,
        ):
            return
    line.subitems = subitems
    app.status = "Subitems actualizados para %s." % item["nombre"]


def print_flow(win, app, ticket_text):
    while True:
        try:
            message = core.print_ticket(
                ticket_text,
                app.cfg,
                dry_run=app.dry_run,
                base_dir=app.base_dir,
            )
            app.status = message
            return True
        except core.PrintError as exc:
            retry = ask_yes_no(
                win,
                "No se pudo imprimir:\n%s\n\nLa venta ya esta guardada. Reintentar?"
                % core.to_text(exc),
                default=False,
            )
            if not retry:
                app.status = "Venta guardada sin imprimir."
                return False


def confirm_flow(win, app):
    if not app.order.lines:
        show_message(win, "PEDIDO VACIO", ["Elija al menos un item antes de confirmar."])
        return
    result = confirm_dialog(win, app.cfg, app.order)
    if result is None:
        return
    sale_type, should_print = result

    order = app.order
    order.tipo = sale_type
    fecha = order.fecha or time.strftime("%Y-%m-%d %H:%M:%S")
    editing = order.is_editing()
    try:
        ticket = core.build_ticket(order, app.cfg)
        fields = core.make_fields(order, app.cfg, fecha)
        if editing:
            core.replace_row(app.db, order.source_row, fields)
        else:
            core.append_fields(app.db, fields)
    except core.LfdmError as exc:
        show_message(win, "NO SE GUARDO", [core.to_text(exc)])
        return

    app.reset_order()
    app.status = "Cambios guardados." if editing else "Pedido guardado."
    if should_print:
        print_flow(win, app, ticket)


def modify_total_flow(win, app):
    current = app.order.total(app.cfg)
    initial = str(app.order.total_override) if app.order.total_override is not None else str(current)
    raw = ask_digits(
        win,
        "MODIFICAR MONTO",
        "Total en pesos (vacio = recalcular): ",
        initial=initial,
        max_len=9,
        replace_on_type=True,
    )
    if raw is None:
        return
    if raw.strip() == "":
        app.order.total_override = None
        app.status = "Total recalculado: %s" % core.format_money(app.order.total(app.cfg))
        return
    try:
        value = int(raw)
    except ValueError:
        show_message(win, "MONTO INVALIDO", ["Ingrese un numero entero en pesos."])
        return
    if value < 0:
        show_message(win, "MONTO INVALIDO", ["El total no puede ser negativo."])
        return
    if value > 999999999:
        show_message(win, "MONTO INVALIDO", ["El total es demasiado grande."])
        return
    app.order.total_override = value
    app.status = "Total manual: %s" % core.format_money(value)


def delete_last_flow(win, app):
    fields = core.read_field_rows(app.db)
    if not fields:
        show_message(win, "SIN PEDIDOS", ["No hay pedidos guardados."])
        return
    last_index = len(fields) - 1
    last = fields[-1]
    question = "Borrar el ultimo pedido?\n%s\n%s" % (last[0], last[2][:50])
    if not ask_yes_no(win, question, default=False):
        return
    try:
        core.delete_last(app.db)
    except core.LfdmError as exc:
        show_message(win, "NO SE BORRO", [core.to_text(exc)])
        return
    if app.order.source_row is not None:
        if app.order.source_row == last_index:
            app.reset_order()
        elif app.order.source_row > last_index:
            app.order.source_row -= 1
    app.status = "Ultimo pedido borrado."


def edit_last_flow(win, app):
    if (app.order.units() or app.order.is_editing()) and not ask_yes_no(
        win,
        "Se descartara el pedido actual. Continuar?",
        default=False,
    ):
        return
    fields = core.read_field_rows(app.db)
    if not fields:
        show_message(win, "SIN PEDIDOS", ["No hay pedidos guardados."])
        return
    app.order = core.order_from_fields(fields[-1], app.cfg, len(fields) - 1)
    app.order.total_override = core.parse_money(fields[-1][4])
    app.focus = "items"
    if app.order.lines:
        app.cursor = entry_for_item(app.cfg, app.order.lines[0].item_code)
    app.status = "Editando el ultimo pedido. Esc descarta los cambios."


def _draw_list(win, fields, cursor, offset, app, message=""):
    height, width = win.getmaxyx()
    win.erase()
    title = "PEDIDOS - %d registros" % len(fields)
    if app.order.is_editing():
        title += "  (editando fila %d)" % (app.order.source_row + 1)
    _center(win, 0, title, curses.A_BOLD)
    _put(win, 1, 0, "-" * width)
    header = "%s %-6s %10s  %s" % ("FECHA".ljust(19), "TIPO", "TOTAL", "DETALLE")
    _put(win, 2, 1, header[:width - 2], curses.A_BOLD, width - 2)

    window = min(10, max(1, len(fields)))
    if cursor < offset:
        offset = cursor
    if cursor >= offset + window:
        offset = cursor - window + 1
    max_offset = max(0, len(fields) - window)
    if offset > max_offset:
        offset = max_offset

    for row in range(window):
        index = offset + row
        if index >= len(fields):
            break
        values = fields[index]
        tipo = values[3][:6]
        try:
            total = core.format_money(core.parse_money(values[4]))
        except core.LfdmError:
            total = "$0"
        detail_width = max(1, width - 44)
        text = "%s %-6s %10s  %s" % (
            values[0][:19],
            tipo,
            total[:10],
            values[2][:detail_width],
        )
        marker = "*" if app.order.source_row == index else " "
        line = marker + text
        attr = curses.A_REVERSE if index == cursor else 0
        _put(win, 3 + row, 0, line[:width], attr, width)

    if message:
        _put(win, height - 3, 1, message[:width - 2], 0, width - 2)
    _put(win, height - 2, 1,
         "Enter editar. Supr borrar. Flechas mover. Esc volver.", curses.A_DIM, width - 2)
    _put(win, height - 1, 1,
         "Mostrando %d-%d de %d" % (offset + 1, min(len(fields), offset + window), len(fields)),
         curses.A_DIM, width - 2)
    win.refresh()
    return offset


def view_list_flow(win, app):
    fields = core.read_field_rows(app.db)
    if not fields:
        show_message(win, "SIN PEDIDOS", ["No hay pedidos guardados."])
        return
    cursor = len(fields) - 1
    offset = max(0, len(fields) - 10)
    message = ""

    while True:
        offset = _draw_list(win, fields, cursor, offset, app, message)
        key = win.getch()
        message = ""
        if key == curses.KEY_UP:
            cursor = max(0, cursor - 1)
        elif key == curses.KEY_DOWN:
            cursor = min(len(fields) - 1, cursor + 1)
        elif key == curses.KEY_PPAGE:
            cursor = max(0, cursor - 10)
        elif key == curses.KEY_NPAGE:
            cursor = min(len(fields) - 1, cursor + 10)
        elif key in (10, 13, curses.KEY_ENTER):
            if (app.order.units() or app.order.is_editing()) and not ask_yes_no(
                win,
                "Se descartara el pedido actual. Editar el seleccionado?",
                default=False,
            ):
                continue
            try:
                app.order = core.order_from_fields(fields[cursor], app.cfg, cursor)
                app.order.total_override = core.parse_money(fields[cursor][4])
            except core.LfdmError as exc:
                show_message(win, "NO SE PUEDE EDITAR", [core.to_text(exc)])
                continue
            app.focus = "items"
            if app.order.lines:
                app.cursor = entry_for_item(app.cfg, app.order.lines[0].item_code)
            app.status = "Editando pedido de %s. Esc descarta los cambios." % fields[cursor][0]
            return
        elif key in (curses.KEY_BACKSPACE, 127, 8, curses.KEY_DC):
            question = "Borrar este pedido?\n%s\n%s" % (fields[cursor][0], fields[cursor][2][:50])
            if not ask_yes_no(win, question, default=False):
                continue
            try:
                core.delete_row(app.db, cursor)
            except core.LfdmError as exc:
                show_message(win, "NO SE BORRO", [core.to_text(exc)])
                continue
            if app.order.source_row is not None:
                if app.order.source_row == cursor:
                    app.reset_order()
                elif app.order.source_row > cursor:
                    app.order.source_row -= 1
            fields = core.read_field_rows(app.db)
            if not fields:
                app.status = "Pedido borrado. No quedan registros."
                return
            cursor = min(cursor, len(fields) - 1)
            message = "Pedido borrado."
        elif key in (27, ord("q"), ord("Q")):
            return
        elif key == curses.KEY_RESIZE:
            continue


# --- linea de comandos ----------------------------------------------------

def write_stdout(text):
    data = core.to_text(text).encode("utf-8")
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(data)
        buffer.flush()
    else:
        sys.stdout.write(data)
        sys.stdout.flush()


def write_stderr(text):
    data = core.to_text(text).encode("utf-8")
    buffer = getattr(sys.stderr, "buffer", None)
    if buffer is not None:
        buffer.write(data)
        buffer.flush()
    else:
        sys.stderr.write(data)
        sys.stderr.flush()


def demo_ticket(cfg):
    order = core.Order(cfg["tipo_default"])
    for item in cfg["items"]:
        if item["subitems"]:
            order.add(item["codigo"], item["subitems"][:2])
            break
    for item in cfg["items"]:
        if not item["subitems"]:
            order.add(item["codigo"], [])
            break
    if not order.lines:
        order.add(cfg["items"][0]["codigo"], [])
    return core.build_ticket(order, cfg)


def print_check(cfg):
    lines = []
    lines.append("Config OK: %s" % cfg["negocio"])
    lines.append("Ticket: %d columnas" % cfg["ancho_ticket"])
    lines.append("Items: %d | Subitems: %d | Tipos de venta: %d | Por defecto: %s" % (
        len(cfg["items"]),
        len(cfg["subitems"]),
        len(cfg["tipos_venta"]),
        cfg["tipo_default"],
    ))
    zero = [item for item in cfg["items"] if item["monto"] == 0]
    if zero:
        lines.append("Aviso: %d item(s) tienen monto 0. Edite config.json." % len(zero))
    for group_name, items in cfg["menu"]:
        lines.append("")
        lines.append(group_name)
        for item in items:
            lines.append("  %s  %-24s %s" % (
                item["codigo"],
                item["nombre"],
                core.format_money(item["monto"]),
            ))
    write_stdout("\n".join(lines) + "\n")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="lfdm",
        description="Sistema LFDM: selector de pedidos e impresion de comandas.",
    )
    parser.add_argument("--config", default=core.DEFAULT_CONFIG, help="ruta de config.json")
    parser.add_argument("--db", default=core.DEFAULT_DB, help="ruta de ventas.csv")
    parser.add_argument("--check", action="store_true", help="validar config.json y salir")
    parser.add_argument("--dry-run", action="store_true",
                        help="no imprimir: guardar el ticket en ticket-ultimo.txt")
    parser.add_argument("--demo-ticket", action="store_true",
                        help="imprimir un ticket de ejemplo en pantalla y salir")
    parser.add_argument("--version", action="version", version="lfdm " + VERSION)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        cfg = core.load_config(args.config)
    except core.ConfigError as exc:
        write_stderr("lfdm: " + core.to_text(exc) + "\n")
        return 1

    if args.check:
        print_check(cfg)
        return 0
    if args.demo_ticket:
        write_stdout(demo_ticket(cfg))
        return 0

    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    try:
        return run_tui(cfg, args.db, args.dry_run, core.BASE_DIR)
    except core.LfdmError as exc:
        write_stderr("lfdm: " + core.to_text(exc) + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
