# Tu calendario

Un programa aparte lee tus calendarios de Google, solo para mirarlos, y guarda los eventos
de unas semanas en un archivo. Agenda e Inicio leen ese archivo.
La app de Grove OS sigue sin conectarse a internet.

## Acuerdo de datos

| Qué | Cómo |
|---|---|
| Fuente | Google Calendar (`calendar.google.com`), por la «Dirección secreta en formato iCal» de cada calendario. Solo GET, sin cookies, sin cuenta ni clave, sin seguir redirecciones. |
| Quién guarda la dirección | Solo yo, con el acceso «Conectar calendario»: la pego yo y no se ve en pantalla. Ningún otro programa la escribe, la lee ni la copia. Hasta 5 calendarios. En pruebas solo se usan calendarios públicos. |
| Qué se manda | Nada mío, salvo la dirección misma, que solo va a Google. El programa se presenta como `calendar-feed/1.0`. |
| Qué se guarda | Dos archivos en la carpeta `calendar/` de los datos de esa instalación: `addresses.json` (las direcciones) y `calendar.json` (los eventos). De cada evento: título, inicio, fin y si dura todo el día. Nunca descripción, lugar, invitados, enlaces ni correos. |
| Qué ventana | De 7 días atrás a 90 días adelante, en la hora de Mazatlán. Hasta 1500 eventos por calendario; si hay más, la pantalla lo dice. |
| Dueño y permisos | Mi usuario. Carpeta 0700, archivos 0600. Cada archivo se reemplaza entero de una vez, nunca a medias. |
| Cuándo se pide | Al abrir Grove OS, en segundo plano (si no hay internet, la app abre igual; si se abre dos veces en 5 minutos, se pide una sola). Y cuando uso «Actualizar calendario». No hay relojes ni tareas programadas. |
| Si falla | Se conservan los últimos eventos buenos de ese calendario y se anota la falla con un código corto. La pantalla distingue «sin conectar», «al día», «No se pudo actualizar», «Sin actualizar desde…» (más de 36 horas) y «Google rechazó la dirección» (por ejemplo, si la restableciste en Google). |
| Cómo se quita | «Desconectar calendario» borra las direcciones y los eventos guardados, después de escribir «sí». No toca nada en Google. Para cortar el acceso desde Google, restablece la dirección secreta en la configuración del calendario. |
| Respaldos | Las direcciones y los eventos no entran a los respaldos de Grove OS: son una copia que se vuelve a pedir. |

## Qué sabe leer

Eventos sueltos, de todo el día o de varios días, en cualquier zona horaria conocida, y las repeticiones
comunes: diaria, semanal, mensual y anual, con intervalo, número de veces, fecha final, días de la semana
(«el segundo martes»), días del mes y meses; fechas quitadas de una serie, cambios a una sola fecha y
eventos cancelados. Lo que no sabe leer con exactitud (por ejemplo, repeticiones por hora o reglas
como «el último día hábil») no lo adivina: lo cuenta y la pantalla dice cuántos no se pudieron leer.

## Encierro

`control/calendar_feed.py` lo arranca con `sandbox-exec` y un perfil que lo niega todo salvo:

- leer su propio código, el Python fijo, OpenSSL, la lista pública de certificados y las zonas horarias del sistema;
- leer la carpeta `calendar/` y su archivo de direcciones; escribir solo su archivo de eventos y su archivo temporal;
- conectarse al puerto 443 de cualquier dirección que no sea este equipo, y al resolvedor de nombres del sistema.

macOS limita por puerto, no por nombre de sitio. Por eso el sitio está fijo en el programa, cada dirección
se vuelve a revisar antes de usarla (solo `calendar.google.com`, con la forma exacta de una dirección de
calendario) y una redirección cuenta como falla. Antes de conectarse, el programa comprueba que no puede
leer un archivo testigo de la carpeta de datos; si puede, se detiene sin conectarse.

La página nunca recibe una dirección: cada calendario se conoce por una huella corta.

## Pruebas

```bash
PY=/opt/homebrew/Cellar/python@3.13/3.13.5/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python
$PY -I -S -B demos/os-lab/calendar-feed/tests/test_calendar_feed.py
/opt/homebrew/Cellar/node/26.12.0/bin/node --test demos/os-lab/calendar-feed/tests/calendar_view.test.mjs
```

Ninguna prueba sale a internet: usan calendarios inventados y un servidor local con un certificado desechable.
