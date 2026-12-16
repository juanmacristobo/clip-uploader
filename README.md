# Clip Uploader

App local (corre en tu PC) para publicar un clip en **Instagram (Reels)**, **YouTube (Shorts)** y **TikTok** de una sola vez, al instante o programado. El diseño completo está en [SPEC.md](SPEC.md).

---

## 1. Antes de empezar (una sola vez)

Necesitás tener hechas las tareas T1–T4 de la guía `guias/tareas-previas-T0-T4.md`:

| Tarea | Qué es | Para qué sirve acá |
|---|---|---|
| T1 | App en Meta for Developers con Unified login (Facebook Login for Business): una configuración con token de system user que no vence, tu cuenta de IG como asset y los permisos `instagram_basic` + `instagram_content_publish` | Te da `INSTAGRAM_APP_ID` y `INSTAGRAM_APP_SECRET` (el App ID y App secret de la app de Meta) y `INSTAGRAM_CONFIG_ID` (el ID de la configuración) |
| T2 | Proyecto en Google Cloud con YouTube Data API v3 y credenciales OAuth (app web), pantalla de consentimiento "In production" | Te da `GOOGLE_CLIENT_ID` y `GOOGLE_CLIENT_SECRET` |
| T3 | App en TikTok for Developers (plataforma Desktop) en Sandbox, con Login Kit + Content Posting API y tu cuenta como usuario de prueba | Te da `TIKTOK_CLIENT_KEY` y `TIKTOK_CLIENT_SECRET` |
| T4 | Instalar **uv** (o Python 3.12+) y **FFmpeg** (trae `ffprobe`). **cloudflared** es opcional | Arrancar la app y validar videos. cloudflared solo hace falta para el plan B de Instagram |

En las tres consolas, la **Redirect URI** tiene que ser exactamente (sin barra al final):

```
http://localhost:8000/auth/instagram/callback
http://localhost:8000/auth/youtube/callback
http://localhost:8000/auth/tiktok/callback
```

Para comprobar T4, abrí una terminal (PowerShell) y corré estos comandos. Cada uno tiene que mostrar una versión, no un error (`cloudflared` solo si lo instalaste):

```powershell
uv --version
ffprobe -version
cloudflared --version
```

## 2. Completar el archivo `.env`

El `.env` es un archivo de texto con tus claves. **Vive solo en tu PC, nunca lo compartas ni lo pegues en un chat.**

1. En la carpeta del proyecto, copiá `.env.example` y renombrá la copia a `.env` (sin nada antes del punto).
   - En PowerShell, parado en la carpeta: `copy .env.example .env`
2. Abrilo con el Bloc de notas (`notepad .env`).
3. Pegá cada valor después del `=`, sin comillas ni espacios. Ejemplo de cómo queda una línea: `GOOGLE_CLIENT_ID=1234-abcd.apps.googleusercontent.com`
4. Guardá. Si la app ya estaba abierta, cerrala y volvé a abrirla para que lea los cambios.

## 3. Arrancar la app

Opción fácil: **doble clic en `iniciar.bat`**.

Opción terminal (PowerShell, parado en la carpeta del proyecto):

```powershell
uv run app
```

La primera vez `uv` descarga lo que necesita (tarda un minuto). Después se abre el navegador en `http://localhost:8000`. La ventana negra tiene que quedar abierta mientras usás la app (y mientras haya publicaciones programadas de Instagram o TikTok). Para apagarla: cerrá la ventana o `Ctrl + C`.

## 4. Usarla

1. **Cuentas** → "Conectar" en cada red. Te lleva a la página de la red para autorizar y vuelve sola.
2. **Nueva publicación** → arrastrá el clip. La app lo revisa con `ffprobe` y te dice qué red lo acepta y por qué no, si alguna no.
3. Escribí el **texto base**: se copia a cada red hasta que edites el de una en particular. YouTube además lleva un título (se precarga con la primera línea).
   - **Plantillas:** en **Ajustes → Plantillas de texto** guardás lo que repetís (hashtags, firma, links) y lo editás o borrás cuando quieras. Al armar la publicación, debajo del texto base y del texto de cada red aparecen botones `+ Nombre`: un clic suma la plantilla al final (o donde tengas el cursor), separada por una línea en blanco.
4. Si publicás en YouTube, elegí la **miniatura**: "La elige YouTube", "Un momento del clip" (movés el slider y ves el cuadro) o "Subir imagen" (JPG o PNG). Para que YouTube acepte miniaturas propias, el canal tiene que estar verificado con el teléfono en [youtube.com/verify](https://www.youtube.com/verify).
5. Elegí **Ahora** o **Programar** y tocá Publicar.
6. Vas al detalle: cada red muestra su estado (`Subiendo…`, `Procesando…`, `Publicado`, `Borrador enviado`, `Error`…) y el link cuando existe. Si una falla, **Reintentar** vuelve a intentar solo esa.
7. **Historial** muestra todo, con filtros por "con error" y "programadas".

### Carpeta vigilada (clips que aparecen solos)

La app mira una carpeta cada 3 segundos. Cuando exportás un clip ahí (MP4, MOV, M4V o WebM), espera a que el archivo termine de escribirse (que deje de cambiar de tamaño unos segundos y que ningún programa lo tenga abierto) y lo muestra arriba de todo en **Nueva publicación**, en "Clips nuevos". **No publica nada solo**: tocás **Usar este**, escribís el texto y publicás como siempre.

- Carpeta por defecto: `D:\videitos\clips\editados` si existe; si no, `Videos\Clips` de tu usuario. Se cambia en **Ajustes → Carpeta vigilada** (o con `WATCH_FOLDER=` en `.env`). Ahí también se apaga.
- "Usar este" copia el clip a `data/uploads`; el original queda intacto en su carpeta.
- "Descartar" lo saca de la lista. Si volvés a exportar un archivo con el mismo nombre (cambia tamaño/fecha), aparece de nuevo.
- Los clips cuyo nombre ya figura en el Historial no se muestran como nuevos.

### Qué hace cada red por dentro

- **Instagram:** crea el Reel y le manda el archivo directo a Meta (subida "resumable" a `rupload.facebook.com`). Después espera a que Instagram lo procese y lo publica.
  - *Plan B* (si la subida directa fallara): poné `INSTAGRAM_UPLOAD=tunnel` en el `.env`. La app abre un **túnel temporal** (`cloudflared`) que expone solo ese video, en una ruta con un token aleatorio, Meta lo descarga de ahí, y el túnel se cierra apenas Instagram terminó (o a los 15 min como máximo).
- **YouTube:** sube el video en partes. Si programaste, lo sube ya como privado con fecha de publicación (`publishAt`) y YouTube lo hace público solo a esa hora, aunque tu PC esté apagada. Si elegiste miniatura, espera a que YouTube termine de procesar el video y la pone con `thumbnails.set` (mientras tanto el trabajo dice `Procesando…`). Si YouTube no la acepta, el video queda publicado igual y el motivo aparece en el detalle.
- **TikTok:** según el modo en **Ajustes**:
  - *Borrador* (por defecto): el video llega a tu bandeja de TikTok y lo terminás de publicar desde el celular. Si TikTok dice que lo entregó pero no aparece en el celular, en el detalle tocá **¿No te llegó? Reenviar a TikTok**: sube el video otra vez a la bandeja (si al final llegan los dos, borrá uno desde el celular).
  - *Manual*: la app no llama a TikTok. Deja el video y el texto en `data/para-tiktok/publicacion-N/`; desde el detalle tocás "Copiar texto y abrir TikTok", lo subís a mano y después "Ya lo subí".
  - *Directo* (avanzado): publica solo, pero sin auditoría de TikTok sale privado (solo vos lo ves). Si lo activás, reconectá TikTok.

### Métricas (vistas, likes, comentarios)

En el detalle de cada publicación, cada red publicada muestra 👁 vistas, ♥ likes, 💬 comentarios y ↗ compartidos (si la red los da). Se actualizan cuando tocás **↻ Actualizar** (una red) o **Actualizar métricas** (todas). Las vistas también aparecen en el Historial.

- **YouTube:** usa el permiso `youtube.readonly`, que ya se pide al conectar. No hay que hacer nada.
- **Instagram:** likes y comentarios salen con el permiso que ya tenés (`instagram_basic`). Para **vistas y compartidos** hace falta `instagram_manage_insights` (y `pages_read_engagement`): agregalos en la configuración de *Facebook Login for Business* de tu app de Meta y reconectá Instagram. Instagram puede tardar hasta 48 h en informar vistas.
- **TikTok:** hace falta el permiso `video.list`. Pasos: 1) en el portal de TikTok for Developers agregá el scope `video.list` a la app (sandbox); 2) en **Ajustes** activá *Métricas de TikTok*; 3) reconectá TikTok. Un borrador no tiene id de video hasta que lo publicás desde el celular. Después de publicarlo, en el detalle tocá **Actualizar métricas**: la app busca tus videos recientes en TikTok (`/v2/video/list/`), encuentra el que tiene la misma descripción que mandaste (aunque TikTok haya recortado el texto, cambiado espacios o sacado algún hashtag), lo vincula y trae los números. Para no equivocarse, solo mira videos publicados después de mandar el borrador, con la misma duración que el clip y que no estén vinculados a otra publicación. Si no lo encuentra (por ejemplo, si cambiaste mucho el texto en TikTok), podés pegar el link a mano y tocar **Vincular para ver métricas**.

### Programación

- YouTube usa su programación propia.
- Instagram y TikTok los dispara la app a la hora indicada **si está abierta**. Si estaba cerrada, salen apenas la abrís y quedan marcados "salió tarde".
- Mientras no empezó, un trabajo programado se puede **cancelar** o **reprogramar** desde el detalle.

## 5. Fase 0: primera prueba real (checklist)

Hacela con un clip vertical cortito (10–30 s) que no te moleste publicar.

- [ ] La app arranca y en **Ajustes → Herramientas** aparece ✓ ffprobe.
- [ ] **Cuentas:** conectar Instagram. Tiene que aparecer "Conectada como" con tu usuario de IG. *Si Meta rechaza la redirect `http://localhost...`, o si dice que no encontró tu cuenta de Instagram, pasale el mensaje a Claude.*
- [ ] **Cuentas:** conectar YouTube. Si Google muestra "Google no verificó esta app", tocá "Avanzado → Ir a … (no seguro)": es tu propia app.
- [ ] **Cuentas:** conectar TikTok (con la cuenta agregada como usuario de prueba del Sandbox).
- [ ] Publicar al instante en las 3 redes y anotar el resultado de cada una:
  - [ ] Instagram: ¿aparece el Reel? ¿el estado dice Publicado con link? (Esto confirma que la subida directa funciona. Si falla la subida, probá el plan B con `INSTAGRAM_UPLOAD=tunnel`.)
  - [ ] YouTube: ¿aparece como Short público?
  - [ ] TikTok: ¿llegó el borrador a la bandeja de la app del celular? Si da error, copiá el mensaje y pasá a modo *Manual* en Ajustes.
- [ ] Programar otro clip para dentro de 10 minutos, con la app abierta, y ver que sale en las 3.
- [ ] Desconectar una cuenta, publicar (tiene que dar Error), reconectar y tocar **Reintentar**: tiene que salir solo en esa red.

Si algo falla, el mensaje de error de la pantalla de detalle es lo que hay que pasarle a Claude. **Nunca pegues el contenido del `.env`.**

## 6. Para desarrollo

```powershell
uv run pytest          # tests (las APIs están simuladas, no tocan tus cuentas)
```

Estructura:

```
app/
  main.py          interfaz y API (FastAPI)
  config.py        lee el .env
  db.py            SQLite (data/app.db): cuentas, publicaciones, trabajos, ajustes
  service.py       publicar, reintentar, cancelar, reprogramar
  scheduler.py     dispara los trabajos programados
  validate.py      ffprobe + reglas de cada red
  thumbnail.py     miniatura de YouTube: cuadro del clip con ffmpeg o imagen propia
  tunnel.py        plan B de Instagram: mini servidor de un archivo + cloudflared
  platforms/       instagram.py, youtube.py, tiktok.py (misma interfaz: base.py)
  static/          index.html, app.js, styles.css
tests/
```

Datos locales (no se comparten): `data/app.db` (tokens e historial), `data/uploads/` (videos subidos), `data/para-tiktok/` (modo manual).
