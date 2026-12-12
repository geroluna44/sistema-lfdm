#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
poslfdm - impresion de texto en impresoras termicas POS (ESC/POS, 58 mm).

Sin dependencias externas: solo biblioteca estandar.
Compatible con Python 2.7 y Python 3.4+ en sistemas de 32 bits.

Uso:
    poslfdm "Hola mundo"
    poslfdm -f ticket.txt
    cat ticket.txt | poslfdm
    poslfdm --align center --bold "TOTAL $1.234"
    poslfdm --feed 3 --cut
    poslfdm --drawer
    poslfdm --dry-run -o ticket.bin
    poslfdm --test

Codigos de salida:
    0  ok
    1  error de uso (texto vacio, codec desconocido, etc.)
    2  no hay dispositivo de impresora
    3  permiso denegado sobre el dispositivo
    4  error de escritura

Si el dispositivo no tiene Python instalado, alcanza con cualquiera de:
    Debian/Ubuntu:  sudo apt install python3-minimal
    Arch:           sudo pacman -S python
    O ejecutar:     python2 poslfdm.py / python poslfdm.py
"""
from __future__ import print_function

import argparse
import errno
import glob
import os
import struct
import sys
import textwrap

__version__ = "1.0"

# --- configuracion ---------------------------------------------------------

# Identificacion USB del mecanismo (POS58 Printer USB: MAG / STMicroelectronics)
USB_IDS = [("0493", "8760")]

ENV_DEV = "POSL_FDM_DEV"
DEFAULT_COLS = 32
DEFAULT_FEED = 3

ESC = b"\x1b"
GS = b"\x1d"

ALIGN = {"left": 0, "center": 1, "right": 2}

# Pagina de codigos ESC/POS (comando ESC t n) segun tabla Epson.
CP_PAGE = {
    437: 0,
    850: 2,
    852: 18,
    858: 19,
    860: 3,
    863: 4,
    865: 5,
    866: 17,
    1252: 16,
}

PY2 = sys.version_info[0] == 2
if PY2:
    text_type = unicode  # noqa: F821
    binary_type = str
else:
    text_type = str
    binary_type = bytes


def bchr(n):
    """Un byte como bytes/str, en Python 2 y 3."""
    return struct.pack("B", n)


def to_text(data):
    """Convierte bytes (o texto) a texto unicode."""
    if isinstance(data, text_type):
        return data
    if not isinstance(data, binary_type):
        data = str(data)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        enc = sys.getfilesystemencoding() or "utf-8"
        return data.decode(enc, "replace")


# --- entrada ---------------------------------------------------------------

def read_input(path):
    if path and path != "-":
        f = open(path, "rb")
        try:
            return to_text(f.read())
        finally:
            f.close()
    stream = getattr(sys.stdin, "buffer", sys.stdin)
    return to_text(stream.read())


def wrap_text(text, width):
    """Envuelve el texto a 'width' columnas, respetando lineas vacias."""
    lines = []
    for raw in text.replace("\t", "    ").splitlines():
        raw = raw.rstrip()
        if not raw:
            lines.append("")
            continue
        parts = textwrap.wrap(
            raw,
            width=width,
            break_long_words=True,
            break_on_hyphens=False,
        )
        lines.extend(parts or [""])
    while lines and not lines[-1]:
        lines.pop()
    return lines


# --- armado ESC/POS --------------------------------------------------------

def build_data(lines, args):
    page = CP_PAGE.get(args.cp, 0)
    encoding = "cp%d" % args.cp
    width = max(1, args.cols // 2) if args.double else args.cols

    chunks = [
        ESC + b"@",                      # inicializar
        ESC + b"t" + bchr(page),         # pagina de codigos
        ESC + b"a" + bchr(ALIGN[args.align]),
    ]
    if args.bold:
        chunks.append(ESC + b"E" + bchr(1))
    if args.underline:
        chunks.append(ESC + b"-" + bchr(1))
    if args.double:
        chunks.append(GS + b"!" + bchr(0x11))  # doble ancho y alto

    for line in lines:
        chunks.append(line.encode(encoding, "replace"))
        chunks.append(b"\n")

    if args.double:
        chunks.append(GS + b"!" + bchr(0))
    if args.underline:
        chunks.append(ESC + b"-" + bchr(0))
    if args.bold:
        chunks.append(ESC + b"E" + bchr(0))

    if args.feed:
        chunks.append(ESC + b"d" + bchr(args.feed))
    if args.drawer:
        chunks.append(ESC + b"p" + bchr(args.drawer_pin) + b"\x19\xfa")
    if args.cut:
        chunks.append(GS + b"V" + bchr(0))  # corte total

    return b"".join(chunks)


# --- dispositivo -----------------------------------------------------------

def list_devices():
    devs = []
    for pattern in ("/dev/usb/lp*", "/dev/lp*"):
        devs.extend(sorted(glob.glob(pattern)))
    return devs


def usb_ids(dev):
    """Devuelve (idVendor, idProduct) leyendo sysfs, o None."""
    base = "/sys/class/usbmisc/%s/device" % os.path.basename(dev)
    if not os.path.isdir(base):
        return None
    parent = os.path.join(os.path.realpath(base), os.pardir)

    def read(name):
        try:
            f = open(os.path.join(parent, name))
            try:
                return f.read().strip().lower()
            finally:
                f.close()
        except (IOError, OSError):
            return ""

    return read("idVendor"), read("idProduct")


def resolve_device(explicit):
    if explicit:
        return explicit
    env = os.environ.get(ENV_DEV)
    if env:
        return env
    devs = list_devices()
    for dev in devs:
        if usb_ids(dev) in USB_IDS:
            return dev
    if devs:
        return devs[0]
    return None


def write_bytes(path, data):
    fd = os.open(path, os.O_WRONLY)
    try:
        while data:
            written = os.write(fd, data)
            if written <= 0:
                raise IOError(errno.EIO, "escritura incompleta")
            data = data[written:]
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


# --- ticket de prueba ------------------------------------------------------

def test_ticket(args, dev):
    return "\n".join([
        "POSL FDM",
        "Prueba de impresion",
        "-" * args.cols,
        "Acentos: Nandu, pinguino, aeio",
        "Simbolos: 0123456789 $ # % &",
        "Dispositivo: %s" % (dev or "no detectado"),
        "Columnas: %d" % args.cols,
        "Pagina: CP%d" % args.cp,
        "-" * args.cols,
        "Fin de la prueba",
    ])


# --- main ------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="poslfdm",
        description="Imprime texto en una impresora termica POS (ESC/POS).",
    )
    parser.add_argument("text", nargs="?", help="texto a imprimir")
    parser.add_argument("-f", "--file", help="archivo de texto UTF-8 ('-' = stdin)")
    parser.add_argument("-o", "--output", help="archivo de salida para --dry-run")
    parser.add_argument("--dev", help="dispositivo (ej: /dev/usb/lp0)")
    parser.add_argument(
        "--cols", type=int, default=DEFAULT_COLS,
        help="columnas por linea (32 = 58 mm, 48 = 80 mm)",
    )
    parser.add_argument(
        "--cp", type=int, default=850, choices=sorted(CP_PAGE),
        help="pagina de codigos (850 = latin-1 con euro)",
    )
    parser.add_argument(
        "--align", choices=["left", "center", "right"], default="left",
    )
    parser.add_argument("--bold", action="store_true", help="negrita")
    parser.add_argument(
        "--double", action="store_true",
        help="doble ancho y alto (reduce las columnas a la mitad)",
    )
    parser.add_argument("--underline", action="store_true", help="subrayado")
    parser.add_argument(
        "--feed", type=int, default=DEFAULT_FEED,
        help="lineas de avance al final (0-255)",
    )
    parser.add_argument("--cut", action="store_true", help="cortar papel")
    parser.add_argument("--drawer", action="store_true", help="abrir cajon de dinero")
    parser.add_argument(
        "--drawer-pin", type=int, choices=[0, 1], default=0,
        help="pin del cajon (0 = pin 2, 1 = pin 5)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="no imprimir: volcar los bytes a --output o a stdout",
    )
    parser.add_argument("--test", action="store_true", help="ticket de autoprueba")
    parser.add_argument(
        "--version", action="version", version="poslfdm " + __version__,
    )
    args = parser.parse_args(argv)

    if args.cols < 1 or args.cols > 200:
        parser.error("--cols debe estar entre 1 y 200")
    if not 0 <= args.feed <= 255:
        parser.error("--feed debe estar entre 0 y 255")

    dev = None
    if args.test:
        dev = resolve_device(args.dev)
        text = test_ticket(args, dev)
        args.cut = True
    elif args.file:
        try:
            text = read_input(args.file)
        except (IOError, OSError) as exc:
            print("poslfdm: no se puede leer %s: %s" % (args.file, exc),
                  file=sys.stderr)
            return 1
    elif args.text is not None:
        text = to_text(args.text)
    elif not sys.stdin.isatty():
        text = read_input(None)
    else:
        parser.print_help()
        return 1

    width = max(1, args.cols // 2) if args.double else args.cols
    lines = wrap_text(text, width)
    if not lines:
        print("poslfdm: no hay texto para imprimir", file=sys.stderr)
        return 1

    try:
        data = build_data(lines, args)
    except LookupError:
        print("poslfdm: codec cp%d no disponible" % args.cp, file=sys.stderr)
        return 1

    if args.dry_run:
        if args.output:
            try:
                f = open(args.output, "wb")
                try:
                    f.write(data)
                finally:
                    f.close()
            except (IOError, OSError) as exc:
                print("poslfdm: no se puede escribir %s: %s"
                      % (args.output, exc), file=sys.stderr)
                return 4
            print("%d bytes escritos en %s" % (len(data), args.output),
                  file=sys.stderr)
            return 0
        stream = getattr(sys.stdout, "buffer", sys.stdout)
        stream.write(data)
        stream.flush()
        return 0

    dev = resolve_device(args.dev)
    if not dev:
        print("poslfdm: no se encontro la impresora.", file=sys.stderr)
        print("  Verifica que este conectada: ls /dev/usb/lp*", file=sys.stderr)
        print("  O indica el dispositivo:      poslfdm --dev /dev/usb/lp0",
              file=sys.stderr)
        return 2

    try:
        write_bytes(dev, data)
    except (IOError, OSError) as exc:
        code = getattr(exc, "errno", None)
        if code in (errno.EACCES, errno.EPERM):
            print("poslfdm: permiso denegado en %s" % dev, file=sys.stderr)
            print("  Agrega tu usuario al grupo lp:", file=sys.stderr)
            print("    sudo usermod -aG lp $USER", file=sys.stderr)
            print("  Luego cierra sesion y volve a entrar.", file=sys.stderr)
            return 3
        if code == errno.ENOENT:
            print("poslfdm: %s no existe (desconectada?)" % dev, file=sys.stderr)
            return 2
        print("poslfdm: error al escribir en %s: %s" % (dev, exc),
              file=sys.stderr)
        return 4

    return 0


if __name__ == "__main__":
    sys.exit(main())
