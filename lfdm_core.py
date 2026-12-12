#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Logica central del Sistema LFDM.

Sin dependencias externas. Compatible con Python 2.7 y Python 3.4+.
La interfaz TUI vive en lfdm.py; este modulo se puede probar sin curses.
"""
from __future__ import print_function

import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time

VERSION = "1.0"

PY2 = sys.version_info[0] == 2
if PY2:
    text_type = unicode  # noqa: F821
    integer_types = (int, long)  # noqa: F821
else:
    text_type = str
    integer_types = (int,)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(BASE_DIR, "config.json")
DEFAULT_DB = os.path.join(BASE_DIR, "ventas.csv")
DEFAULT_WIDTH = 32
CSV_DELIM = ";"
ITEM_SEP = ";"
CSV_COLUMNS = 5

CODE_RE = re.compile(r"^\d{2}$")
ITEM_CODE_RE = re.compile(r"^(\d{2})(?:x(\d{1,2}))?$")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class LfdmError(Exception):
    """Error controlado del sistema."""


class ConfigError(LfdmError):
    """config.json invalido o ilegible."""


class DataError(LfdmError):
    """ventas.csv invalido o ilegible."""


class PrintError(LfdmError):
    """Fallo al generar o enviar el ticket."""


# --- utilidades de texto y dinero -----------------------------------------

def to_text(value):
    if isinstance(value, text_type):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return text_type(value)


def clean_name(value, field):
    if not isinstance(value, (text_type, bytes)):
        raise ConfigError("%s debe ser texto." % field)
    text = to_text(value).strip()
    if not text:
        raise ConfigError("%s no puede estar vacio." % field)
    if CONTROL_RE.search(text):
        raise ConfigError("%s no puede contener saltos de linea ni controles." % field)
    return text


def format_money(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 0
    sign = "-" if number < 0 else ""
    digits = str(abs(number))
    groups = []
    while len(digits) > 3:
        groups.insert(0, digits[-3:])
        digits = digits[:-3]
    groups.insert(0, digits)
    return sign + "$" + ".".join(groups)


def parse_money(value):
    if value is None:
        return 0
    if isinstance(value, integer_types) and not isinstance(value, bool):
        return int(value)
    text = to_text(value).strip()
    if not text:
        return 0
    text = text.replace("$", "").replace(".", "").replace(" ", "")
    if not re.match(r"^\d+$", text):
        raise DataError("Monto invalido: %r" % value)
    return int(text)


# --- configuracion ---------------------------------------------------------

def load_config(path):
    try:
        with io.open(path, "r", encoding="utf-8-sig") as handle:
            raw = json.load(handle)
    except (IOError, OSError) as exc:
        raise ConfigError("No se puede leer %s: %s" % (path, exc))
    except ValueError as exc:
        raise ConfigError("JSON invalido en %s: %s" % (path, exc))
    return validate_config(raw)


def validate_config(raw):
    if not isinstance(raw, dict):
        raise ConfigError("El config.json debe ser un objeto JSON.")

    negocio = clean_name(raw.get("negocio", ""), "negocio")

    width = raw.get("ancho_ticket", DEFAULT_WIDTH)
    if isinstance(width, bool) or not isinstance(width, integer_types):
        raise ConfigError("ancho_ticket debe ser un numero entero.")
    if width < 20 or width > 48:
        raise ConfigError("ancho_ticket debe estar entre 20 y 48.")

    items_raw = raw.get("items")
    if not isinstance(items_raw, list) or not items_raw:
        raise ConfigError("items debe ser una lista con al menos un item.")

    items = []
    items_by_code = {}
    for index, source in enumerate(items_raw):
        where = "items[%d]" % index
        if not isinstance(source, dict):
            raise ConfigError("%s debe ser un objeto." % where)

        code = source.get("codigo")
        if not isinstance(code, text_type) or not CODE_RE.match(code):
            raise ConfigError("%s.codigo debe ser texto de 2 digitos (ej: \"01\")." % where)
        if code in items_by_code:
            raise ConfigError("El codigo de item %s esta repetido." % code)

        name = clean_name(source.get("nombre", ""), where + ".nombre")

        amount = source.get("monto")
        if isinstance(amount, bool) or not isinstance(amount, integer_types):
            raise ConfigError("%s.monto debe ser un entero (pesos, sin decimales)." % where)
        if amount < 0:
            raise ConfigError("%s.monto no puede ser negativo." % where)

        subitems = source.get("subitems", [])
        if not isinstance(subitems, list):
            raise ConfigError("%s.subitems debe ser una lista." % where)
        clean_subitems = []
        for sub in subitems:
            if not isinstance(sub, text_type) or not CODE_RE.match(sub):
                raise ConfigError("%s.subitems contiene un codigo invalido: %r" % (where, sub))
            if sub not in clean_subitems:
                clean_subitems.append(sub)

        propiedades = source.get("propiedades", [])
        if not isinstance(propiedades, list):
            raise ConfigError("%s.propiedades debe ser una lista." % where)
        for prop in propiedades:
            if prop != "tiene_subitem":
                raise ConfigError("%s.propiedades: propiedad desconocida %r." % (where, prop))

        item = {
            "codigo": code,
            "nombre": name,
            "monto": int(amount),
            "subitems": clean_subitems,
            "propiedades": list(propiedades),
            "grupo": None,
        }
        items.append(item)
        items_by_code[code] = item

    subitems_raw = raw.get("subitems", [])
    if not isinstance(subitems_raw, list):
        raise ConfigError("subitems debe ser una lista.")
    subitems = []
    subitems_by_code = {}
    for index, source in enumerate(subitems_raw):
        where = "subitems[%d]" % index
        if not isinstance(source, dict):
            raise ConfigError("%s debe ser un objeto." % where)
        code = source.get("codigo")
        if not isinstance(code, text_type) or not CODE_RE.match(code):
            raise ConfigError("%s.codigo debe ser texto de 2 digitos." % where)
        if code in subitems_by_code:
            raise ConfigError("El codigo de subitem %s esta repetido." % code)
        name = clean_name(source.get("nombre", ""), where + ".nombre")
        sub = {"codigo": code, "nombre": name}
        subitems.append(sub)
        subitems_by_code[code] = sub

    for item in items:
        for sub in item["subitems"]:
            if sub not in subitems_by_code:
                raise ConfigError(
                    "El item %s referencia el subitem %s, que no existe."
                    % (item["codigo"], sub)
                )
        if item["subitems"] and "tiene_subitem" not in item["propiedades"]:
            item["propiedades"].append("tiene_subitem")
        if "tiene_subitem" in item["propiedades"] and not item["subitems"]:
            raise ConfigError(
                "El item %s tiene la propiedad tiene_subitem pero no lista subitems."
                % item["codigo"]
            )

    groups_raw = raw.get("grupos", [])
    if not isinstance(groups_raw, list):
        raise ConfigError("grupos debe ser una lista.")
    groups = []
    group_names = []
    grouped = {}
    for index, source in enumerate(groups_raw):
        where = "grupos[%d]" % index
        if not isinstance(source, dict):
            raise ConfigError("%s debe ser un objeto." % where)
        name = clean_name(source.get("nombre", ""), where + ".nombre")
        if name in group_names:
            raise ConfigError("El grupo %r esta repetido." % name)
        codes = source.get("items", [])
        if not isinstance(codes, list):
            raise ConfigError("%s.items debe ser una lista." % where)
        clean_codes = []
        for code in codes:
            if not isinstance(code, text_type) or code not in items_by_code:
                raise ConfigError("%s.items referencia un item inexistente: %r" % (where, code))
            if code in grouped:
                raise ConfigError(
                    "El item %s esta en los grupos %r y %r; solo puede estar en uno."
                    % (code, grouped[code], name)
                )
            grouped[code] = name
            clean_codes.append(code)
        group_names.append(name)
        groups.append({"nombre": name, "items": clean_codes})

    ungrouped = [item["codigo"] for item in items if item["codigo"] not in grouped]
    if ungrouped:
        extra_name = "Otros"
        while extra_name in group_names:
            extra_name += " 2"
        groups.append({"nombre": extra_name, "items": ungrouped})

    for group in groups:
        for code in group["items"]:
            items_by_code[code]["grupo"] = group["nombre"]

    menu = []
    for group in groups:
        group_items = [items_by_code[code] for code in group["items"]]
        if group_items:
            menu.append((group["nombre"], group_items))

    types_raw = raw.get("tipos_venta")
    if not isinstance(types_raw, list) or not types_raw:
        raise ConfigError("tipos_venta debe ser una lista con al menos un tipo.")
    sale_types = []
    type_names = []
    type_codes = []
    default_name = None
    default_count = 0
    for index, source in enumerate(types_raw):
        where = "tipos_venta[%d]" % index
        if not isinstance(source, dict):
            raise ConfigError("%s debe ser un objeto." % where)
        code = source.get("codigo")
        if not isinstance(code, text_type) or not CODE_RE.match(code):
            raise ConfigError("%s.codigo debe ser texto de 2 digitos." % where)
        if code in type_codes:
            raise ConfigError("El codigo de tipo de venta %s esta repetido." % code)
        name = clean_name(source.get("nombre", ""), where + ".nombre")
        if name in type_names:
            raise ConfigError("El tipo de venta %r esta repetido." % name)
        is_default = bool(source.get("por_defecto", False))
        if is_default:
            default_count += 1
            default_name = name
        type_codes.append(code)
        type_names.append(name)
        sale_types.append({"codigo": code, "nombre": name, "por_defecto": is_default})

    if default_count == 0:
        raise ConfigError("Debe haber un tipo de venta con \"por_defecto\": true.")
    if default_count > 1:
        raise ConfigError("Solo puede haber un tipo de venta por defecto.")

    return {
        "negocio": negocio,
        "ancho_ticket": int(width),
        "items": items,
        "items_by_code": items_by_code,
        "subitems": subitems,
        "subitems_by_code": subitems_by_code,
        "grupos": groups,
        "menu": menu,
        "tipos_venta": sale_types,
        "tipos_by_name": type_names,
        "tipo_default": default_name,
    }


# --- pedido ---------------------------------------------------------------

class Line(object):
    """Una unidad pedida: codigo de item y subitems elegidos."""

    __slots__ = ("item_code", "subitems")

    def __init__(self, item_code, subitems=None):
        self.item_code = item_code
        self.subitems = list(subitems or [])

    def clone(self):
        return Line(self.item_code, self.subitems)


class Order(object):
    def __init__(self, tipo):
        self.lines = []
        self.tipo = tipo
        self.total_override = None
        self.fecha = None
        self.source_row = None

    def add(self, item_code, subitems=None):
        self.lines.append(Line(item_code, subitems))

    def count(self, item_code):
        total = 0
        for line in self.lines:
            if line.item_code == item_code:
                total += 1
        return total

    def line_indexes(self, item_code):
        return [i for i, line in enumerate(self.lines) if line.item_code == item_code]

    def remove_last(self, item_code):
        for index in range(len(self.lines) - 1, -1, -1):
            if self.lines[index].item_code == item_code:
                del self.lines[index]
                return True
        return False

    def total(self, cfg):
        if self.total_override is not None:
            return self.total_override
        total = 0
        for line in self.lines:
            item = cfg["items_by_code"].get(line.item_code)
            if item is not None:
                total += item["monto"]
        return total

    def is_editing(self):
        return self.source_row is not None

    def units(self):
        return len(self.lines)


def item_has_subitems(item):
    return bool(item.get("subitems"))


def subitem_names(cfg, codes):
    names = []
    for code in codes:
        sub = cfg["subitems_by_code"].get(code)
        names.append(sub["nombre"] if sub else code)
    return names


def order_codes(order, cfg):
    parts = []
    for line in order.lines:
        item = cfg["items_by_code"].get(line.item_code)
        code = line.item_code
        if line.subitems:
            code += ":" + ",".join(line.subitems)
        elif item is not None and item_has_subitems(item):
            code += ":?"
        parts.append(code)
    return ";".join(parts)


def order_detail(order, cfg):
    parts = []
    for line in order.lines:
        item = cfg["items_by_code"].get(line.item_code)
        name = item["nombre"] if item else line.item_code
        if line.subitems:
            name += " c/ " + ", ".join(subitem_names(cfg, line.subitems))
        elif item is not None and item_has_subitems(item):
            name += " (sin subitem)"
        parts.append(name)
    return "; ".join(parts)


def parse_order_codes(codes, cfg):
    if codes is None:
        return []
    codes = to_text(codes).strip()
    if not codes:
        return []

    lines = []
    for raw_part in codes.split(ITEM_SEP):
        part = raw_part.strip()
        if not part:
            continue
        if ":" in part:
            base, sub_part = part.split(":", 1)
        else:
            base, sub_part = part, None

        match = ITEM_CODE_RE.match(base.strip())
        if not match:
            raise DataError("Codigo de item invalido: %r" % base)
        code = match.group(1)
        quantity = int(match.group(2) or "1")
        if code not in cfg["items_by_code"]:
            raise DataError("Item desconocido en ventas.csv: %s" % code)
        if quantity < 1 or quantity > 99:
            raise DataError("Cantidad invalida para el item %s." % code)

        subitems = []
        if sub_part is not None and sub_part.strip() not in ("", "?"):
            for raw_sub in sub_part.split(","):
                sub = raw_sub.strip()
                if not sub:
                    continue
                if not CODE_RE.match(sub) or sub not in cfg["subitems_by_code"]:
                    raise DataError("Subitem desconocido en ventas.csv: %r" % sub)
                if sub not in subitems:
                    subitems.append(sub)

        for _ in range(quantity):
            lines.append(Line(code, subitems))
    return lines


def make_fields(order, cfg, fecha):
    return [
        fecha,
        order_codes(order, cfg),
        order_detail(order, cfg),
        order.tipo,
        str(order.total(cfg)),
    ]


def order_from_fields(fields, cfg, source_row=None):
    if len(fields) < 4:
        raise DataError("La fila no tiene las columnas minimas.")
    lines = parse_order_codes(fields[1], cfg)
    tipo = fields[3]
    if tipo not in cfg["tipos_by_name"]:
        tipo = cfg["tipo_default"]
    order = Order(tipo)
    order.lines = lines
    order.fecha = fields[0]
    order.source_row = source_row
    return order


# --- almacenamiento CSV ---------------------------------------------------

class Row(object):
    __slots__ = ("fields", "fecha", "codigos", "detalle", "tipo", "total")

    def __init__(self, fields):
        self.fields = fields
        self.fecha = fields[0]
        self.codigos = fields[1]
        self.detalle = fields[2]
        self.tipo = fields[3]
        self.total = parse_money(fields[4])


def csv_escape(value):
    text = to_text(value)
    needs_quotes = (
        CSV_DELIM in text
        or '"' in text
        or "\n" in text
        or "\r" in text
        or text != text.strip()
    )
    if not needs_quotes:
        return text
    return '"' + text.replace('"', '""') + '"'


def csv_split(line):
    fields = []
    buffer = []
    in_quotes = False
    index = 0
    while index < len(line):
        char = line[index]
        if in_quotes:
            if char == '"':
                if index + 1 < len(line) and line[index + 1] == '"':
                    buffer.append('"')
                    index += 1
                else:
                    in_quotes = False
            else:
                buffer.append(char)
        else:
            if char == CSV_DELIM:
                fields.append("".join(buffer))
                buffer = []
            elif char == '"':
                in_quotes = True
            else:
                buffer.append(char)
        index += 1
    if in_quotes:
        raise DataError("Comillas sin cerrar en ventas.csv.")
    fields.append("".join(buffer))
    return fields


def format_field_row(fields):
    return CSV_DELIM.join(csv_escape(value) for value in fields)


def read_field_rows(path):
    if not os.path.exists(path):
        return []
    rows = []
    try:
        with io.open(path, "r", encoding="utf-8", newline="") as handle:
            for line_number, raw_line in enumerate(handle, 1):
                line = raw_line.rstrip("\r\n")
                if not line.strip():
                    continue
                fields = csv_split(line)
                if line_number == 1 and fields and fields[0].strip().lower() in (
                    "fecha", "fecha_hora", "fecha y hora",
                ):
                    continue
                if len(fields) == 4:
                    fields.append("0")
                if len(fields) != CSV_COLUMNS:
                    raise DataError(
                        "Linea %d de %s: se esperaban %d columnas y hay %d."
                        % (line_number, path, CSV_COLUMNS, len(fields))
                    )
                rows.append(fields)
    except (IOError, OSError) as exc:
        raise DataError("No se puede leer %s: %s" % (path, exc))
    return rows


def read_rows(path):
    return [Row(fields) for fields in read_field_rows(path)]


def backup_file(path):
    if not os.path.exists(path):
        return None
    backup = path + ".bak"
    try:
        shutil.copy2(path, backup)
    except (IOError, OSError) as exc:
        raise DataError("No se puede crear el backup %s: %s" % (backup, exc))
    return backup


def write_field_rows(path, rows):
    backup_file(path)
    tmp_path = path + ".tmp"
    try:
        with io.open(tmp_path, "w", encoding="utf-8", newline="\n") as handle:
            for fields in rows:
                handle.write(format_field_row(fields))
                handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if os.path.exists(path):
            try:
                mode = stat.S_IMODE(os.stat(path).st_mode)
                os.chmod(tmp_path, mode)
            except OSError:
                pass
        os.rename(tmp_path, path)
    except (IOError, OSError) as exc:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        raise DataError("No se puede escribir %s: %s" % (path, exc))
    return path


def _ensure_trailing_newline(path):
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    try:
        with open(path, "rb") as handle:
            handle.seek(-1, os.SEEK_END)
            return handle.read(1) != b"\n"
    except (IOError, OSError):
        return False


def append_fields(path, fields):
    needs_newline = _ensure_trailing_newline(path)
    try:
        with open(path, "ab") as handle:
            if needs_newline:
                handle.write(b"\n")
            handle.write((format_field_row(fields) + "\n").encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
    except (IOError, OSError) as exc:
        raise DataError("No se puede agregar la venta en %s: %s" % (path, exc))


def replace_row(path, index, fields):
    rows = read_field_rows(path)
    if index < 0 or index >= len(rows):
        raise DataError("La fila %d no existe en %s." % (index + 1, path))
    rows[index] = fields
    write_field_rows(path, rows)


def delete_row(path, index):
    rows = read_field_rows(path)
    if index < 0 or index >= len(rows):
        raise DataError("La fila %d no existe en %s." % (index + 1, path))
    del rows[index]
    write_field_rows(path, rows)


def delete_last(path):
    rows = read_field_rows(path)
    if not rows:
        raise DataError("No hay pedidos guardados.")
    del rows[-1]
    write_field_rows(path, rows)


# --- ticket ---------------------------------------------------------------

def _center_line(text, width):
    text = to_text(text)
    if len(text) > width:
        text = text[:width]
    left = (width - len(text)) // 2
    return " " * left + text + " " * (width - left - len(text))


def _right_line(text, width):
    text = to_text(text)
    if len(text) > width:
        return text[:width]
    return " " * (width - len(text)) + text


def _wrap_line(prefix, text, width):
    text = to_text(text)
    parts = textwrap.wrap(
        prefix + text,
        width=width,
        subsequent_indent=" " * len(prefix),
        break_long_words=True,
        break_on_hyphens=False,
    )
    return parts or [prefix.rstrip()]


def build_ticket(order, cfg, width=None, hora=None):
    if width is None:
        width = cfg.get("ancho_ticket", DEFAULT_WIDTH)
    width = int(width)
    separator = "-" * width
    indented = " " * 4 + "-" * (width - 4)

    lines = [
        separator,
        _center_line(cfg["negocio"], width),
        _center_line("COMANDA", width),
        indented,
        "",
    ]

    for line in order.lines:
        item = cfg["items_by_code"].get(line.item_code)
        name = item["nombre"] if item else line.item_code
        if line.subitems:
            name += " c/ " + ", ".join(subitem_names(cfg, line.subitems))
        elif item is not None and item_has_subitems(item):
            name += " (sin subitem)"
        lines.extend(_wrap_line("- ", name, width))

    lines.append("")
    lines.append(indented)
    lines.append(_center_line("ACLARACIONES", width))
    lines.extend([""] * 4)
    lines.append(indented)
    lines.append(_center_line("HORA", width))
    lines.append(_center_line(hora if hora is not None else time.strftime("%H:%M"), width))
    lines.append(separator)
    lines.append(_right_line("TOTAL " + format_money(order.total(cfg)), width))
    return "\n".join(lines) + "\n"


# --- impresion ------------------------------------------------------------

def _decode_output(value):
    if value is None:
        return ""
    if isinstance(value, text_type):
        return value
    return value.decode("utf-8", "replace")


def write_text_file(path, text):
    try:
        with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(to_text(text))
    except (IOError, OSError) as exc:
        raise PrintError("No se puede escribir %s: %s" % (path, exc))


def poslfdm_path(base_dir=None):
    return os.path.join(base_dir or BASE_DIR, "poslfdm.py")


def print_ticket(text, cfg, dry_run=False, dry_run_path=None, base_dir=None):
    """Manda el ticket a poslfdm.py. Devuelve un mensaje para la TUI."""
    width = cfg.get("ancho_ticket", DEFAULT_WIDTH)
    base = base_dir or BASE_DIR

    if dry_run:
        path = dry_run_path or os.path.join(base, "ticket-ultimo.txt")
        write_text_file(path, text)
        return "Ticket guardado en %s" % path

    printer_script = poslfdm_path(base)
    if not os.path.isfile(printer_script):
        raise PrintError("No se encontro poslfdm.py en %s" % base)

    handle, tmp_path = tempfile.mkstemp(prefix="lfdm-", suffix=".txt")
    os.close(handle)
    try:
        write_text_file(tmp_path, text)
        command = [
            sys.executable or "python",
            printer_script,
            "-f",
            tmp_path,
            "--cols",
            str(width),
            "--cp",
            "850",
        ]
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            out, err = process.communicate()
        except OSError as exc:
            raise PrintError("No se puede ejecutar poslfdm.py: " + to_text(exc))
        if process.returncode != 0:
            detail = _decode_output(err).strip() or _decode_output(out).strip()
            if not detail:
                detail = "poslfdm.py termino con codigo %d." % process.returncode
            raise PrintError(detail)
        return "Ticket impreso."
    finally:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass

