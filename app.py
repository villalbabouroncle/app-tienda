"""
Consulta y actualización de precios de la tienda.
Shiny para Python · conectado a Google Sheets · pensado para celular.
"""

import csv
import json
import os
import re
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from htmltools import HTML, TagList
from shiny import App, reactive, render, ui

# ---------------------------------------------------------------------------
# Configuración (se puede cambiar con variables de entorno)
# ---------------------------------------------------------------------------
SHEET_ID = os.environ.get("SHEET_ID", "1eFrYAx56bxibtaX6u0nVZxz8zFlIC_ujQa-CagbgM7Q")
HOJA = os.environ.get("HOJA", "Base Tienda")
HOJA_HISTORIAL = os.environ.get("HOJA_HISTORIAL", "Historial")
NOMBRE_TIENDA = os.environ.get("NOMBRE_TIENDA", "Mi Tienda")
CLAVE = os.environ.get("CLAVE_ACTUALIZAR", "").strip()  # vacío = sin clave
SEGUNDOS_CACHE = int(os.environ.get("SEGUNDOS_CACHE", "45"))
MAX_RESULTADOS = 80
TZ = ZoneInfo("America/Lima")
CARPETA_WWW = Path(__file__).parent / "www"


def escribir_manifest():
    """Archivo que usa el celular para el acceso directo (nombre, ícono, colores)."""
    manifest = {
        "name": f"{NOMBRE_TIENDA} · Precios",
        "short_name": NOMBRE_TIENDA[:12],
        "start_url": ".",
        "scope": ".",
        "display": "standalone",
        "background_color": "#f6f3ff",
        "theme_color": "#5b21b6",
        "icons": [
            {"src": "icono-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "icono-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }
    try:
        (CARPETA_WWW / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                                   encoding="utf-8")
    except OSError:
        pass  # si no se puede escribir, queda el manifest.json que viene en www/


escribir_manifest()

COLUMNAS = ["Categoría", "Producto", "Tamaño", "Precio Normal",
            "Precio Helada", "Precio Pack", "P. Pck Helada"]
PRECIOS = [  # (columna en la hoja, etiqueta corta, ícono, id de edición, id de nuevo)
    ("Precio Normal", "Normal", "🏷️", "e_normal", "n_normal"),
    ("Precio Helada", "Helada", "❄️", "e_helada", "n_helada"),
    ("Precio Pack", "Pack", "📦", "e_pack", "n_pack"),
    ("P. Pck Helada", "Pack helada", "🧊", "e_packh", "n_packh"),
]
# Productos que no son bebidas: solo precio individual y precio pack
PRECIOS_OTROS = [
    ("Precio Normal", "Individual", "🏷️", "e_normal", "n_normal"),
    ("Precio Pack", "Pack", "📦", "e_pack", "n_pack"),
]
CATEGORIAS_BEBIDAS = os.environ.get(
    "CATEGORIAS_BEBIDAS", "Cerveza,Licores,Gaseosas,Agua,Jugos,Energizantes,Rehidratantes")

ICONOS = {
    "cerveza": "🍺", "licores": "🍷", "gaseosas": "🥤", "agua": "💧",
    "jugos": "🧃", "energizantes": "⚡", "snacks": "🍿", "golosinas": "🍬",
    "cigarros": "🚬", "limpieza": "🧻", "perfumeria": "🧼",
    "rehidratantes": "💦", "otros": "📦", "varios": "🔋",
}


# ---------------------------------------------------------------------------
# Utilidades de texto y precios
# ---------------------------------------------------------------------------
def normalizar(texto: str) -> str:
    """Minúsculas y sin tildes, para buscar 'anis' y encontrar 'Anís'."""
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in texto if not unicodedata.combining(c)).lower().strip()


BEBIDAS = {normalizar(c) for c in CATEGORIAS_BEBIDAS.split(",") if c.strip()}


def es_bebida(categoria: str) -> bool:
    return normalizar(categoria) in BEBIDAS


def precios_de(categoria: str):
    """Campos de precio que corresponden a la categoría."""
    return PRECIOS if es_bebida(categoria) else PRECIOS_OTROS


def icono(categoria: str) -> str:
    return ICONOS.get(normalizar(categoria), "🛒")


def sin_precio(v) -> bool:
    return normalizar(v).replace(" ", "") in ("", "n.a.", "n.a", "na", "n/a", "-")


def a_numero(v):
    t = str(v or "").strip().replace(" ", "")
    if re.fullmatch(r"\d+([.,]\d+)?", t):
        return float(t.replace(",", "."))
    return None


def precio_para_hoja(v: str, vacio: str = "N.A.") -> str:
    """Convierte lo que escribe el trabajador al formato de la hoja (2,50)."""
    if sin_precio(v):
        return vacio
    n = a_numero(v)
    if n is not None:
        return f"{n:.2f}".replace(".", ",")
    return str(v).strip()  # texto libre como "27 y 50"


def precio_bonito(v: str) -> str:
    n = a_numero(v)
    if n is not None:
        return f"S/ {n:.2f}".replace(".", ",")
    return f"S/ {str(v).strip()}"


def valor_en_campo(v: str) -> str:
    return "" if sin_precio(v) else str(v).strip()


# ---------------------------------------------------------------------------
# Acceso a los datos: Google Sheets (normal) o CSV local (pruebas)
# ---------------------------------------------------------------------------
class Almacen:
    def __init__(self):
        cred_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        cred_archivo = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")
        if cred_json or os.path.exists(cred_archivo):
            import gspread

            if cred_json:
                gc = gspread.service_account_from_dict(json.loads(cred_json))
            else:
                gc = gspread.service_account(filename=cred_archivo)
            self.libro = gc.open_by_key(SHEET_ID)
            self.hoja = self.libro.worksheet(HOJA)
            self.modo = "google"
        elif os.path.exists("datos_local.csv"):
            self.modo = "local"
        else:
            raise RuntimeError(
                "No encontré las credenciales de Google. Configura la variable "
                "GOOGLE_SERVICE_ACCOUNT_JSON o coloca credentials.json junto a app.py."
            )

    # --- lectura -----------------------------------------------------------
    def leer(self) -> list[list[str]]:
        if self.modo == "google":
            return self.hoja.get_all_values()
        with open("datos_local.csv", encoding="utf-8") as f:
            return list(csv.reader(f))

    # --- escritura ---------------------------------------------------------
    def _guardar_local(self, filas):
        with open("datos_local.csv", "w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows(filas)

    def ubicar_fila(self, fila: int, producto: str, tamano: str) -> int:
        """Confirma que la fila sigue siendo el mismo producto (por si alguien
        ordenó la hoja). Si no coincide, la busca por producto y tamaño."""
        filas = self.leer()
        clave = (normalizar(producto), normalizar(tamano))

        def coincide(r):
            r = (r + [""] * 7)[:7]
            return (normalizar(r[1]), normalizar(r[2])) == clave

        if 2 <= fila <= len(filas) and coincide(filas[fila - 1]):
            return fila
        for i, r in enumerate(filas[1:], start=2):
            if coincide(r):
                return i
        raise RuntimeError("No encontré el producto en la hoja. Actualiza y vuelve a intentar.")

    def actualizar_precios(self, fila: int, precios: list[str]):
        if self.modo == "google":
            self.hoja.update(values=[precios], range_name=f"D{fila}:G{fila}",
                             value_input_option="USER_ENTERED")
        else:
            filas = self.leer()
            r = (filas[fila - 1] + [""] * 7)[:7]
            r[3:7] = precios
            filas[fila - 1] = r
            self._guardar_local(filas)

    def agregar_producto(self, valores: list[str]):
        if self.modo == "google":
            self.hoja.append_row(valores, value_input_option="USER_ENTERED",
                                 table_range="A1")
        else:
            filas = self.leer()
            filas.append(valores)
            self._guardar_local(filas)

    def registrar(self, registros: list[list[str]]):
        """Deja constancia de quién cambió qué en la pestaña Historial."""
        if not registros:
            return
        encabezado = ["Fecha", "Trabajador", "Acción", "Producto", "Tamaño",
                      "Campo", "Antes", "Después"]
        try:
            if self.modo == "google":
                import gspread

                try:
                    h = self.libro.worksheet(HOJA_HISTORIAL)
                except gspread.WorksheetNotFound:
                    h = self.libro.add_worksheet(HOJA_HISTORIAL, rows=1000, cols=8)
                    h.append_row(encabezado)
                h.append_rows(registros, value_input_option="RAW")
            else:
                nuevo = not os.path.exists("historial_local.csv")
                with open("historial_local.csv", "a", encoding="utf-8", newline="") as f:
                    w = csv.writer(f)
                    if nuevo:
                        w.writerow(encabezado)
                    w.writerows(registros)
        except Exception as e:  # el historial nunca debe frenar una venta
            print("No se pudo escribir el historial:", e)


try:
    ALMACEN = Almacen()
    ERROR_INICIO = None
except Exception as e:  # se muestra en pantalla en lugar de romper la app
    ALMACEN = None
    ERROR_INICIO = str(e)


# Caché compartida por todos los celulares conectados: así la hoja se lee
# como máximo una vez cada SEGUNDOS_CACHE, aunque haya muchos trabajadores.
_cache = {"t": 0.0, "datos": [], "version": 0, "hora": ""}
_candado = threading.Lock()


def a_registros(filas: list[list[str]]) -> list[dict]:
    datos = []
    for i, r in enumerate(filas[1:], start=2):
        r = [str(x).strip() for x in (r + [""] * 7)[:7]]
        if not r[1]:
            continue
        d = dict(zip(COLUMNAS, r))
        d["fila"] = i
        d["cat"] = r[0] or "Sin categoría"
        d["clave"] = normalizar(f"{r[1]} {r[2]} {r[0]}")
        d["nombre_n"] = normalizar(r[1])
        datos.append(d)
    datos.sort(key=lambda d: (d["nombre_n"], normalizar(d["Tamaño"])))
    return datos


def obtener_datos(forzar: bool = False):
    if ALMACEN is None:
        return [], 0, ""
    with _candado:
        vencido = time.time() - _cache["t"] > SEGUNDOS_CACHE
        if forzar or vencido or not _cache["datos"]:
            _cache["datos"] = a_registros(ALMACEN.leer())
            _cache["t"] = time.time()
            _cache["version"] += 1
            _cache["hora"] = datetime.now(TZ).strftime("%H:%M")
        return _cache["datos"], _cache["version"], _cache["hora"]


# ---------------------------------------------------------------------------
# Estilos y comportamiento en el navegador
# ---------------------------------------------------------------------------
CSS = """
:root{
  --violeta:#5b21b6; --fucsia:#db2777; --naranja:#f97316;
  --fondo:#f6f3ff; --tarjeta:#ffffff; --texto:#1f1534; --suave:#6b6385;
  --verde:#059669; --celeste:#0284c7; --borde:#ebe5fb;
}
*{-webkit-tap-highlight-color:transparent}
html,body{background:var(--fondo);}
body{font-family:'Plus Jakarta Sans',system-ui,sans-serif;color:var(--texto);
     padding-bottom:92px;}
.container-fluid{max-width:560px;padding:0 14px;}

/* Cabecera */
.cabecera{margin:0 -14px;padding:22px 20px 58px;color:#fff;
  background:linear-gradient(135deg,var(--violeta) 0%,var(--fucsia) 60%,var(--naranja) 120%);
  border-radius:0 0 28px 28px;position:relative;overflow:hidden}
.cabecera:after{content:"";position:absolute;width:220px;height:220px;border-radius:50%;
  background:rgba(255,255,255,.12);right:-60px;top:-80px}
.cabecera h1{font-size:1.55rem;font-weight:800;margin:0;letter-spacing:-.02em}
.cabecera p{margin:2px 56px 0 0;opacity:.9;font-size:.88rem}
.btn-recargar{position:absolute;right:16px;top:18px;z-index:2;border:0!important;border-radius:14px;padding:0!important;
  background:rgba(255,255,255,.2)!important;color:#fff!important;font-size:1.2rem;width:44px;height:44px}
.btn-recargar:active{transform:scale(.92)}

/* Buscador */
.buscador{position:sticky;top:8px;z-index:20;margin-top:-34px}
.caja-busqueda{display:flex;align-items:center;gap:8px;background:#fff;border-radius:20px;
  padding:6px 8px 6px 16px;box-shadow:0 12px 30px -10px rgba(91,33,182,.35);
  border:2px solid transparent;transition:border-color .2s}
.caja-busqueda:focus-within{border-color:var(--fucsia)}
.caja-busqueda input{border:0;outline:0;flex:1;font-size:1.1rem;padding:10px 0;
  background:transparent;min-width:0}
.caja-busqueda input::-webkit-search-cancel-button{display:none}
.btn-limpiar{border:0;background:#f1edfb;color:var(--suave);border-radius:12px;
  width:36px;height:36px;font-size:1rem}

/* Categorías */
.chips{display:flex;gap:8px;overflow-x:auto;padding:14px 2px 6px;scrollbar-width:none}
.chips::-webkit-scrollbar{display:none}
.chip{flex:0 0 auto;border:1.5px solid var(--borde);background:#fff;color:var(--texto);
  border-radius:999px;padding:8px 14px;font-size:.88rem;font-weight:600;white-space:nowrap}
.chip.activo{background:var(--texto);color:#fff;border-color:var(--texto)}

.contador{color:var(--suave);font-size:.85rem;margin:8px 4px}

/* Tarjetas de producto */
.tarjeta{background:var(--tarjeta);border-radius:20px;padding:14px 14px 12px;margin-bottom:12px;
  box-shadow:0 4px 18px -8px rgba(31,21,52,.18);border:1px solid var(--borde);
  animation:aparecer .25s ease both}
@keyframes aparecer{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.t-arriba{display:flex;gap:12px;align-items:flex-start}
.t-icono{font-size:1.5rem;width:46px;height:46px;flex:0 0 46px;border-radius:14px;
  background:linear-gradient(135deg,#efe9ff,#ffe8f3);display:grid;place-items:center}
.t-nombre{font-weight:700;font-size:1.05rem;line-height:1.25}
.t-meta{display:flex;gap:6px;margin-top:4px;flex-wrap:wrap}
.etiqueta{font-size:.75rem;font-weight:700;border-radius:8px;padding:2px 8px;
  background:#f1edfb;color:var(--violeta)}
.etiqueta.gris{background:#f3f4f6;color:#4b5563}
.btn-editar{margin-left:auto;border:0;background:#f6f3ff;border-radius:12px;width:38px;
  height:38px;flex:0 0 38px;font-size:1rem}
.precios{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:8px;
  margin-top:12px}
.precio{border-radius:14px;padding:8px 10px;background:#f8f7fc}
.precio small{display:block;font-size:.72rem;font-weight:700;color:var(--suave);
  text-transform:uppercase;letter-spacing:.04em}
.precio b{font-size:1.15rem;font-weight:800}
.precio.principal{background:linear-gradient(135deg,#ecfdf5,#d1fae5)}
.precio.principal b{color:var(--verde);font-size:1.45rem}
.precio.frio{background:#e0f2fe}.precio.frio b{color:var(--celeste)}
.sin-precio{color:#b45309;font-weight:700;font-size:.9rem;margin-top:10px}

.vacio{text-align:center;padding:40px 20px;color:var(--suave)}
.vacio .grande{font-size:3rem}

/* Barra inferior */
.barra{position:fixed;left:0;right:0;bottom:0;z-index:50;display:flex;gap:10px;
  padding:10px 16px calc(10px + env(safe-area-inset-bottom));
  background:rgba(255,255,255,.92);backdrop-filter:blur(10px);border-top:1px solid var(--borde)}
.barra button{flex:1;border:0;border-radius:16px;padding:13px 4px;font-weight:700;
  font-size:.9rem;white-space:nowrap;background:transparent;color:var(--suave)}
.barra button.activo{background:linear-gradient(135deg,var(--violeta),var(--fucsia));color:#fff;
  box-shadow:0 8px 20px -8px rgba(219,39,119,.6)}

/* Actualizar */
.panel{background:#fff;border-radius:22px;padding:18px;margin-top:-34px;position:relative;
  z-index:5;box-shadow:0 12px 30px -12px rgba(91,33,182,.3);border:1px solid var(--borde)}
.panel h2{font-size:1.15rem;font-weight:800;margin:0 0 12px}
.form-label,.lbl{font-weight:700;font-size:.88rem;color:var(--texto);margin-bottom:6px}
.form-control,.selectize-input{border-radius:14px!important;padding:12px 14px!important;
  font-size:1rem!important;border:1.5px solid var(--borde)!important;box-shadow:none!important}
.form-control:focus,.selectize-input.focus{border-color:var(--fucsia)!important}
.selectize-dropdown{border-radius:14px;font-size:1rem}
.selectize-dropdown .optgroup-header{font-weight:800;color:var(--violeta)}
.shiny-input-container{width:100%!important;margin-bottom:14px}

#modo .shiny-options-group{display:flex;background:#f1edfb;border-radius:16px;padding:4px;gap:4px}
#modo .radio-inline{flex:1;margin:0;padding:0;cursor:pointer}
#modo input[type=radio]{display:none}
#modo .radio-inline span{display:block;text-align:center;padding:10px 4px;border-radius:12px;
  font-weight:700;font-size:.92rem;color:var(--suave)}
#modo input[type=radio]:checked+span{background:#fff;color:var(--violeta);
  box-shadow:0 4px 12px -6px rgba(91,33,182,.5)}
#modo .control-label{display:none}

.campos{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.campo{margin-bottom:4px}
.precio-wrap{display:flex;align-items:center;border:1.5px solid var(--borde);border-radius:14px;
  padding-left:12px;background:#fff}
.precio-wrap:focus-within{border-color:var(--fucsia)}
.precio-wrap .pref{color:var(--suave);font-weight:700}
.precio-wrap input::placeholder{color:#c9c2dc;font-weight:600}
.precio-wrap input{border:0!important;font-size:1.15rem!important;font-weight:700;
  padding:12px 10px!important}
.actual{background:#f8f7fc;border-radius:16px;padding:12px;margin-bottom:14px}
.actual .t-nombre{font-size:1rem}
.ayuda{font-size:.8rem;color:var(--suave);margin:6px 2px 14px}

.btn-principal{width:100%;border:0;border-radius:16px;padding:15px;font-weight:800;
  font-size:1.05rem;color:#fff;margin-top:8px;
  background:linear-gradient(135deg,var(--violeta),var(--fucsia))}
.btn-principal:active{transform:scale(.98)}
.cambios{width:100%;font-size:.95rem}
.cambios td{padding:6px 4px;border-bottom:1px solid var(--borde)}
.cambios .antes{color:#9ca3af;text-decoration:line-through}
.cambios .despues{color:var(--verde);font-weight:800}
.modal-content{border-radius:22px;border:0}
.modal-footer .btn{border-radius:14px;padding:10px 18px;font-weight:700}
.error-inicio{background:#fef2f2;color:#991b1b;border-radius:18px;padding:16px;margin-top:-30px;
  position:relative}
#shiny-notification-panel{top:12px!important;bottom:auto!important;left:50%!important;right:auto!important;
  transform:translateX(-50%);width:calc(100% - 24px)!important;max-width:536px!important;padding:0!important}
.shiny-notification{margin:0 0 8px;box-shadow:0 10px 30px -10px rgba(0,0,0,.35)}
.shiny-notification{border-radius:16px;font-weight:600;font-size:1rem;opacity:1}
"""

JS = """
document.addEventListener('click', function(e){
  var b = e.target.closest('[data-nav]');
  if(b){ marcarNav(b.dataset.nav); Shiny.setInputValue('nav_to', b.dataset.nav, {priority:'event'}); window.scrollTo({top:0}); }
  var c = e.target.closest('[data-cat]');
  if(c){ Shiny.setInputValue('cat', c.dataset.cat, {priority:'event'}); }
  var ed = e.target.closest('[data-editar]');
  if(ed){ marcarNav('actualizar'); Shiny.setInputValue('editar_fila', ed.dataset.editar, {priority:'event'}); window.scrollTo({top:0}); }
  if(e.target.closest('#limpiar')){ var q=document.getElementById('q'); q.value=''; $(q).trigger('change'); q.focus(); }
});
function marcarNav(id){
  document.querySelectorAll('[data-nav]').forEach(function(x){ x.classList.toggle('activo', x.dataset.nav===id); });
}
document.addEventListener('keydown', function(e){
  if(e.key==='Enter' && e.target.id==='q'){ e.target.blur(); }
});
$(document).on('shiny:connected', function(){
  Shiny.addCustomMessageHandler('candado', function(ok){
    var f = document.getElementById('formulario'); if(f){ f.style.display = ok ? '' : 'none'; }
  });
  try{
    var n = localStorage.getItem('nombre_trabajador');
    var el = document.getElementById('trabajador');
    if(n && el){ el.value = n; $(el).trigger('change'); }
    if(el){ el.addEventListener('input', function(){ localStorage.setItem('nombre_trabajador', el.value); }); }
  }catch(err){}
});
"""


# ---------------------------------------------------------------------------
# Piezas de interfaz
# ---------------------------------------------------------------------------
def campo_precio(id_, etiqueta, icono_, valor="", ejemplo="N.A."):
    return ui.div(
        ui.tags.label(f"{icono_} {etiqueta}", class_="lbl", **{"for": id_}),
        ui.div(
            ui.span("S/", class_="pref"),
            ui.tags.input(type="text", id=id_, value=valor, inputmode="decimal",
                          placeholder=ejemplo, autocomplete="off", class_="form-control"),
            class_="precio-wrap",
        ),
        class_="campo",
    )


def tarjeta(d: dict, con_editar: bool = True):
    bloques = []
    for col, etiqueta, ic, *_ in precios_de(d["cat"]):
        v = d[col]
        if sin_precio(v):
            continue
        clase = "precio principal" if col == "Precio Normal" else (
            "precio frio" if "Helada" in col else "precio")
        bloques.append(ui.div(ui.tags.small(f"{ic} {etiqueta}"), ui.tags.b(precio_bonito(v)),
                              class_=clase))
    meta = [ui.span(d["Tamaño"], class_="etiqueta")] if d["Tamaño"] else []
    meta.append(ui.span(d["cat"], class_="etiqueta gris"))
    return ui.div(
        ui.div(
            ui.div(icono(d["cat"]), class_="t-icono"),
            ui.div(ui.div(d["Producto"], class_="t-nombre"), ui.div(*meta, class_="t-meta")),
            ui.tags.button("✏️", class_="btn-editar", title="Actualizar precio",
                           **{"data-editar": str(d["fila"])}) if con_editar else None,
            class_="t-arriba",
        ),
        ui.div(*bloques, class_="precios") if bloques
        else ui.div("⚠️ Sin precio registrado. Consulta con el encargado.", class_="sin-precio"),
        class_="tarjeta",
    )


pantalla_buscar = ui.div(
    ui.div(
        ui.div(
            ui.span("🔍", style="font-size:1.2rem"),
            ui.tags.input(type="search", id="q", placeholder="Busca un producto…",
                          autocomplete="off", autocapitalize="off", spellcheck="false",
                          enterkeyhint="search"),
            ui.tags.button("✕", id="limpiar", class_="btn-limpiar", type="button"),
            class_="caja-busqueda",
        ),
        class_="buscador",
    ),
    ui.output_ui("chips"),
    ui.output_ui("resultados"),
)

pantalla_actualizar = ui.div(
    ui.div(
        ui.output_ui("candado"),
        ui.div(
            ui.input_text("trabajador", "👤 Tu nombre", placeholder="Ej.: Rosa"),
            ui.input_radio_buttons("modo", None,
                                   {"cambiar": "✏️ Cambiar precio", "nuevo": "➕ Producto nuevo"},
                                   inline=True),
            ui.div(style="height:14px"),
            ui.panel_conditional(
                "input.modo === 'cambiar'",
                ui.input_selectize("prod_sel", "Producto", choices=[],
                                   options={"placeholder": "Escribe para buscar…"}),
                ui.output_ui("editor"),
            ),
            ui.panel_conditional(
                "input.modo === 'nuevo'",
                ui.input_selectize("n_cat", "Categoría", choices=[],
                                   options={"create": True,
                                            "placeholder": "Elige o escribe una nueva"}),
                ui.input_text("n_producto", "Nombre del producto",
                              placeholder="Ej.: Inca Cola Zero"),
                ui.input_text("n_tamano", "Tamaño", placeholder="Ej.: 500ml, 1.0LT, 1 unid"),
                ui.output_ui("campos_nuevo"),
                ui.input_action_button("agregar", "➕ Agregar producto", class_="btn-principal"),
            ),
            id="formulario",
            style="display:none" if CLAVE else None,
        ),
        class_="panel",
    ),
)

app_ui = ui.page_fluid(
    ui.head_content(
        ui.tags.meta(name="viewport",
                     content="width=device-width, initial-scale=1, viewport-fit=cover"),
        ui.tags.meta(name="theme-color", content="#5b21b6"),
        ui.tags.link(rel="manifest", href="manifest.json"),
        ui.tags.link(rel="icon", type="image/png", href="favicon.png"),
        ui.tags.link(rel="apple-touch-icon", href="apple-touch-icon.png"),
        ui.tags.meta(name="mobile-web-app-capable", content="yes"),
        ui.tags.meta(name="apple-mobile-web-app-capable", content="yes"),
        ui.tags.meta(name="apple-mobile-web-app-status-bar-style", content="black-translucent"),
        ui.tags.meta(name="apple-mobile-web-app-title", content=NOMBRE_TIENDA),
        ui.tags.title(f"{NOMBRE_TIENDA} · Precios"),
        ui.tags.link(rel="preconnect", href="https://fonts.googleapis.com"),
        ui.tags.link(rel="stylesheet", href="https://fonts.googleapis.com/css2?"
                     "family=Plus+Jakarta+Sans:wght@400;600;700;800&display=swap"),
        ui.tags.style(CSS),
        ui.tags.script(HTML(JS)),
    ),
    ui.div(
        ui.h1(f"🛒 {NOMBRE_TIENDA}"),
        ui.output_ui("subtitulo"),
        ui.input_action_button("recargar", "↻", class_="btn-recargar", title="Recargar precios"),
        class_="cabecera",
    ),
    ui.output_ui("aviso_error"),
    ui.navset_hidden(
        ui.nav_panel(None, pantalla_buscar, value="buscar"),
        ui.nav_panel(None, pantalla_actualizar, value="actualizar"),
        id="pestanas",
    ),
    ui.div(
        ui.tags.button("🔎 Precios", class_="activo", **{"data-nav": "buscar"}),
        ui.tags.button("✏️ Actualizar Precios", **{"data-nav": "actualizar"}),
        class_="barra",
    ),
)


# ---------------------------------------------------------------------------
# Servidor
# ---------------------------------------------------------------------------
def server(input, output, session):
    datos = reactive.value([])
    version = reactive.value(-1)
    hora = reactive.value("")
    categoria = reactive.value("Todas")
    desbloqueado = reactive.value(not CLAVE)
    pendiente = reactive.value(None)

    def refrescar(forzar=False):
        try:
            d, v, h = obtener_datos(forzar)
        except Exception as e:
            ui.notification_show(f"No pude leer la hoja: {e}", type="error", duration=6)
            return
        if v != version.get():
            datos.set(d)
            version.set(v)
        hora.set(h)

    # Revisa cambios cada cierto tiempo (precios que otro trabajador actualizó)
    @reactive.effect
    def _auto():
        reactive.invalidate_later(SEGUNDOS_CACHE)
        refrescar()

    @reactive.effect
    @reactive.event(input.recargar)
    def _recargar():
        refrescar(forzar=True)
        ui.notification_show("Precios recargados ✨", duration=2)

    # ---- navegación ---------------------------------------------------------
    @reactive.effect
    @reactive.event(input.nav_to)
    def _nav():
        ui.update_navset("pestanas", selected=input.nav_to())

    @reactive.effect
    @reactive.event(input.editar_fila)
    def _editar_desde_tarjeta():
        ui.update_navset("pestanas", selected="actualizar")
        ui.update_radio_buttons("modo", selected="cambiar")
        ui.update_selectize("prod_sel", selected=str(input.editar_fila()))

    @reactive.effect
    @reactive.event(input.cat)
    def _cat():
        categoria.set(input.cat())

    # ---- cabecera -----------------------------------------------------------
    @render.ui
    def subtitulo():
        n = len(datos())
        extra = f" · actualizado {hora()}" if hora() else ""
        modo = " · MODO PRUEBA" if ALMACEN and ALMACEN.modo == "local" else ""
        return ui.p(f"Consulta de precios · {n} productos{extra}{modo}")

    @render.ui
    def aviso_error():
        if ERROR_INICIO:
            return ui.div(ui.tags.b("⚠️ No hay conexión con la hoja de precios"),
                          ui.div(ERROR_INICIO, style="font-size:.9rem;margin-top:4px"),
                          class_="error-inicio")
        return None

    # ---- búsqueda -----------------------------------------------------------
    def categorias():
        vistos = {}
        for d in datos():
            vistos.setdefault(normalizar(d["cat"]), d["cat"])
        return sorted(vistos.values(), key=normalizar)

    @render.ui
    def chips():
        actual = categoria()
        botones = [ui.tags.button("✨ Todas", class_="chip" + (" activo" if actual == "Todas" else ""),
                                  **{"data-cat": "Todas"})]
        for c in categorias():
            botones.append(ui.tags.button(
                f"{icono(c)} {c}",
                class_="chip" + (" activo" if normalizar(c) == normalizar(actual) else ""),
                **{"data-cat": c}))
        return ui.div(*botones, class_="chips")

    @render.ui
    def resultados():
        if ERROR_INICIO:
            return None
        q = normalizar(input.q() or "")
        palabras = q.split()
        cat = categoria()
        lista = [d for d in datos()
                 if (cat == "Todas" or normalizar(d["cat"]) == normalizar(cat))
                 and all(p in d["clave"] for p in palabras)]
        if palabras:  # primero los que empiezan con lo buscado
            lista.sort(key=lambda d: (not d["nombre_n"].startswith(palabras[0]), d["nombre_n"]))

        if not datos():
            return ui.div(ui.div("⏳", class_="grande"), ui.p("Cargando precios…"), class_="vacio")
        if not lista:
            return ui.div(ui.div("🤔", class_="grande"),
                          ui.p(ui.tags.b("No encontré ese producto")),
                          ui.p("Prueba con otra palabra o agrégalo en «Actualizar Precios»."),
                          class_="vacio")
        total = len(lista)
        texto = f"{total} resultado{'s' if total != 1 else ''}"
        if total > MAX_RESULTADOS:
            texto += f" · mostrando {MAX_RESULTADOS}, escribe más para afinar"
        return TagList(ui.div(texto, class_="contador"),
                       *[tarjeta(d) for d in lista[:MAX_RESULTADOS]])

    # ---- clave opcional -----------------------------------------------------
    @render.ui
    def candado():
        if desbloqueado():
            return None
        return TagList(
            ui.h2("🔒 Ingresa la clave"),
            ui.p("Solo el personal autorizado puede cambiar precios.", class_="ayuda"),
            ui.input_password("clave", None, placeholder="Clave"),
            ui.input_action_button("entrar", "Entrar", class_="btn-principal"),
        )

    @reactive.effect
    @reactive.event(input.entrar)
    async def _entrar():
        if (input.clave() or "").strip() == CLAVE:
            desbloqueado.set(True)
            await session.send_custom_message("candado", True)
        else:
            ui.notification_show("Clave incorrecta", type="error", duration=3)

    # ---- opciones de los selectores ------------------------------------------
    @reactive.effect
    def _opciones():
        grupos: dict[str, dict[str, str]] = {}
        for d in sorted(datos(), key=lambda x: (normalizar(x["cat"]), x["nombre_n"])):
            etiqueta = d["Producto"] + (f" · {d['Tamaño']}" if d["Tamaño"] else "")
            grupos.setdefault(f"{icono(d['cat'])} {d['cat']}", {})[str(d["fila"])] = etiqueta
        with reactive.isolate():
            sel = input.prod_sel()
            cat_sel = input.n_cat()
        ui.update_selectize("prod_sel", choices={"": "", **grupos}, selected=sel or "")
        cats = categorias()
        if cat_sel and cat_sel not in cats:
            cats.append(cat_sel)
        ui.update_selectize("n_cat", choices=[""] + cats, selected=cat_sel or "")

    def producto_por_fila(fila):
        for d in datos():
            if str(d["fila"]) == str(fila):
                return d
        return None

    # ---- cambiar precio -------------------------------------------------------
    @render.ui
    def editor():
        d = producto_por_fila(input.prod_sel())
        if not d:
            return ui.div("Elige un producto para ver y cambiar sus precios.", class_="ayuda")
        return TagList(
            ui.div(ui.tags.small("PRECIOS ACTUALES", style="font-weight:800;color:#6b6385"),
                   tarjeta(d, con_editar=False), class_="actual"),
            ui.div(*[campo_precio(p[3], p[1], p[2], valor_en_campo(d[p[0]]),
                                  "0,00" if i == 0 else "N.A.") for i, p in enumerate(precios_de(d["cat"]))],
                   class_="campos"),
            ui.div("Puedes escribir 2.50 o 2,50. Deja vacío lo que no aplica.", class_="ayuda"),
            ui.input_action_button("guardar", "💾 Guardar cambios", class_="btn-principal"),
        )

    def nombre_trabajador():
        n = (input.trabajador() or "").strip()
        if not n:
            ui.notification_show("Escribe tu nombre arriba antes de guardar 👤",
                                 type="warning", duration=4)
        return n

    def tabla_cambios(filas):
        return ui.tags.table(
            *[ui.tags.tr(ui.tags.td(campo), ui.tags.td(antes, class_="antes"),
                         ui.tags.td("→"), ui.tags.td(despues, class_="despues"))
              for campo, antes, despues in filas],
            class_="cambios")

    @reactive.effect
    @reactive.event(input.guardar)
    def _guardar():
        d = producto_por_fila(input.prod_sel())
        if not d or not nombre_trabajador():
            return
        nuevos, cambios = [], []
        visibles = {p[0] for p in precios_de(d["cat"])}
        for col, etiqueta, ic, id_e, _ in PRECIOS:
            antes = d[col]
            if col not in visibles:  # campo oculto: se deja como está en la hoja
                nuevos.append(antes)
                continue
            if col == "Precio Normal" and not es_bebida(d["cat"]):
                etiqueta = "Individual"
            vacio = "" if col == "Precio Normal" else "N.A."
            nuevo = precio_para_hoja(input[id_e]() or "", vacio)
            nuevos.append(nuevo)
            if normalizar(nuevo) != normalizar(antes) and not (sin_precio(nuevo) and sin_precio(antes)):
                cambios.append((f"{ic} {etiqueta}", antes or "—", nuevo or "—"))
        if not cambios:
            ui.notification_show("No hay cambios que guardar", duration=3)
            return
        pendiente.set({"tipo": "cambio", "d": d, "nuevos": nuevos, "cambios": cambios})
        ui.modal_show(ui.modal(
            ui.p(ui.tags.b(d["Producto"]), f" · {d['Tamaño']}"),
            tabla_cambios(cambios),
            title="¿Confirmas el cambio?",
            footer=TagList(ui.modal_button("Cancelar"),
                           ui.input_action_button("confirmar", "Sí, guardar",
                                                  class_="btn btn-success")),
            easy_close=True,
        ))

    # ---- producto nuevo -------------------------------------------------------
    @render.ui
    def campos_nuevo():
        cat = input.n_cat() or ""
        campos = precios_de(cat)
        with reactive.isolate():  # conserva lo ya escrito si cambia la categoría
            previos = {p[4]: (input[p[4]]() if p[4] in input else "") or "" for p in campos}
        tipo = ("🥤 Bebida: precio normal, helada y packs." if es_bebida(cat)
                else "📦 Producto: precio individual y precio pack.") if cat else \
            "Elige la categoría para ver los precios que aplican."
        return TagList(
            ui.div(tipo, class_="ayuda", style="margin-top:0"),
            ui.div(*[campo_precio(p[4], p[1], p[2], previos[p[4]],
                                  "0,00" if i == 0 else "N.A.") for i, p in enumerate(campos)],
                   class_="campos"),
            ui.div("Deja vacío lo que no aplica (quedará como N.A.).", class_="ayuda"),
        )

    @reactive.effect
    @reactive.event(input.agregar)
    def _agregar():
        if not nombre_trabajador():
            return
        cat = (input.n_cat() or "").strip()
        prod = (input.n_producto() or "").strip()
        tam = (input.n_tamano() or "").strip()
        normal = precio_para_hoja(input.n_normal() or "", "")
        campos = precios_de(cat)
        faltan = [n for n, v in (("categoría", cat), ("nombre", prod), ("tamaño", tam),
                                 (f"precio {campos[0][1].lower()}", normal)) if not v]
        if faltan:
            ui.notification_show("Falta: " + ", ".join(faltan), type="warning", duration=4)
            return
        for d in datos():
            if d["nombre_n"] == normalizar(prod) and normalizar(d["Tamaño"]) == normalizar(tam):
                ui.notification_show("Ese producto ya existe. Cámbialo desde «Cambiar precio».",
                                     type="warning", duration=5)
                return
        visibles = {p[0]: p for p in campos}
        valores = [cat, prod, tam, normal] + [
            precio_para_hoja(input[p[4]]() or "") if p[0] in visibles else "N.A."
            for p in PRECIOS[1:]]
        pendiente.set({"tipo": "nuevo", "valores": valores})
        filas = [(f"{visibles[p[0]][2]} {visibles[p[0]][1]}", "", v)
                 for p, v in zip(PRECIOS, valores[3:]) if p[0] in visibles and not sin_precio(v)]
        ui.modal_show(ui.modal(
            ui.p(ui.tags.b(prod), f" · {tam} · {icono(cat)} {cat}"),
            tabla_cambios(filas),
            title="¿Agregar este producto?",
            footer=TagList(ui.modal_button("Cancelar"),
                           ui.input_action_button("confirmar", "Sí, agregar",
                                                  class_="btn btn-success")),
            easy_close=True,
        ))

    # ---- confirmación (escribe en la hoja) -------------------------------------
    @reactive.effect
    @reactive.event(input.confirmar)
    def _confirmar():
        p = pendiente.get()
        if not p or ALMACEN is None:
            return
        quien = (input.trabajador() or "").strip()
        ahora = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
        try:
            if p["tipo"] == "cambio":
                d = p["d"]
                fila = ALMACEN.ubicar_fila(d["fila"], d["Producto"], d["Tamaño"])
                ALMACEN.actualizar_precios(fila, p["nuevos"])
                ALMACEN.registrar([[ahora, quien, "Cambio de precio", d["Producto"], d["Tamaño"],
                                    c, a, n] for c, a, n in p["cambios"]])
                mensaje = f"✅ Precio de {d['Producto']} actualizado"
            else:
                v = p["valores"]
                ALMACEN.agregar_producto(v)
                ALMACEN.registrar([[ahora, quien, "Producto nuevo", v[1], v[2],
                                    "Precio Normal", "", v[3]]])
                mensaje = f"✅ {v[1]} agregado"
                for id_ in ["n_producto", "n_tamano"] + [x[4] for x in PRECIOS]:
                    ui.update_text(id_, value="")
        except Exception as e:
            ui.modal_remove()
            ui.notification_show(f"No se pudo guardar: {e}", type="error", duration=8)
            return
        pendiente.set(None)
        ui.modal_remove()
        refrescar(forzar=True)
        ui.notification_show(mensaje, type="message", duration=4)


app = App(app_ui, server, static_assets=CARPETA_WWW)
