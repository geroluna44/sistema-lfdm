# Sistema LFDM

TUI para tomar pedidos, guardarlos en `ventas.csv` e imprimir la comanda con
`poslfdm.py` en una impresora termica de 58 mm.

## Archivos

| Archivo | Para que sirve |
|---|---|
| `lfdm.py` | Programa principal (interfaz TUI y linea de comandos). |
| `lfdm_core.py` | Configuracion, pedido, CSV, ticket e impresion. |
| `config.json` | Menu, precios, subitems, grupos y tipos de venta. |
| `ventas.csv` | Base de ventas. Se crea sola al guardar el primer pedido. |
| `poslfdm.py` | Impresion ESC/POS. Ya existia; se usa desde `lfdm.py`. |
| `test_lfdm.py` | Pruebas del nucleo. |
| `ventas.csv.bak` | Backup automatico antes de editar o borrar. |

## Requisitos

- Python 2.7 o Python 3.4+ (solo biblioteca estandar, incluido `curses`).
- Terminal de al menos **80x24**.
- El usuario debe poder escribir en la impresora (`grupo lp` en Debian).
- `lfdm.py`, `config.json`, `poslfdm.py` y `ventas.csv` en la misma carpeta.

## Precios y menu

Los precios se cargan en `config.json`. Para cambiar uno, editar su `monto`:

```json
{"codigo": "02", "nombre": "Fuente suprema", "monto": 30000, "subitems": ["01", "02"], "propiedades": ["tiene_subitem"]}
```

`monto` es un entero en pesos, sin decimales. Tambien se puede dejar un pedido
con total manual desde **MODIFICAR MONTO**.

Verificar la configuracion:

```bash
python lfdm.py --check
```

Si hay items con monto 0, `--check` lo avisa.

## Uso

```bash
python lfdm.py                 # abrir la TUI
python lfdm.py --dry-run       # no imprimir: guarda ticket-ultimo.txt
python lfdm.py --check         # validar config.json
python lfdm.py --demo-ticket   # ver un ticket de ejemplo en pantalla
python lfdm.py --db otra.csv   # usar otra base
```

### Teclas

Pantalla principal:

- Flechas: moverse.
- `Enter`: abrir el menu de detalles del item (cantidad y subitems).
- `Espacio`: igual que `Enter` sobre un item.
- `E`: editar los subitems de una unidad ya cargada.
- `Supr` / `Backspace`: quitar la ultima unidad del item seleccionado.
- `Tab` o flechas izquierda/derecha: pasar a los botones.
- `Esc`: descartar el pedido en curso (pide confirmacion).
- `Q`: salir.

El panel derecho **DETALLE** muestra, para el item resaltado, cada unidad
cargada y los subitems elegidos.

Menu de detalles:

- Se elige la cantidad (por defecto 1). Si la cantidad es mayor a 1, se piden
  los subitems de **cada unidad** por separado.
- `Espacio` marca/desmarca subitems.
- `Enter` agrega; `Esc` cancela.
- Si no se marco ningun subitem, pregunta antes de agregar sin subitem.

Botones de la derecha:

- `CONFIRMAR E IMPRIMIR`: elige tipo de venta (retiro por defecto), permite
  apagar la impresion con `I`, guarda y manda el ticket.
- `MODIFICAR MONTO`: escribe un total manual. Vacio + `Enter` vuelve a calcular
  con los precios del JSON.
- `BORRAR ULTIMO PEDIDO`: borra la ultima linea del CSV, con confirmacion que
  arranca en **No**.
- `EDITAR ULTIMO PEDIDO`: carga el ultimo pedido guardado en la pantalla
  principal. Al confirmar se reescribe la misma fila (no se duplica).
- `VER LISTA`: ultimos 10 pedidos con scroll por el historial. `Enter` edita,
  `Supr`/`Backspace` borra con confirmacion.

Al editar un pedido guardado se conserva su total original como total manual.
Si se cambian los items y se quiere recalcular con los precios actuales, usar
`MODIFICAR MONTO` y dejar el campo vacio.

## Formato de `ventas.csv`

Separador `;`, UTF-8, cinco columnas:

```csv
2026-11-03 20:15:00;02:01,02;Fuente suprema c/ Papas fritas, Ensalada;retiro;8500
2026-11-03 20:18:00;10;XL suprema;envio;7000
```

1. Fecha y hora: `YYYY-MM-DD HH:MM:SS`.
2. Codigos: unidades separadas por `;`. Cada unidad es `ITEM` o
   `ITEM:SUBITEM,SUBITEM`. Si el item admite subitems y no se eligio ninguno,
   queda `ITEM:?`.
3. Detalle legible: nombres separados por `;`.
4. Tipo de venta: nombre configurado (`envio`, `retiro`, `peya`, `meli`).
5. Total en pesos, sin simbolos.

Cada unidad del pedido es una linea logica dentro de la misma fila. Por eso
`02:01;02:02` significa dos fuentes: una con papas y otra con ensalada.

### Seguridad de datos

- Antes de editar o borrar se copia `ventas.csv` a `ventas.csv.bak`.
- Las reescrituras se hacen con archivo temporal + `rename` atomico.
- Un archivo `ventas.csv.lock` impide abrir dos instancias a la vez.
- Si una impresion falla despues de guardar, la venta ya quedo registrada y la
  TUI ofrece reintentar sin duplicarla.

## Ticket

Se genera en 32 columnas y se envia a `poslfdm.py` con:

```bash
python poslfdm.py -f ticket.txt --cols 32 --cp 850
```

El ticket tiene titulo del negocio, `COMANDA`, cada unidad con sus subitems en
la misma linea (`- Fuente suprema c/ Papas fritas, Ensalada`), espacio en
blanco para `ACLARACIONES` (se escribe a mano sobre el papel), `HORA` del
sistema y `TOTAL` al final.

Para probar sin impresora usar `--dry-run`; el ticket queda en
`ticket-ultimo.txt`. La venta igual se guarda en `ventas.csv`; solo se omite el
envio a la impresora.

## Pruebas

```bash
python test_lfdm.py
```

Las pruebas cubren configuracion, montos, pedidos, CSV, backups y ticket. Se
pueden correr con Python 2.7 y con Python 3.

La validacion final de Python 2.7 y de la impresora hay que hacerla en la
Debian de 32 bits de destino, porque esta maquina de desarrollo no tiene
Python 2 ni impresora conectada.

## Estructura de `config.json`

- `negocio`: nombre que se imprime arriba del ticket.
- `ancho_ticket`: columnas del ticket (32 por defecto; maximo 48).
- `items`: lista de items con `codigo` (2 digitos), `nombre`, `monto`,
  `subitems` permitidos y `propiedades`.
- `subitems`: lista global de guarniciones.
- `grupos`: grupos del menu; cada item puede estar en un solo grupo. Los items
  sin grupo aparecen al final en "Otros".
- `tipos_venta`: tipos de la cuarta columna; exactamente uno debe tener
  `"por_defecto": true`.

Si se rompe el JSON o hay codigos repetidos, `lfdm.py` muestra el error y no
abre la TUI.
