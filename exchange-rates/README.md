# Tipo de cambio

Un programa aparte pide el precio de referencia del dólar y del euro y lo guarda en un archivo.
Cartera lee ese archivo para estimar en pesos lo que tienes en dólares o euros.
La app de Grove OS sigue sin conectarse a internet.

## Acuerdo de datos

| Qué | Cómo |
|---|---|
| Fuentes | Dólar: FIX del Banco de México (`www.banxico.org.mx`). Euro: referencia del Banco Central Europeo (`www.ecb.europa.eu`). Solo esas dos, solo GET, sin clave, sin cookies, sin cuenta. |
| Qué se manda | Nada mío. El programa se presenta como `exchange-rates/1.0` y pide siempre las mismas dos direcciones fijas. |
| Qué se guarda | Un archivo, `exchange-rates.json`, en la carpeta `exchange-rates/` de los datos de esa instalación. Guarda solo el último precio bueno de cada moneda (precio, fecha y fuente) y cómo terminó el último intento. Nunca guarda un importe convertido ni un historial. |
| Dueño y permisos | Mi usuario. Carpeta 0700, archivo 0600. Se reemplaza entero de una vez, nunca a medias. |
| Cuándo se pide | Al abrir Grove OS, en segundo plano (si no hay internet, la app abre igual). Y cuando uso el acceso «Actualizar tipo de cambio». No hay relojes ni tareas programadas. |
| Qué tan fresco | El FIX se determina un día y el DOF lo publica el siguiente día hábil: se muestra la fecha en que se determinó, sin mezclar fechas. El fin de semana o un día festivo no es una falla. Pasados tres días hábiles sin un precio más nuevo, la pantalla dice «Precio viejo». |
| Si falla | Se conserva el último precio bueno y se anota la falla con un código corto. La pantalla distingue «sin datos», «Precio viejo» y «No se pudo…». |
| Qué significa | Es un precio de referencia mayorista. Todo lo convertido se muestra como **estimado**: tu banco cobra otro. No es consejo de inversión ni mueve dinero. |

## Encierro

`control/exchange_rates.py` lo arranca con `sandbox-exec` y un perfil que lo niega todo salvo:

- leer su propio código, el Python fijo, OpenSSL y la lista pública de certificados;
- leer y escribir solo su archivo y su archivo temporal;
- conectarse al puerto 443 de cualquier dirección que no sea este equipo, y al resolvedor de nombres del sistema.

macOS limita por puerto, no por nombre de sitio. Por eso los dos sitios están fijos en el programa, ningún argumento ni respuesta los cambia, y una redirección cuenta como falla.
Antes de conectarse, el programa comprueba que no puede leer un archivo testigo de la carpeta de datos; si puede, se detiene sin conectarse.

## Pruebas

```bash
PY=/opt/homebrew/Cellar/python@3.13/3.13.5/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python
$PY -I -S -B demos/os-lab/exchange-rates/tests/test_exchange_rates.py
/opt/homebrew/Cellar/node/26.12.0/bin/node --test demos/os-lab/exchange-rates/tests/rates_view.test.mjs
```

Ninguna prueba sale a internet: usan respuestas inventadas y un servidor local con un certificado desechable.
