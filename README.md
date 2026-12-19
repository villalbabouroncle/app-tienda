# Precios de la tienda (Shiny para Python)

App web para que el personal consulte precios desde el celular y, si hace falta, cambie un precio o agregue un producto. Lee y escribe directamente en la hoja **TIENDA - PRECIOS** (pestaña `Base Tienda`) de Google Sheets.

Archivos: `app.py`, `requirements.txt` y `.gitignore`.

## Qué hace

- **Precios**: buscador al instante (no distingue tildes ni mayúsculas, "anis" encuentra "Anís"), filtros por categoría y tarjetas con precio normal, helada, pack y pack helada. Solo muestra los precios que existen.
- **Actualizar Precios**: el trabajador pone su nombre una vez (el celular lo recuerda), elige el producto y cambia los precios. Antes de guardar aparece una confirmación con el antes y el después. También permite agregar productos nuevos y avisa si ya existe uno con el mismo nombre y tamaño.
- El lápiz ✏️ de cada tarjeta lleva directo a editar ese producto.
- Cada cambio queda registrado en una pestaña nueva llamada `Historial` (fecha, trabajador, producto, precio anterior y nuevo). La app la crea sola la primera vez.
- Los celulares se actualizan solos cada 45 segundos, y el botón ↻ recarga en el momento.

## 1. Conectar la app con Google Sheets (una sola vez)

La app necesita una "cuenta de servicio" de Google para poder escribir en la hoja.

1. Entra a https://console.cloud.google.com y crea un proyecto (por ejemplo, "precios-tienda").
2. En **APIs y servicios > Biblioteca**, busca **Google Sheets API** y actívala.
3. En **APIs y servicios > Credenciales**, crea una **Cuenta de servicio**. No necesita roles.
4. Entra a la cuenta creada, pestaña **Claves > Agregar clave > Crear clave nueva > JSON**. Se descarga un archivo `.json`.
5. Abre ese archivo, copia el correo que figura en `client_email` (termina en `iam.gserviceaccount.com`) y **comparte la hoja de Google con ese correo como Editor**.

## 2. Probar en tu computadora

```bash
pip install -r requirements.txt
# copia el .json descargado a esta carpeta con el nombre credentials.json
shiny run app.py
```

## 3. Publicar en Posit Connect Cloud

1. Sube `app.py`, `requirements.txt` y `.gitignore` a un repositorio de GitHub. **Nunca subas el archivo .json** (el `.gitignore` ya lo excluye).
2. En Posit Connect Cloud, publica desde el repositorio eligiendo `app.py` como archivo principal.
3. En **Variables / Secrets**, agrega:
   - `GOOGLE_SERVICE_ACCOUNT_JSON`: pega el contenido completo del archivo `.json`.
   - `NOMBRE_TIENDA` (opcional): el nombre que aparece arriba, por ejemplo `Minimarket Rosita`.
   - `CLAVE_ACTUALIZAR` (opcional): si la defines, la pestaña "Actualizar Precios" pide esa clave antes de dejar editar. Si no la pones, cualquiera con el enlace puede cambiar precios.
4. Comparte el enlace con el personal. En el celular pueden usar "Agregar a pantalla de inicio" para tenerlo como una app.

## Notas

- Los precios se guardan con el formato que ya usa la hoja (`2,50`). El trabajador puede escribir `2.5` o `2,50`; si deja una casilla vacía, queda `N.A.`. También acepta textos como `27 y 50`.
- Si alguien ordena la hoja a mano mientras otro edita, la app vuelve a ubicar el producto por nombre y tamaño antes de guardar.
- Productos sin precio normal aparecen con el aviso "Sin precio registrado".
- Otras variables disponibles: `SHEET_ID`, `HOJA` (por defecto `Base Tienda`) y `SEGUNDOS_CACHE` (por defecto 45).
