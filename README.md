# EPUBGenerator

Convierte una novela publicada en una web en un libro EPUB para tu lector o móvil. Pegas la dirección, revisas cómo quedaría y descargas. Opcionalmente te lo envía por correo.

> Úsalo solo con contenido que tengas derecho a copiar. Quien lo use es responsable de respetar los derechos de autor y las condiciones de cada web.

## Instalar

Descarga el instalador desde la sección **[Releases](../../releases/latest)** de este repositorio:

| Sistema | Archivo |
|---|---|
| Windows 10/11 | `EPUBGenerator-Setup.exe` (doble clic y «Siguiente») |
| Mac con chip Apple (M1, M2…) | `EPUBGenerator-mac-apple-silicon.dmg` |
| Mac con procesador Intel | `EPUBGenerator-mac-intel.dmg` |

- **Windows:** si aparece «Windows protegió su PC», pulsa *Más información → Ejecutar de todas formas* (la app aún no está firmada digitalmente).
- **Mac:** abre el `.dmg` y arrastra EPUBGenerator a *Aplicaciones*. La primera vez, clic derecho sobre la app → *Abrir*.
- No hace falta instalar nada más. Si no tienes Chrome ni Edge, la primera vez la app descarga su propio navegador (unos minutos).

Las **actualizaciones** te las avisa la propia app al abrirla: pulsa *Actualizar ahora*.

## Cómo se usa

0. **O explora el catálogo.** En *Explorar* eliges una web (TuNovelaLigera en español; Royal Road, NovelFull, FreeWebNovel y Scribble Hub en inglés) y te mueves por sus secciones (populares, recientes…), géneros y búsqueda, con «Cargar más». Las webs están en [catalog.json](catalog.json).
1. **Pega la dirección** de la página donde aparece la lista de capítulos y pulsa *Buscar capítulos*. Todo el trabajo se hace en segundo plano; solo verás la app.
2. **Revisa** antes de empezar (y cancela si no te convence):
   - La lista de capítulos, con avisos de títulos repetidos o saltos de numeración. *Invertir orden* si está al revés; desmarca los que no quieras.
   - Pulsa un capítulo para ver su texto tal como quedará. *Probar 3 capítulos* revisa el primero, uno del medio y el último.
   - **Portada, título, autor y web de origen** detectados de la página; puedes cambiarlos (la portada, desde una imagen de tu ordenador). La portada y la web de origen quedan dentro del EPUB.
3. **Crear EPUB.** El libro entra en la cola de **Descargas**: puedes añadir más novelas sin esperar. Se descargan varias a la vez (una por web, para respetar el límite de cada sitio) y, si una web te frena, la app espera y reintenta sola. Al terminar, el libro está en `Documentos/EPUBGenerator`; desde Descargas puedes *Abrir carpeta*, *Guardar una copia…* o **enviarlo por correo**.

### Si algo falla, no se empieza de cero
Cada capítulo descargado se guarda al momento. Si un capítulo falla, la web te frena, cancelas o cierras la app, en la pantalla de inicio aparece **Descargas sin terminar** con el botón *Continuar*: solo se descarga lo que falta.

### Enviar por correo
Pulsa *Ajustes de correo* e indica tu dirección y una **contraseña de aplicación** (una clave especial que creas en tu cuenta de Gmail, Outlook, iCloud o Yahoo; la app te enlaza la página). Tus datos se guardan en el llavero de tu ordenador y el correo sale directamente de tu cuenta. Puedes enviarlo también a tu Kindle. Límite: unos 18 MB por libro.

### Si la web pide una verificación
La app lee las webs con un navegador que mantiene escondido (fuera de pantalla), y la mayoría de comprobaciones anti-robots las pasa sola. Si una no pasa en unos segundos, la ventana aparece delante para que la resuelvas, y se esconde sola al terminar. Lo mismo ocurre con *Corregir lista* / *Corregir texto* (haces clic sobre el elemento correcto de la página).

## Para quien publica versiones

1. Sube el código a un repositorio de GitHub.
2. Crea una etiqueta y súbela: `git tag v1.0.1 && git push origin v1.0.1`.
3. El workflow **Build apps** ([.github/workflows/release.yml](.github/workflows/release.yml)) ejecuta las pruebas, compila Windows, Mac Apple y Mac Intel, y publica una *Release* con los instaladores. Las apps ya instaladas detectan la nueva versión por sí solas.

## Para desarrolladores

```
main.py            Aplicación de escritorio (ventana nativa con pywebview)
server.py          Servidor local (Flask, solo 127.0.0.1) y rutas /api
workflows.py       Pasos que corren en el navegador: analizar, probar, elegir, descargar
detect.py          Detección de capítulos, paginación, texto, título/autor, portada y web
web_to_epub.py     Lectura de páginas, validación del texto y escritura del EPUB
browser.py         Navegador (Playwright) en segundo plano; con ventana solo si hace falta
jobstore.py        Descargas guardadas en disco (para continuar)
mailer.py          Envío por correo (SMTP)
updater.py         Búsqueda e instalación de nuevas versiones en GitHub Releases
paths.py           Dónde se guardan los datos de cada usuario
static/            Interfaz (HTML, CSS, JS sin dependencias)
packaging/         PyInstaller, instalador de Windows (Inno Setup), icono
legacy/            Versión antigua con extensión de Chrome (ya no se usa)
```

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-build.txt
.venv/bin/python main.py                       # ventana de escritorio
.venv/bin/python server.py                     # modo desarrollo, en el navegador
.venv/bin/python -m unittest discover -p "test_*.py"
.venv/bin/python -m PyInstaller packaging/EPUBGenerator.spec   # genera dist/
```

Datos de usuario: `%APPDATA%\EPUBGenerator` (Windows) o `~/Library/Application Support/EPUBGenerator` (Mac); se cambian con `EPUBGEN_DATA_DIR`. Los libros, con `EPUBGEN_OUTPUT_DIR`.
