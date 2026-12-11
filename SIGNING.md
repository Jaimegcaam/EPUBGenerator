# Firma del instalador de Windows (gratis con SignPath)

[SignPath Foundation](https://signpath.org/) firma gratis el software de código abierto. El workflow
`release.yml` ya incluye los pasos de firma; se activan solos cuando existan los datos de abajo.

## 1. Solicitar la firma
1. Entra en https://signpath.org/ → *Apply for free code signing* (Foundation / Open Source).
2. Rellena el formulario con:
   - Proyecto: **EPUBGenerator**, repositorio https://github.com/Jaimegcaam/EPUBGenerator
   - Licencia: **MIT** (ya está en `LICENSE`)
   - Descripción: aplicación de escritorio que convierte novelas web en EPUB.
3. Espera la respuesta por correo. La aprobación la decide SignPath y puede tardar.

## 2. Configurar el proyecto en SignPath (cuando te aprueben)
- Crea el proyecto con *slug* `EPUBGenerator`.
- Crea la *signing policy* con *slug* `release-signing`.
- Crea la *artifact configuration*: un ZIP que contiene el archivo `EPUBGenerator-Setup.exe`, firmado con Authenticode.
- Conecta el repositorio de GitHub (*trusted build system* de GitHub Actions).

## 3. Activarlo en GitHub (Settings → Secrets and variables → Actions)
- Variable (pestaña *Variables*): `SIGNPATH_ORGANIZATION_ID` = el ID de tu organización en SignPath.
- Secreto (pestaña *Secrets*): `SIGNPATH_API_TOKEN` = un token de API creado en SignPath.

A partir de ahí, cada etiqueta `v*` genera el instalador de Windows ya firmado. Mientras no existan esos datos,
el workflow sigue publicando el instalador sin firmar, como hasta ahora.

Nota: aun firmado, SmartScreen puede avisar durante un tiempo hasta que el instalador acumule descargas.
