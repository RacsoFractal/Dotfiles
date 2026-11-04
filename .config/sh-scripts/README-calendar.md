# Calendario del waybar — documentación

Popup de calendario que se abre al hacer clic en la hora de la barra de
estado, sobre Hyprland + Waybar + GTK3.

---

## 1. Qué hace

| Interacción | Resultado |
|---|---|
| Clic en el reloj | Alterna abrir / cerrar el popup (~6 ms) |
| Clic en un día | Lo marca como **seleccionado** (fondo rosa) y **no** cierra la ventana |
| Flechas ← → ↑ ↓ | Mueven el día **navegado** (contorno punteado de GTK) |
| `Esc` | Cierra el popup |
| `SUPER` + `C` | Cierra el popup (el compositor destruye la superficie; el daemon lo detecta y reconstruye la ventana) |
| Botón `◀ ▶` de la esquina izquierda | Mes anterior / siguiente |
| Botón `◀ ▶` de la esquina derecha | Año anterior / siguiente |

### Los tres días que se distinguen

- **Hoy** — la fecha del sistema. Caja gris propia (blanco 10 % + borde 22 %),
  deliberadamente más discreta que el rosa.
- **Día seleccionado** — el último día en el que se hizo clic. Fondo rosa
  (lo pone el tema, vía `calendar:selected`).
- **Día navegado** — el día con el foco del teclado. Contorno punteado
  (comportamiento nativo de GTK).

### Aspecto

```
        ┌─[ Month ]─┐                              ┌─[ Year ]─┐
        │    < >    │       November 2026           │    < >    │
        └───────────┘                              └───────────┘

              Sun Mon Tue Wed Thu Fri Sat
        44    25  26  27  28  29  30  31
        45     1   2   3   4   5   6   7
        46     8   9  10  11  12  13  14
        ...
```

- Tipografía: **Noto Sans** (sans humanista, la del sistema).
- `November 2026` a 32 px regular; `MONTH` / `YEAR` a 17 px bold con
  *tracking*; flechas a 26 px semibold.
- La ventana se **auto-dimensiona** al contenido (699 × 426 en la
  configuración actual).

---

## 2. Ficheros

### Creados desde cero

| Fichero | Qué hace |
|---|---|
| `calendar_ui.py` | **UI compartida**: layout, CSS, geometría de la rejilla y el resaltado de "hoy". Lo usan el daemon y el standalone, así que no pueden divergir. |
| `calendar-daemon.py` | Daemon pre-forkeado. Publica su PID, atiende `SIGUSR1` (toggle) y `SIGTERM`, y reconstruye la ventana si el compositor la mató. |
| `calendar.py` | Popup *standalone* (~1,3 KB). Fallback cuando no hay daemon. |
| `toggle-calendar.sh` | Punto de entrada que invoca waybar. Señala al daemon si vive; si no, hace de standalone con `flock`. |

### Modificados

| Fichero | Cambio |
|---|---|
| `~/.config/waybar/modules.jsonc` | Módulo `clock`: `"tooltip": false` (elimina el hover) y `"on-click"` → `toggle-calendar.sh`. |
| `~/.config/hypr/modules/autostart.lua` | Una línea: `hl.exec_cmd("~/.config/sh-scripts/calendar-daemon.py")`. |

---

## 3. Arquitectura

```
waybar (clic en el reloj)
        │
        ▼
toggle-calendar.sh
        │
        ├── daemon vivo?  ──►  kill -USR1 <pid>        (~6 ms)
        │                        │
        │                        ▼
        │                  calendar-daemon.py
        │                        │
        │                        ▼
        │                  calendar_ui.build_calendar_popup()
        │
        └── no hay daemon? ──►  fork calendar.py + flock   (~150 ms)
```

El daemon se lanza una vez al iniciar sesión (autostart de Hyprland) y se
queda esperando. Cada clic es solo una señal: el coste de importar Python y
GTK se paga **una vez**, no en cada clic.

**Por qué un daemon y no un fork por clic:** arrancar `python3` + GTK cuesta
150–300 ms. Medido en el proceso: la primera apertura tras arrancar el daemon
era de 237 ms y las siguientes de **1,3 ms**. El warm-up del arranque
(montar y desmontar la ventana en el mismo ciclo del bucle principal) paga
ese coste inicial por adelantado.

**El camino *standalone*** existe como red de seguridad: si el daemon no
está (antes del primer login con la entrada de autostart, o si se cae), el
clic funciona igual, solo que más lento. `flock` sobre
`$XDG_RUNTIME_DIR/calendar-popup.lock` garantiza una sola instancia.

---

## 4. Problemas y soluciones

Todo lo de abajo se verificó empíricamente, no de memoria.

### 4.1 Gdk 4.0 se carga por defecto y rompe Gtk 3.0

`from gi.repository import Gdk, Gtk` cargaba Gdk 4.0 y luego Gtk 3.0
reventaba con `ImportError: Requiring namespace 'Gdk' version '3.0', but
'4.0' is already loaded`.

**Solución:** `gi.require_version` para *ambos* namespaces, antes del import.

### 4.2 `Gdk.WindowTypeHint.POPUP` no existe en Gdk 3.0

**Solución:** `Gdk.WindowTypeHint.UTILITY`.

### 4.3 Los proveedores CSS no cascadean a los hijos

El proveedor iba en la ventana; las etiquetas seguían con 11 pt. En GTK3 el
contexto de estilo de cada hijo **no** hereda los proveedores del padre.

**Solución:** una función `styled(widget)` que aplica el proveedor al
contexto de cada widget que lo necesite.

### 4.4 `letter-spacing` no existe en el CSS de GTK3

Medido: dos etiquetas idénticas, una con `letter-spacing: 6px` y otra sin,
daban **66 px y 66 px**. El parser de GTK3 ignora la propiedad en silencio.

**Solución:** `Pango.attr_letter_spacing_new()` aplicado con
`label.set_attributes()`. Con eso, `YEAR` pasa de 47 px a 49 px.

### 4.5 `border`, `outline` y `border-image` no se pintan en la celda

Probado sobre la celda del día seleccionado:

| CSS aplicado | píxeles del resultado |
|---|---|
| `background-color: #00ff00` | **1070** → el CSS sí llega |
| `border: 3px solid red` | 0 |
| `outline: 3px solid red` | 0 |
| `border-image` (SVG en base64) | 0 |

**Conclusión:** de la celda solo se puede controlar el fondo y el color del
texto. El contorno punteado lo dibuja el C de GTK
(`gtk_render_focus` → `gtk_css_style_render_outline`), y el patrón sale de
las propiedades antiguas `focus-line-pattern` (por defecto `"\1\1"`).

### 4.6 La ventana se quedaba en 1×1 tras el primer `hide()`

Un `Gtk.Window` no redimensionable sin tamaño explícito se reasigna a 1×1
cuando se oculta, y no vuelve a negociar tamaño: el siguiente `show_all()`
pintaba un rectángulo diminuto.

**Solución:** `win.set_default_size(...)` con la medida del contenido.

### 4.7 `SUPER`+`C` dejaba la ventana en blanco para siempre

El compositor destruye la superficie XDG; GTK sigue creyendo que la ventana
está viva, así que la siguiente apertura pintaba el marco pero sin contenido.
Peor: el estado era **irrecuperable** — ni siquiera cerrando y reabriendo
volvía.

**Solución (dos capas):**
1. `delete-event` → `hide()` + `return True`, para que GTK no destruya el
   árbol de widgets.
2. Bandera `wm_closed`: cuando el compositor mata la superficie, la
   siguiente apertura **reconstruye** la ventana desde cero.

Verificado con capturas: antes, un rectángulo vacío; después, el calendario
completo.

### 4.8 La ventana cambiaba de tamaño al cambiar de mes

"November" y "September" miden distinto, y la etiqueta central encogía o
crecía con ella.

**Solución:** fijar el ancho mínimo de la etiqueta al del mes más largo
("September 2026"), midiendo el texto real de los 12 nombres. Se hace
después de realizar el widget, porque antes de eso una etiqueta no sabe
cuánto mide su texto.

### 4.9 La ventana se redimensionaba a 1×1 y el label se descuadraba

Al fijarla, el ancho natural de la ventana dejaba de coincidir con el
contenido.

**Solución:** `pin_label_width()` + `fit_window()` miden y fijan el tamaño
final, y el warm-up del daemon vuelve a medir tras cada reconstrucción.

### 4.10 La caja de "hoy" se movía respecto al día seleccionado

El bug más sutil. La causa: la detección del relleno rosado usaba
coincidencia **exacta** de color. Los píxeles del borde están
*anti-aliasados* (son mezclas con el fondo), así que la celda se medía
**1 px más corta** de lo real. Al derivar la rejilla con
`origen = x_seleccion − columna × ancho`, ese error se acumulaba con cada
columna:

| Día seleccionado | origen de rejilla derivado |
|---|---|
| 1 (col 0) | (94, 55) |
| 16 (col 1) | (95, 59) |
| 25 (col 3) | (97, 61) |
| 7 (col 6) | (100, 55) |

La caja de "hoy" se arrastraba con ella.

**Solución, dos partes:**
1. **Detección tolerante** (`FILL_TOLERANCE = 80`): recoge los píxeles
   anti-aliasados. El ancho sale del *run* más largo (85 = paso real
   horizontal) y el alto del bbox vertical (42 = paso real vertical). Con
   esto el origen sale **idéntico** para los 12 días: `(94, 52, 85, 42)`.
2. **Cachear la geometría**: depende del tamaño y del locale, no de qué día
   esté seleccionado. Antes se recalculaba en cada cambio de selección, lo
   que dejaba pasar el error; ahora solo se rehace si cambia el tamaño.

Efecto colateral: el recálculo pasó de ~4 ms a **0,0 ms** (al cambiar de día
ya no hace falta renderizar nada).

### 4.10-bis El índice de celda tenía un *off-by-one*

`calendar_compute_days()` en `gtkcalendar.c` deja los `first_day` primeros
huecos del mes anterior, así que el día 1 ocupa el índice `first_day`, **no**
`first_day - 1`. Con el error, la validación del `week_start` descartaba
los 7 candidatos y la geometría quedaba sin resolver.

### 4.11 `week_start` no se puede leer del locale

GTK3 lo deriva de `_NL_TIME_FIRST_WEEKDAY` y `_NL_TIME_WEEK_1STDAY`;
**Python 3.14 eliminó esas constantes** de `locale`.

**Solución:** en vez de adivinar, se prueban los 7 valores posibles y la
validación de encaje (`x0 + 7·ancho ≤ ancho_widget`, `y0 + 6·alto ≤ alto_widget`)
elige el único que cuadra. Con el *off-by-one* corregido, solo `week_start = 0`
pasa.

### 4.12 Eventos de teclado y clic sintéticos

GDK los rechaza (`Event with type 8 not holding a GdkDevice`), así que no se
puede simular una flecha o un clic desde fuera del proceso.

**Consecuencia:** el contorno rojo sólido del día navegado —que se empezó a
implementar con `outline-style: solid`— **nunca se pudo ver**. Se acabó
retirando por indicación de El groomer Fractal, así que el contorno
punteado es el nativo de GTK.

---

## 5. Detalles de implementación

### El resaltado de "hoy"

`Gtk.Calendar` **no tiene concepto de "hoy"**: solo pinta fondo en la celda
*seleccionada*. Para darle a hoy su propio fondo hay que dibujarlo a mano:

1. Se renderiza el calendario a una superficie Cairo fuera de pantalla.
2. Se localizan los píxeles del color de selección → sale el tamaño de una
   celda y la posición de la seleccionada.
3. Con la aritmética de fechas se reconstruye la rejilla completa y se
   obtiene la celda de hoy.
4. Se pinta un rectángulo redondeado translúcido encima.

Nada del layout interno de GTK está *hardcodeado*, así que sobrevive a
cambios de fuente, tamaño o tema.

Guardas de reentrada: `locate_selected_cell()` renderiza el calendario, lo
que dispara su propio handler de `draw` → sin el flag `_LOCATING` eso
recursaría sin fin.

### CSS

```css
calendar    { font-size: 24px; padding: 6px; }
button      { font-size: 26px; font-weight: 600; font-family: "Noto Sans"; ... }
#cal-current  { font-size: 32px; font-weight: 400; font-family: "Noto Sans"; }
#cal-navlabel { font-size: 17px; font-weight: 700; font-family: "Noto Sans"; }
```

Los *selectores por id* (`#cal-current`, `#cal-navlabel`) son necessity: el
proveedor se aplica al contexto de cada widget, y el CSS de GTK3 necesita
un selector que lo alcance.

### Parámetros para tocar

| Constante / regla | Efecto |
|---|---|
| `calendar { font-size: 24px }` | Tamaño de los números de día |
| `#cal-current { font-size: 32px }` | Tamaño de "November 2026" |
| `#cal-navlabel { font-size: 17px }` | Tamaño de "MONTH" / "YEAR" |
| `NAV_LABEL_TRACKING = 1536` | *Tracking* de las etiquetas (unidades Pango; 1024 = 1 pt) |
| `TODAY_BACKGROUND` / `TODAY_BORDER` | Colores de la caja de hoy |
| `FILL_TOLERANCE = 80` | Tolerancia de la detección del relleno |
| `top_hbox` `spacing=20` | Separación entre Month / mes actual / Year |
| Márgenes de `year_group` / `month_group` | Separación con el borde de la ventana |

---

## 6. Operación

### Estado

```bash
cat "${XDG_RUNTIME_DIR:-/tmp}/calendar-daemon.pid"   # PID del daemon
tail -f /tmp/calendar.log                            # errores (debe estar vacío)
```

### Reiniciar el daemon

```bash
pkill -TERM -f calendar-daemon.py
setsid nohup python3 ~/.config/sh-scripts/calendar-daemon.py \
    > /tmp/calendar.log 2>&1 < /dev/null &
```

Con Hyprland, la entrada de autostart se encarga en el siguiente login.

### Recuperación

```bash
# Daemon atascado
pkill -TERM -f calendar-daemon.py

# Ficheros de estado obsoletos
rm -f "${XDG_RUNTIME_DIR:-/tmp}"/calendar-daemon.pid
rm -f "${XDG_RUNTIME_DIR:-/tmp}"/calendar-popup.lock
```

> El `flock` del camino standalone protege contra instancias duplicadas
> **mientras el fichero exista**. Si se borra a mano con un standalone en
> marcha, el fichero queda *unlinked* pero el `flock` sigue vivo sobre el
> inodo antiguo y una instancia nueva no lo detectará. Borra también los
> procesos (`pkill -f calendar.py`) en ese caso.

### Depurar

```bash
python3 -c "
import sys; sys.path.insert(0, '/home/racso/.config/sh-scripts')
from calendar_ui import build_calendar_popup, grid_geometry, today_cell
..."
```

---

## 7. Limitaciones conocidas

- **El borde rojo del día navegado no se implementó.** GTK3 no deja
  estilar el contorno de una celda por CSS (ver 4.5). Se exploró el
  camino de las propiedades `focus-line-pattern` / `focus-line-width` /
  `focus-padding`, que es donde sale el punteado, pero quedó fuera al
  pedirse retirar toda la configuración de bordes. El contorno punteado
  actual es el nativo de GTK.
- **Los eventos sintéticos no funcionan** (4.12), así que las
  interacciones de teclado y clic solo se pueden probar a mano.
- **El fondo de hoy no se ve cuando hoy es el día seleccionado**: el rosa
  de GTK se pinta encima. Es coherente (el rosa es la señal más fuerte),
  pero conviene saberlo.
- **`week_start` se resuelve por validación geométrica**, no leyendo el
  locale (4.11). Si algún día cambia el layout de forma que más de un
  candidato encaja, haría falta desambiguar.
- El daemon actual puede haberse arrancado a mano con `setsid`; en ese
  caso morirá al cerrar la sesión hasta el próximo login.
