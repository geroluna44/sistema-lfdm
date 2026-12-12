#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Pruebas del nucleo de LFDM. Corren con Python 2.7 y 3.x:
    python test_lfdm.py
"""
from __future__ import print_function

import os
import shutil
import tempfile
import unittest

import lfdm_core as core


def make_raw_config():
    return {
        "negocio": "La Fuente de Milanesas",
        "ancho_ticket": 32,
        "items": [
            {"codigo": "01", "nombre": "Fuente suprema", "monto": 8500,
             "subitems": ["01", "02"], "propiedades": ["tiene_subitem"]},
            {"codigo": "02", "nombre": "Fuente peceto", "monto": 8000,
             "subitems": ["01", "02"]},
            {"codigo": "03", "nombre": "XL suprema", "monto": 7000},
        ],
        "subitems": [
            {"codigo": "01", "nombre": "Papas fritas"},
            {"codigo": "02", "nombre": "Ensalada"},
        ],
        "grupos": [
            {"nombre": "Fuentes", "items": ["01", "02"]},
            {"nombre": "Sandwichs", "items": ["03"]},
        ],
        "tipos_venta": [
            {"codigo": "01", "nombre": "envio"},
            {"codigo": "02", "nombre": "retiro", "por_defecto": True},
            {"codigo": "03", "nombre": "peya"},
        ],
    }


class ConfigTests(unittest.TestCase):
    def test_valid_config(self):
        cfg = core.validate_config(make_raw_config())
        self.assertEqual(cfg["negocio"], "La Fuente de Milanesas")
        self.assertEqual(cfg["tipo_default"], "retiro")
        self.assertEqual(len(cfg["items"]), 3)
        self.assertEqual(cfg["items_by_code"]["02"]["grupo"], "Fuentes")
        self.assertIn("tiene_subitem", cfg["items_by_code"]["02"]["propiedades"])

    def test_ungrouped_items_go_to_otros(self):
        raw = make_raw_config()
        raw["grupos"] = [{"nombre": "Fuentes", "items": ["01"]}]
        cfg = core.validate_config(raw)
        self.assertEqual(cfg["items_by_code"]["03"]["grupo"], "Otros")
        self.assertEqual(cfg["menu"][-1][0], "Otros")

    def test_bad_item_code(self):
        raw = make_raw_config()
        raw["items"][0]["codigo"] = "1"
        with self.assertRaises(core.ConfigError):
            core.validate_config(raw)

    def test_duplicate_item_code(self):
        raw = make_raw_config()
        raw["items"][1]["codigo"] = "01"
        with self.assertRaises(core.ConfigError):
            core.validate_config(raw)

    def test_negative_amount(self):
        raw = make_raw_config()
        raw["items"][0]["monto"] = -1
        with self.assertRaises(core.ConfigError):
            core.validate_config(raw)

    def test_unknown_subitem(self):
        raw = make_raw_config()
        raw["items"][0]["subitems"] = ["99"]
        with self.assertRaises(core.ConfigError):
            core.validate_config(raw)

    def test_item_in_two_groups(self):
        raw = make_raw_config()
        raw["grupos"][1]["items"].append("01")
        with self.assertRaises(core.ConfigError):
            core.validate_config(raw)

    def test_missing_default_type(self):
        raw = make_raw_config()
        for tipo in raw["tipos_venta"]:
            tipo.pop("por_defecto", None)
        with self.assertRaises(core.ConfigError):
            core.validate_config(raw)

    def test_two_default_types(self):
        raw = make_raw_config()
        raw["tipos_venta"][0]["por_defecto"] = True
        with self.assertRaises(core.ConfigError):
            core.validate_config(raw)

    def test_shipped_config_is_valid(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
        cfg = core.load_config(path)
        self.assertEqual(len(cfg["items"]), 15)
        self.assertEqual(cfg["tipo_default"], "retiro")
        self.assertEqual(cfg["ancho_ticket"], 32)


class MoneyTests(unittest.TestCase):
    def test_format_money(self):
        self.assertEqual(core.format_money(0), "$0")
        self.assertEqual(core.format_money(8500), "$8.500")
        self.assertEqual(core.format_money(1234567), "$1.234.567")

    def test_parse_money(self):
        self.assertEqual(core.parse_money("$17.000"), 17000)
        self.assertEqual(core.parse_money("17000"), 17000)
        self.assertEqual(core.parse_money(""), 0)
        with self.assertRaises(core.DataError):
            core.parse_money("17.000,50")


class OrderTests(unittest.TestCase):
    def setUp(self):
        self.cfg = core.validate_config(make_raw_config())

    def test_codes_and_detail(self):
        order = core.Order("retiro")
        order.add("01", ["01", "02"])
        order.add("01", ["02"])
        order.add("03", [])
        self.assertEqual(core.order_codes(order, self.cfg), "01:01,02;01:02;03")
        self.assertEqual(
            core.order_detail(order, self.cfg),
            "Fuente suprema c/ Papas fritas, Ensalada; Fuente suprema c/ Ensalada; XL suprema",
        )

    def test_missing_subitem_is_marked(self):
        order = core.Order("retiro")
        order.add("01", [])
        self.assertEqual(core.order_codes(order, self.cfg), "01:?")
        self.assertIn("sin subitem", core.order_detail(order, self.cfg))

    def test_total_and_override(self):
        order = core.Order("retiro")
        order.add("01", [])
        order.add("03", [])
        order.add("03", [])
        self.assertEqual(order.total(self.cfg), 8500 + 7000 + 7000)
        order.total_override = 20000
        self.assertEqual(order.total(self.cfg), 20000)

    def test_parse_codes_with_quantity(self):
        lines = core.parse_order_codes("01x2:01;03", self.cfg)
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0].item_code, "01")
        self.assertEqual(lines[0].subitems, ["01"])
        self.assertEqual(lines[1].item_code, "01")
        self.assertEqual(lines[2].item_code, "03")

    def test_parse_codes_unknown(self):
        with self.assertRaises(core.DataError):
            core.parse_order_codes("99", self.cfg)
        with self.assertRaises(core.DataError):
            core.parse_order_codes("01:99", self.cfg)

    def test_count_and_remove(self):
        order = core.Order("retiro")
        order.add("01", ["01"])
        order.add("01", ["02"])
        order.add("03", [])
        self.assertEqual(order.count("01"), 2)
        self.assertTrue(order.remove_last("01"))
        self.assertEqual(order.count("01"), 1)
        self.assertFalse(order.remove_last("02"))


class TicketTests(unittest.TestCase):
    def setUp(self):
        self.cfg = core.validate_config(make_raw_config())
        self.order = core.Order("retiro")
        self.order.add("01", ["01", "02"])
        self.order.add("03", [])
        self.order.total_override = 17000

    def test_ticket_width(self):
        ticket = core.build_ticket(self.order, self.cfg, hora="20:15")
        for line in ticket.splitlines():
            self.assertLessEqual(len(line), 32, repr(line))
        self.assertIn("TOTAL $17.000", ticket)
        self.assertIn("20:15", ticket)
        self.assertIn("ACLARACIONES", ticket)
        self.assertIn("c/ Papas", ticket)
        self.assertIn("fritas, Ensalada", ticket)
        self.assertEqual(len(ticket.splitlines()[0]), 32)

    def test_long_item_wraps(self):
        cfg = core.validate_config(make_raw_config())
        cfg["items_by_code"]["03"]["nombre"] = "Sandwich de milanesa con todo y huevo frito"
        order = core.Order("retiro")
        order.add("03", [])
        ticket = core.build_ticket(order, cfg)
        for line in ticket.splitlines():
            self.assertLessEqual(len(line), 32, repr(line))


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="lfdm-test-")
        self.path = os.path.join(self.dir, "ventas.csv")
        self.cfg = core.validate_config(make_raw_config())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def fields(self, name="Fuente; suprema \"especial\""):
        order = core.Order("retiro")
        order.add("01", ["01"])
        order.total_override = 12345
        return [
            "2026-11-03 20:15:00",
            "01:01",
            name,
            "retiro",
            "12345",
        ]

    def test_append_and_read_quoted(self):
        fields = self.fields()
        core.append_fields(self.path, fields)
        core.append_fields(self.path, self.fields("Otra venta"))
        rows = core.read_rows(self.path)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].detalle, fields[2])
        self.assertEqual(rows[0].total, 12345)
        self.assertEqual(rows[1].detalle, "Otra venta")

    def test_append_fixes_missing_newline(self):
        with open(self.path, "wb") as handle:
            handle.write(b"2026-11-03 20:15:00;01;Uno;retiro;100")
        core.append_fields(self.path, self.fields("Dos"))
        rows = core.read_rows(self.path)
        self.assertEqual(len(rows), 2)

    def test_replace_makes_backup(self):
        core.append_fields(self.path, self.fields("Uno"))
        core.append_fields(self.path, self.fields("Dos"))
        core.replace_row(self.path, 0, self.fields("Cambiado"))
        rows = core.read_rows(self.path)
        self.assertEqual(rows[0].detalle, "Cambiado")
        self.assertTrue(os.path.exists(self.path + ".bak"))

    def test_delete_row_and_last(self):
        core.append_fields(self.path, self.fields("Uno"))
        core.append_fields(self.path, self.fields("Dos"))
        core.append_fields(self.path, self.fields("Tres"))
        core.delete_row(self.path, 1)
        rows = core.read_rows(self.path)
        self.assertEqual([r.detalle for r in rows], ["Uno", "Tres"])
        core.delete_last(self.path)
        rows = core.read_rows(self.path)
        self.assertEqual([r.detalle for r in rows], ["Uno"])

    def test_bad_row_reports_line(self):
        with open(self.path, "w") as handle:
            handle.write("solo;tres;columnas\n")
        with self.assertRaises(core.DataError):
            core.read_rows(self.path)

    def test_order_roundtrip(self):
        order = core.Order("peya")
        order.add("01", ["02"])
        order.add("03", [])
        fields = core.make_fields(order, self.cfg, "2026-11-03 20:15:00")
        core.append_fields(self.path, fields)
        loaded = core.order_from_fields(core.read_field_rows(self.path)[0], self.cfg, 0)
        self.assertEqual(core.order_codes(loaded, self.cfg), "01:02;03")
        self.assertEqual(loaded.tipo, "peya")
        self.assertEqual(loaded.source_row, 0)
        self.assertEqual(loaded.total(self.cfg), 8500 + 7000)


class PrintTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="lfdm-print-")
        self.cfg = core.validate_config(make_raw_config())
        self.order = core.Order("retiro")
        self.order.add("01", ["01"])
        self.order.total_override = 9000

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_dry_run_writes_ticket(self):
        text = core.build_ticket(self.order, self.cfg, hora="21:30")
        path = os.path.join(self.dir, "ticket.txt")
        message = core.print_ticket(text, self.cfg, dry_run=True, dry_run_path=path)
        self.assertIn("ticket.txt", message)
        with open(path, "r") as handle:
            content = handle.read()
        self.assertIn("TOTAL $9.000", content)
        self.assertIn("21:30", content)

    def test_calls_poslfdm_with_32_columns(self):
        script = os.path.join(self.dir, "poslfdm.py")
        args_path = os.path.join(self.dir, "args.txt")
        with open(script, "w") as handle:
            handle.write(
                "import sys\n"
                "open(%r, 'w').write(' '.join(sys.argv[1:]))\n" % args_path
            )
        text = core.build_ticket(self.order, self.cfg, hora="21:30")
        message = core.print_ticket(text, self.cfg, base_dir=self.dir)
        self.assertIn("impreso", message)
        with open(args_path, "r") as handle:
            args = handle.read()
        self.assertIn("--cols 32", args)
        self.assertIn("--cp 850", args)
        self.assertIn("-f", args)

    def test_reports_printer_failure(self):
        script = os.path.join(self.dir, "poslfdm.py")
        with open(script, "w") as handle:
            handle.write("import sys\nsys.stderr.write('sin impresora\\n')\nsys.exit(2)\n")
        text = core.build_ticket(self.order, self.cfg)
        with self.assertRaises(core.PrintError) as ctx:
            core.print_ticket(text, self.cfg, base_dir=self.dir)
        self.assertIn("sin impresora", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
