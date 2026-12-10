# SPEC — Publicador de clips a Instagram, YouTube Shorts y TikTok

Fecha: 2026-12-09 · Estado: borrador v2 (corregido con la documentación oficial vigente al 2026-12-09)

## 1. Objetivo

Una app local de un solo usuario. Subís un clip ya editado, escribís un texto, y la app lo publica en **Instagram (Reels)**, **YouTube (Shorts)** y **TikTok**, al instante o en una fecha y hora programadas. Muestra el estado de cada red, permite reintentar las que fallaron y guarda un historial.

## 2. Decisiones tomadas

| Tema | Decisión |
|---|---|
| Dónde corre | Local (`http://localhost:8000`). Se piensa en portarla a Vercel u otro hosting más adelante, pero no es parte de la v1. |
| Stack | **Python 3.12 + FastAPI**, **SQLite**, interfaz en una página HTML con JS simple (sin paso de build). `ffprobe` (de FFmpeg) para validar el video. `cloudflared` para el túnel temporal de Instagram. Se arranca con un solo comando. |
| Usuarios | Uno solo (vos). Sin login a la app. |
| Cuentas | Una por red: 1 cuenta de Instagram, 1 canal de YouTube y 1 cuenta de TikTok. |
| Costo | Cero. No se usan servicios pagos. |
| Texto | Un texto base, que se puede ajustar por red antes de publicar. YouTube además pide un título (precargado desde la primera línea del texto). |
| Momento | Publicar al instante, o programar fecha y hora. |
| Programación | Usa la programación de la propia plataforma donde existe (YouTube, con `publishAt`). Donde no existe (Instagram, TikTok), la app publica a la hora indicada si está corriendo; si estaba apagada, publica al volver a abrirse y marca el post como "salió tarde". |
| Video para Instagram | La API de Instagram no recibe el archivo directo: lo descarga desde una URL pública. La app la crea con un túnel temporal, solo para ese archivo y solo mientras Instagram lo procesa (ver §3). |
| TikTok | El video llega como **borrador** a la bandeja de TikTok y lo publicás desde el celular. Si la API no lo permite, **modo manual** (ver §3). |
| Clips típicos | Verticales 9:16, de hasta 3 minutos. |

## 3. Restricciones de cada plataforma (condicionan el diseño)

### Instagram
- Cuenta **profesional (Creator/Business) sin página de Facebook** → se usa la **Instagram API with Instagram Login** (`graph.instagram.com`), que no necesita página de Facebook.
- Permisos: `instagram_business_basic`, `instagram_business_content_publish`.
- La app de Meta puede quedar en **modo desarrollo** si tu cuenta está agregada como tester. Así no hace falta App Review para uso personal.
- **Cómo llega el video:** con Instagram Login, la API solo acepta `video_url`, una URL pública desde donde Meta descarga el video. La subida directa del archivo (resumable, a `rupload.facebook.com`) es solo para apps con Facebook Login for Business, que exige una página de Facebook vinculada. Subir desde instagram.com en el navegador no sirve como referencia: esa es la web propia de Instagram, no la API para apps externas.
- **Túnel temporal (cómo se expone el video sin riesgo):**
  - Un mini servidor aparte (otro puerto, nunca el 8000) sirve un único archivo en una ruta con un token aleatorio largo, por ejemplo `/m/<token>.mp4`. No expone la interfaz, la API, la base de datos ni otros archivos.
  - `cloudflared` (túnel rápido de Cloudflare, gratis y sin cuenta) le da a ese mini servidor una dirección pública `https://<aleatorio>.trycloudflare.com`.
  - El túnel y el mini servidor se abren al empezar la publicación en Instagram y se cierran cuando `status_code` llega a `FINISHED` o `ERROR`, o a los 15 minutos como máximo. El token se invalida al cerrar.
  - Solo responde `GET`/`HEAD` de ese archivo; cualquier otra ruta da 404.
- Flujo de publicación: abrir túnel → crear contenedor `media_type=REELS` con `video_url` → consultar `status_code` cada minuto (máx. 5 min) hasta `FINISHED` → `media_publish` → cerrar túnel.
- Límites: 100 publicaciones por API cada 24 h (consultable en `content_publishing_limit`). Reels de 3 s a 15 min, MP4/MOV, H.264 o HEVC, audio AAC, 23–60 fps, ancho máx. 1920 px, hasta 300 MB.
- La API no tiene programación nativa.

### YouTube (Shorts)
- YouTube Data API v3, permisos `youtube.upload` y `youtube.readonly` (para mostrar el nombre del canal), subida resumable (`videos.insert`).
- Se considera Short si es vertical (o cuadrado) y dura ≤ 3 min. No hace falta un flag; se recomienda agregar `#Shorts` al título o la descripción (opcional y configurable).
- **Sin auditoría:** desde el 2 de noviembre de 2026 los proyectos sin verificar ya no quedan forzados a privado. Los videos pueden salir públicos desde el primer día.
- **Pantalla de consentimiento OAuth:** si queda en modo "Testing", el refresh token vence a los 7 días. Hay que pasarla a "In production" (para uso propio alcanza con aceptar la advertencia de app no verificada).
- Cuota: `videos.insert` tiene su propio cupo, 1 unidad por llamada y 100 subidas por día por proyecto. No es un límite práctico.
- Programación nativa: `status.privacyStatus=private` + `status.publishAt=<fecha ISO>`.

### TikTok
- Content Posting API, permiso `video.upload` (borrador). `video.publish` (directo) queda como opción avanzada, desactivada por defecto.
- **Contexto:** TikTok no aprueba en su revisión apps de uso personal, y no hay presupuesto para servicios pagos. Por eso la app trabaja en el **sandbox** de TikTok: un entorno de prueba donde se pueden autorizar hasta 10 cuentas propias sin revisión. El sandbox no permite publicar videos públicos por API.
- App registrada como **escritorio (Desktop)** en el sandbox: acepta redirect `http://localhost:8000/auth/tiktok/callback` y exige PKCE (S256, `code_challenge` = SHA256 en hex del verificador).
- **Modos, configurables desde los ajustes:**
  1. **Borrador (por defecto):** sube el video a la bandeja de TikTok (`inbox/video/init` + `FILE_UPLOAD` en partes) y lo terminás de publicar desde la app del celular. Hay reportes de que esto funciona en sandbox; se confirma en la Fase 0. Puede que durante las pruebas la cuenta tenga que estar privada.
  2. **Manual (alternativa gratis si el borrador no funciona):** la app no llama a TikTok. Deja el video listo en una carpeta, copia el texto al portapapeles y abre `tiktok.com/upload` en el navegador para subirlo a mano (o pasarlo al celular). El trabajo queda en estado `listo_para_subir` y se marca `publicado` cuando lo confirmás.
  3. **Publicación directa (avanzado):** sin auditoría solo permite privacidad `SELF_ONLY`. Requiere consultar `creator_info` y respetar las opciones de privacidad que devuelve.
- Subida por `FILE_UPLOAD` en partes de 5 a 64 MB (la última hasta 128 MB; menos de 5 MB va entero). Luego se consulta el estado con `publish/status/fetch`; puede tardar varios minutos en `PROCESSING_UPLOAD`.
- Límites: hasta 5 borradores pendientes por día y 6 `init` por minuto por token. Duración máxima según la cuenta. MP4 con H.264.
- La API no tiene programación nativa.

## 4. Funcionalidades (v1)

### F1. Conectar cuentas
- Pantalla "Cuentas" con un botón "Conectar" por red (OAuth). Redirect URIs: `http://localhost:8000/auth/{instagram,youtube,tiktok}/callback`, sin barra final.
- Guarda los tokens en SQLite y los refresca solo, antes de que venzan.
- Muestra el estado de cada red: conectada (con el nombre de la cuenta), desconectada o token vencido (con un botón para reconectar).
- Las credenciales de las apps se leen de `.env`, que nunca se sube al repo: `INSTAGRAM_APP_ID`, `INSTAGRAM_APP_SECRET`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`. Se incluye un `.env.example`.

### F2. Subir y validar el video
- Elegir o arrastrar un archivo de video.
- Validación con `ffprobe`, mostrando qué red acepta el video y cuál no, y por qué:
  - formato o contenedor y códec soportados;
  - relación de aspecto (aviso si no es 9:16; Shorts necesita vertical o cuadrado);
  - duración (Shorts ≤ 3 min, Reels ≤ 15 min, TikTok según `max_video_post_duration_sec` o 10 min por defecto);
  - tamaño (Reels ≤ 300 MB).
- Se puede desmarcar una red. Las redes donde el video no pasa la validación quedan desmarcadas por defecto, con el motivo a la vista.

### F3. Texto por red
- Un campo de texto base y, por cada red, un campo editable que copia el texto base hasta que lo modificás.
- YouTube: campo de título (máx. 100 caracteres) y visibilidad (pública, no listada o privada).
- Contador de caracteres con el límite de cada red (IG 2200, YT descripción 5000, TikTok 2200).

### F4. Publicar al instante
- El botón "Publicar" crea una publicación con un trabajo por red y los ejecuta en segundo plano. La interfaz no se bloquea.
- Cada trabajo pasa por estos estados: `pendiente → subiendo → procesando → publicado | borrador_enviado | listo_para_subir | error`.

### F5. Programar
- Selector de fecha y hora (en tu zona horaria local).
- YouTube: sube de inmediato con `publishAt` (programación nativa).
- Instagram y TikTok: quedan en estado `programado`. Un scheduler dentro de la app los dispara a la hora indicada.
- Al arrancar la app, los trabajos con la hora vencida se ejecutan y quedan marcados como "salió tarde".
- Se puede cancelar o reprogramar un trabajo programado mientras no haya empezado.

### F6. Estado y reintentos
- Vista de detalle de cada publicación con el estado por red, el mensaje de error legible y el link al post cuando existe.
- Botón "Reintentar" solo en las redes con error. No vuelve a publicar en las que ya salieron.

### F7. Historial
- Lista de publicaciones, de la más reciente a la más vieja: fecha, nombre del archivo, texto (recortado), estado por red con su ícono y links.
- Filtro por estado (con error, programadas o todas).

## 5. Fuera de alcance (v1)

- Hosting en Vercel o en la nube, y acceso desde el celular.
- Varias cuentas por red y varios usuarios.
- Servicios pagos (intermediarios de publicación, almacenamiento en la nube).
- Editar, recortar o convertir el video (solo se valida; no se transcodifica).
- Métricas o analytics de los posts.
- Miniaturas personalizadas, música, stickers o etiquetar a otros usuarios.
- Otras redes (Facebook, X, etc.).

## 6. Arquitectura propuesta

```
app/
  main.py            # FastAPI: rutas de la interfaz y la API
  db.py              # SQLite (tablas: accounts, posts, jobs)
  scheduler.py       # loop que dispara jobs programados y vencidos
  validate.py        # ffprobe + reglas por plataforma
  tunnel.py          # mini servidor de un solo archivo + cloudflared, con apertura y cierre
  platforms/
    base.py          # interfaz común: connect, refresh, publish, status
    instagram.py
    youtube.py
    tiktok.py        # modos borrador, manual y directo
  static/            # index.html, app.js, styles.css
tests/
.env.example
README.md            # cómo crear las apps en Meta, Google y TikTok y cómo arrancar
```

- Cada plataforma implementa la misma interfaz, para que se puedan probar y reintentar por separado.
- Los videos subidos se guardan en `data/uploads/` hasta que todas las redes terminen; después se pueden borrar (opción configurable).
- Comando de arranque: `uv run app` (o `python -m app`).

## 7. Cómo se verifica (tests)

- `pytest` con las APIs externas simuladas (respuestas grabadas o mocks HTTP con `respx`). Los tests no tocan las redes reales.
- Tests mínimos obligatorios:
  - Validación: casos 9:16 de 30 s (pasa en las 3), 16:9 (falla en Shorts), 4 min (falla en Shorts y pasa en las otras) y > 300 MB (falla en IG).
  - Cada plataforma: flujo de publicación feliz, error de la API → estado `error` con mensaje, y refresco de token vencido.
  - Túnel: el mini servidor solo sirve el archivo con el token correcto (otra ruta o token → 404) y se cierra al terminar, también si Instagram devuelve error.
  - TikTok: el modo borrador llama a `inbox/video/init`; el modo manual no llama a la API y deja el trabajo en `listo_para_subir`; el modo directo sin auditoría usa `SELF_ONLY`.
  - YouTube: una publicación programada manda `publishAt` y `privacyStatus=private`.
  - Scheduler: un job vencido al arrancar se ejecuta y queda marcado como "salió tarde". Un job cancelado no se ejecuta.
  - Reintentar solo vuelve a ejecutar los jobs con error.
- Prueba manual de punta a punta (checklist en el README) con un clip real en las 3 cuentas.

## 8. Criterios de "terminado" (v1)

1. `pytest` pasa completo.
2. Con la app corriendo localmente, conecto las 3 cuentas desde la interfaz.
3. Subo un clip vertical real de menos de 3 min, publico al instante y:
   - aparece como Reel en Instagram (público), y el túnel queda cerrado al terminar;
   - aparece en YouTube como Short público;
   - aparece en mi bandeja de TikTok como borrador (o, en modo manual, la app deja el video y el texto listos para subir).
4. La interfaz muestra el estado final de cada red con links donde la API los devuelve.
5. Programo un clip para dentro de 10 min y sale en las 3 redes a la hora indicada (YouTube por `publishAt`).
6. Fuerzo un error en una red (por ejemplo, revocando el token), lo veo marcado y "Reintentar" lo publica solo en esa red después de reconectar.
7. El historial muestra todas las publicaciones anteriores.
8. El README explica, paso a paso, cómo crear las apps de desarrollador y cómo arrancar la app.

## 9. Tareas previas fuera del código (las hacés vos)

- **T0** ~~Pedir la auditoría de YouTube~~: ya no hace falta (ver §3).
- **T1** Crear una app en Meta for Developers con el producto "Instagram API with Instagram Login" y agregar tu cuenta de IG como tester.
- **T2** Crear un proyecto en Google Cloud, habilitar YouTube Data API v3, crear credenciales OAuth (app web) y pasar la pantalla de consentimiento a "In production".
- **T3** Crear una app en TikTok for Developers, plataforma Desktop, con Login Kit y Content Posting API, y un sandbox con tu cuenta como usuario de prueba. No se pide auditoría.
- **T4** Instalar FFmpeg (para `ffprobe`), Python 3.12 (o `uv`) y `cloudflared`.

## 10. Riesgos y cosas a confirmar al implementar

- Que el borrador de TikTok funcione en sandbox con tu cuenta (Fase 0). Si no, se usa el modo manual.
- Que Meta descargue bien el video desde la URL del túnel (Fase 0).
- Que Meta acepte `http://localhost` como redirect URI. Si no, se usa el mismo túnel solo para conectar la cuenta.
- Las APIs cambian seguido: al implementar cada red, verificar la documentación oficial vigente.
