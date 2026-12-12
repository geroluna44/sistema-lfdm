# Spec del programa central de lfdm
## Caracteristicas principales
- Este debe ser un programa TUI que corra en un debian de 32 bits. Por ende, debe tener soporte para python 2 en adelante. Debe contener las bibliotecas esenciales
- El programa consiste en un selector de items que se guardaran en una base de datos. Estos items se configuraran en un config.json. 
- La base de datos es un csv que se llama ventas.csv
- El programa puede eliminar lineas de la base de datos o modificarlas
- Al terminar un pedido, se puede seleccionar si se quiere imprimir o no la venta realizada a través del programa poslfdm.py (ya existe). El output para el pipeline con poslfdm.py debe seguir el estilo de prueba-pos.txt. Tener en cuenta que el renglon es de 33 caracteres

## Caracteristicas de config.json
Generar un json inicial con las siguientes caracteristicas:
- Items: acá se guarda el código de item y su nombre. ej.: "01: Fuente de suprema", "02: Fuente de peceto" y si es un item que contiene subitems (guarniciones, por ejemplo)
- Subitems: acá se guarda el código de item y su nombre. ej.: "01: Ensalada", "02: Papas"
- Propiedades: Acá se guarda las propiedades de los items. Ej.: "01: tiene subitem",
- Tipo venta: Acá se guarda el tipo de venta que puede ubicarse en la columna 4 del csv. Ej.: "01:envio", "02: retiro", "03: peya"(pedidos ya), "04: meli"(Mercado Libre)
- Agrupaciones: Acá se pueden crear grupos a fin de que sea más facil de ver en la TUI. Ej.: Fuentes: 01, 02, 03 ; 1/2 fuentes: 04, 05, 06.
- Los ejemplos que aquí escribo no guardan la forma final del .json. Adecuar al formato que debe seguir.
## Caracteristicas de ventas.csv
- Primera columna: fecha y hora de la venta
- Segunda columna: items y sub items por código. (Ej.: "-01;02:01" , "01;?")
- Tercera columna: items y sub items por nombre. (Ej.: "Fuente de suprema , Fuente de Peceto c/ papas" , "Fuente de Suprema, milanesa extra"
- Cuarta columna: tipo venta: (envio, retiro, peya, meli)

## Caracteristicas de la TUI
la tui debe ser muy facil de usar, con las flechas y apretando enter. Arriba debe titular: "Sistema LFDM" y debajo dos columnas:
La columna izquierda: se debe situar todos los items principales que se pueden seleccionar con cuadrados. Al seleccionar los items que tengan subitems, se debe abrir un menu en el que seleccionar los subitems
La columna derecha: Se debe situar tres botones:
CONFIRMAR E IMPRIMIR
(un espacio en blanco)
BORRAR ULTIMO PEDIDO
EDITAR ULTIMO PEDIDO
VER LISTA


### Lista
Se debe poder leer ventas.csv y al dar enter, poder modificar cualquier parametro de esa lista. Al dar a backspace, se debe poder borrar tras un cartel de confirmacion que debe tener por defecto "No" (por seguridad)
## Happy path
- Recibo un pedido en el negocio
- Selecciono 2 items en la interfaz
- Se guardan esos 2 items con fecha y hora en la base de datos
- Selecciono el subitem que se solicita del item 1
- Se guarda ese subitem en la base de datos (todo en la misma linea)
- Se selecciona "CONFIRMAR E IMPRIMIR" y se imprime el pedido

## Sad path
- Recibo un pedido en elñ negocio
- Selecciono 2 items
- Se guardan
- El cliente cambia el pedido
- Selecciono EDITAR ULTIMO PEDIDO
- Modifico los items
- CONFIRMO E IMPRIMO y se imprime
