<div align="center">

<img src="docs/icono.png" alt="Clip Uploader" width="120">

# Clip Uploader

**Subí un clip una vez y publicalo en Instagram, YouTube y TikTok.**<br>
App local que corre en tu PC: al instante o programado, sin servicios pagos.

![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)
![uv](https://img.shields.io/badge/uv-DE5FE9?logo=uv&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-0078D4?logo=windows&logoColor=white)

![Instagram Reels](https://img.shields.io/badge/Instagram-Reels-E4405F?logo=instagram&logoColor=white)
![YouTube Shorts](https://img.shields.io/badge/YouTube-Shorts-FF0000?logo=youtube&logoColor=white)
![TikTok](https://img.shields.io/badge/TikTok-borrador%20%7C%20directo-000000?logo=tiktok&logoColor=white)

[Qué hace](#-qué-hace) · [Inicio rápido](#-inicio-rápido) · [Configuración](#%EF%B8%8F-configuración) · [Uso](#-uso) · [Cómo publica cada red](#-cómo-publica-cada-red) · [Desarrollo](#%EF%B8%8F-desarrollo)

</div>

---

## ✨ Qué hace

| | |
|---|---|
| 📤 **Una subida, tres redes** | Arrastrás el clip, escribís el texto una vez y sale en Instagram (Reels), YouTube (Shorts) y TikTok. |
| 🔍 **Revisa el video antes** | Con `ffprobe` te dice qué red acepta el clip y, si alguna no, por qué. |
| 🗓️ **Publicar ahora o programar** | YouTube usa su propia programación; Instagram y TikTok los dispara la app. |
| 📝 **Plantillas de texto** | Hashtags, firma o links que repetís, a un clic. |
| 🖼️ **Miniatura de YouTube** | Un cuadro del clip o una imagen tuya. |
| 📁 **Carpeta vigilada** | Los clips que exportás aparecen solos, listos para usar. |
| 📊 **Métricas** | Vistas, likes, comentarios y compartidos de cada red. |
| 🔁 **Reintentos** | Instagram reintenta solo; cualquier red se puede reintentar a mano por separado. |

> El diseño completo está en [SPEC.md](SPEC.md).

---

## 🚀 Inicio rápido

```powershell
copy .env.example .env    # 1. completá tus claves (ver Configuración)
notepad .env
uv run app                # 2. arranca y abre http://localhost:8000
```

O directamente **doble clic en `iniciar.bat`**. Después: **Cuentas → Conectar** en cada red, y a publicar.

---

## ⚙️ Configuración

### 1. Antes de empezar (una sola vez)

Necesitás tener hechas las tareas T1–T4 de la guía `guias/tareas-previas-T0-T4.md`:

| Tarea | Qué es | Te da |
|:---:|---|---|
| **T1** | App en Meta for Developers con Unified login (Facebook Login for Business): una configuración con token de system user que no vence, tu cuenta de IG como asset y los permisos `instagram_basic` + `instagram_content_publish` | `INSTAGRAM_APP_ID` y `INSTAGRAM_APP_SECRET` (App ID y App secret de la app de Meta) e `INSTAGRAM_CONFIG_ID` (ID de la configuración) |
| **T2** | Proyecto en Google Cloud con YouTube Data API v3 y credenciales OAuth (app web), pantalla de consentimiento "In production" | `GOOGLE_CLIENT_ID` y `GOOGLE_CLIENT_SECRET` |
| **T3** | App en TikTok for Developers (plataforma Desktop) en Sandbox, con Login Kit + Content Posting API y tu cuenta como usuario de prueba | `TIKTOK_CLIENT_KEY` y `TIKTOK_CLIENT_SECRET` |
| **T4** | Instalar **uv** (o Python 3.12+), **FFmpeg** (trae `ffprobe`) y **cloudflared** (recomendado) | Arrancar la app y validar videos. cloudflared se usa para los clips de Instagram que no entran por subida directa |

En las tres consolas, la **Redirect URI** tiene que ser exactamente (sin barra al final):

```
http://localhost:8000/auth/instagram/callback
http://localhost:8000/auth/youtube/callback
http://localhost:8000/auth/tiktok/callback
```

Para comprobar T4, abrí PowerShell y corré esto. Cada uno tiene que mostrar una versión, no un error:

```powershell
uv --version
ffprobe -version
cloudflared --version
```

### 2. Completar el archivo `.env`

> [!CAUTION]
> El `.env` es un archivo de texto con tus claves. **Vive solo en tu PC: nunca lo compartas ni lo pegues en un chat.**

1. En la carpeta del proyecto, copiá `.env.example` y renombrá la copia a `.env` (sin nada antes del punto). En PowerShell: `copy .env.example .env`
2. Abrilo con el Bloc de notas (`notepad .env`).
3. Pegá cada valor después del `=`, sin comillas ni espacios. Ejemplo: `GOOGLE_CLIENT_ID=1234-abcd.apps.googleusercontent.com`
4. Guardá. Si la app ya estaba abierta, cerrala y volvé a abrirla para que lea los cambios.

<details>
<summary><b>Opcionales del <code>.env</code></b> (normalmente no hace falta tocarlos)</summary>

| Variable | Para qué |
|---|---|
| `PORT` | Puerto de la app (por defecto `8000`). |
| `INSTAGRAM_USER_ID` | ID numérico de tu cuenta de IG, si la app no la encuentra sola al conectar. |
| `INSTAGRAM_UPLOAD` | `resumable` (por defecto) o `tunnel` para mandar siempre por túnel. |
| `INSTAGRAM_REDIRECT_URI` | URL https registrada, si Meta no acepta `http://localhost`. |
| `INSTAGRAM_GRAPH_VERSION` | Versión de la Graph API (por defecto `v24.0`). |
| `WATCH_FOLDER` | Carpeta vigilada (también se cambia desde Ajustes). |
| `CLOUDFLARED_PATH`, `FFPROBE_PATH`, `FFMPEG_PATH` | Rutas a esas herramientas si no están en el PATH. |

</details>

### 3. Arrancar la app

- **Opción fácil:** doble clic en `iniciar.bat`.
- **Opción terminal** (PowerShell, parado en la carpeta del proyecto): `uv run app`

La primera vez `uv` descarga lo que necesita (tarda un minuto). Después se abre el navegador en `http://localhost:8000`.

> [!IMPORTANT]
> La ventana negra tiene que quedar abierta mientras usás la app (y mientras haya publicaciones programadas de Instagram o TikTok). Para apagarla: cerrá la ventana o `Ctrl + C`.

---

## 🎬 Uso

1. **Cuentas** → "Conectar" en cada red. Te lleva a la página de la red para autorizar y vuelve sola.
2. **Nueva publicación** → arrastrá el clip. La app lo revisa con `ffprobe` y te dice qué red lo acepta y por qué no, si alguna no.
3. Escribí el **texto base**: se copia a cada red hasta que edites el de una en particular. YouTube además lleva un título (se precarga con la primera línea).
   - **Plantillas:** en **Ajustes → Plantillas de texto** guardás lo que repetís (hashtags, firma, links). Al armar la publicación aparecen botones `+ Nombre`: un clic suma la plantilla al final (o donde tengas el cursor), separada por una línea en blanco.
4. Si publicás en YouTube, elegí la **miniatura**: "La elige YouTube", "Un momento del clip" (movés el slider y ves el cuadro) o "Subir imagen" (JPG o PNG).
5. Elegí **Ahora** o **Programar** y tocá **Publicar**.
6. En el detalle, cada red muestra su estado y el link cuando existe. Si una falla, **Reintentar** vuelve a intentar solo esa.
7. **Historial** muestra todo, con filtros por "con error" y "programadas".

**Estados posibles:** `Subiendo…` · `Procesando…` · `Publicado` · `Borrador enviado` · `Error`

> [!TIP]
> Para que YouTube acepte miniaturas propias, el canal tiene que estar verificado con el teléfono en [youtube.com/verify](https://www.youtube.com/verify).

### 📁 Carpeta vigilada

La app mira una carpeta cada 3 segundos. Cuando exportás un clip ahí (MP4, MOV, M4V o WebM), espera a que el archivo termine de escribirse y lo muestra arriba de todo en **Nueva publicación**, en "Clips nuevos". **No publica nada sola**: tocás **Usar este**, escribís el texto y publicás como siempre.

- **Carpeta por defecto:** `D:\videitos\clips\editados` si existe; si no, `Videos\Clips` de tu usuario. Se cambia (o se apaga) en **Ajustes → Carpeta vigilada**, o con `WATCH_FOLDER=` en `.env`.
- **Usar este** copia el clip a `data/uploads`; el original queda intacto.
- **Descartar** lo saca de la lista. Si volvés a exportar un archivo con el mismo nombre (cambia tamaño o fecha), aparece de nuevo.
- Los clips cuyo nombre ya figura en el Historial no se muestran como nuevos.

### 🗓️ Programación

- **YouTube** usa su programación propia: sube el video como privado con fecha (`publishAt`) y se hace público solo, aunque tu PC esté apagada.
- **Instagram y TikTok** los dispara la app a la hora indicada **si está abierta**. Si estaba cerrada, salen apenas la abrís y quedan marcados "salió tarde".
- Mientras no empezó, un trabajo programado se puede **cancelar** o **reprogramar** desde el detalle.

### 📊 Métricas

En el detalle de cada publicación, cada red publicada muestra 👁 vistas, ♥ likes, 💬 comentarios y ↗ compartidos (si la red los da). Se actualizan con **↻ Actualizar** (una red) o **Actualizar métricas** (todas). Las vistas también aparecen en el Historial.

| Red | Qué necesita |
|---|---|
| ![YouTube](https://img.shields.io/badge/-YouTube-FF0000?logo=youtube&logoColor=white) | Nada: usa `youtube.readonly`, que ya se pide al conectar. |
| ![Instagram](https://img.shields.io/badge/-Instagram-E4405F?logo=instagram&logoColor=white) | Likes y comentarios salen con `instagram_basic`. Para **vistas y compartidos** sumá `instagram_manage_insights` y `pages_read_engagement` en la configuración de *Facebook Login for Business* y reconectá. Instagram puede tardar hasta 48 h en informar vistas. |
| ![TikTok](https://img.shields.io/badge/-TikTok-000000?logo=tiktok&logoColor=white) | 1) Agregá el scope `video.list` a la app (sandbox) en TikTok for Developers. 2) En **Ajustes** activá *Métricas de TikTok*. 3) Reconectá TikTok. |

<details>
<summary><b>Cómo vincula TikTok el borrador con el video publicado</b></summary>

Un borrador no tiene id de video hasta que lo publicás desde el celular. Después de publicarlo, en el detalle tocá **Actualizar métricas**: la app busca tus videos recientes en TikTok (`/v2/video/list/`), encuentra el que tiene la misma descripción que mandaste (aunque TikTok haya recortado el texto, cambiado espacios o sacado algún hashtag), lo vincula y trae los números.

Para no equivocarse, solo mira videos publicados después de mandar el borrador, con la misma duración que el clip y que no estén vinculados a otra publicación. Si no lo encuentra (por ejemplo, si cambiaste mucho el texto en TikTok), podés pegar el link a mano y tocar **Vincular para ver métricas**.

</details>

---

## 🔌 Cómo publica cada red

### ![Instagram](https://img.shields.io/badge/-Instagram-E4405F?logo=instagram&logoColor=white)

1. **Subida directa:** crea el Reel y le manda el archivo a Meta (subida "resumable" a `rupload.facebook.com`). Si falla, la prueba hasta **3 veces**.
2. **Túnel (plan B):** si la subida directa no anda, o el clip dura **más de ~40 s** (Instagram rechaza esos por subida directa), la app abre un **túnel temporal** que expone solo ese video, en una ruta con un token aleatorio. Meta lo descarga de ahí y el túnel se cierra apenas Instagram terminó.
   - Primero prueba con **Cloudflare** (`cloudflared`, 2 intentos). Si no levanta, usa **serveo** por ssh (gratis, sin cuenta); por serveo, los clips de más de 50 MB van en una copia más liviana que se borra al terminar.
3. Espera a que Instagram procese el video y lo publica. En el detalle ves en qué paso va (túnel, subida directa, Instagram bajando, procesando).
4. Si igual falla, **reintenta sola** a los 5, 15 y 30 minutos.

> Para mandar siempre por túnel, poné `INSTAGRAM_UPLOAD=tunnel` en el `.env`.

### ![YouTube](https://img.shields.io/badge/-YouTube-FF0000?logo=youtube&logoColor=white)

Sube el video en partes. Si programaste, lo sube como privado con fecha de publicación (`publishAt`). Si elegiste miniatura, espera a que YouTube termine de procesar el video y la pone con `thumbnails.set` (mientras tanto dice `Procesando…`). Si YouTube no acepta la miniatura, el video queda publicado igual y el motivo aparece en el detalle.

### ![TikTok](https://img.shields.io/badge/-TikTok-000000?logo=tiktok&logoColor=white)

Según el modo elegido en **Ajustes**:

| Modo | Qué pasa |
|---|---|
| **Borrador** *(por defecto)* | El video llega a tu bandeja de TikTok y lo terminás de publicar desde el celular. Si TikTok dice que lo entregó pero no aparece, en el detalle tocá **¿No te llegó? Reenviar a TikTok** (si al final llegan los dos, borrá uno desde el celular). |
| **Manual** | La app no llama a TikTok. Deja el video y el texto en `data/para-tiktok/publicacion-N/`; tocás "Copiar texto y abrir TikTok", lo subís a mano y después "Ya lo subí". |
| **Directo** *(avanzado)* | Publica solo, pero sin auditoría de TikTok sale privado (solo vos lo ves). Si lo activás, reconectá TikTok. |

---

## ✅ Primera prueba real (Fase 0)

<details>
<summary><b>Checklist para probar todo de punta a punta</b></summary>

Hacela con un clip vertical cortito (10–30 s) que no te moleste publicar.

- [ ] La app arranca y en **Ajustes → Herramientas** aparece ✓ ffprobe.
- [ ] **Cuentas:** conectar Instagram. Tiene que aparecer "Conectada como" con tu usuario de IG. *Si Meta rechaza la redirect `http://localhost...`, o dice que no encontró tu cuenta de Instagram, pasale el mensaje a Claude.*
- [ ] **Cuentas:** conectar YouTube. Si Google muestra "Google no verificó esta app", tocá "Avanzado → Ir a … (no seguro)": es tu propia app.
- [ ] **Cuentas:** conectar TikTok (con la cuenta agregada como usuario de prueba del Sandbox).
- [ ] Publicar al instante en las 3 redes y anotar el resultado de cada una:
  - [ ] Instagram: ¿aparece el Reel? ¿el estado dice Publicado con link?
  - [ ] YouTube: ¿aparece como Short público?
  - [ ] TikTok: ¿llegó el borrador a la bandeja de la app del celular? Si da error, copiá el mensaje y pasá a modo *Manual* en Ajustes.
- [ ] Programar otro clip para dentro de 10 minutos, con la app abierta, y ver que sale en las 3.
- [ ] Desconectar una cuenta, publicar (tiene que dar Error), reconectar y tocar **Reintentar**: tiene que salir solo en esa red.

Si algo falla, el mensaje de error de la pantalla de detalle es lo que hay que pasarle a Claude. **Nunca pegues el contenido del `.env`.**

</details>

---

## 🛠️ Desarrollo

```powershell
uv run pytest          # tests (las APIs están simuladas, no tocan tus cuentas)
```

<details>
<summary><b>Estructura del proyecto</b></summary>

```
app/
├── main.py          interfaz y API (FastAPI)
├── config.py        lee el .env
├── db.py            SQLite (data/app.db): cuentas, publicaciones, trabajos, ajustes
├── service.py       publicar, reintentar (también automático), cancelar, reprogramar
├── scheduler.py     dispara los trabajos programados
├── validate.py      ffprobe + reglas de cada red
├── thumbnail.py     miniatura de YouTube: cuadro del clip con ffmpeg o imagen propia
├── watcher.py       carpeta vigilada
├── tiktok_match.py  vincula borradores de TikTok con el video publicado
├── tunnel.py        túnel de Instagram: mini servidor de un archivo + cloudflared / serveo
├── platforms/       instagram.py, youtube.py, tiktok.py (misma interfaz: base.py)
└── static/          index.html, app.js, styles.css
tests/
```

</details>

### 🔒 Datos locales

Nada de esto sale de tu PC ni se sube al repo:

| Ruta | Qué guarda |
|---|---|
| `.env` | Tus claves de cada red |
| `data/app.db` | Tokens e historial |
| `data/uploads/` | Videos subidos |
| `data/para-tiktok/` | Clips del modo manual de TikTok |
