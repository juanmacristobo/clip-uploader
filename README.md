# Clip Uploader

App local (corre en tu PC) para publicar un clip en **Instagram (Reels)**, **YouTube (Shorts)** y **TikTok** de una sola vez, al instante o programado. El diseño completo está en [SPEC.md](SPEC.md).

---

## 1. Antes de empezar (una sola vez)

Necesitás tener hechas las tareas T1–T4 de la guía `guias/tareas-previas-T0-T4.md`:

| Tarea | Qué es | Para qué sirve acá |
|---|---|---|
| T1 | App en Meta for Developers con "Instagram API with Instagram Login", tu cuenta como tester | Te da `INSTAGRAM_APP_ID` y `INSTAGRAM_APP_SECRET` |
| T2 | Proyecto en Google Cloud con YouTube Data API v3 y credenciales OAuth (app web), pantalla de consentimiento "In production" | Te da `GOOGLE_CLIENT_ID` y `GOOGLE_CLIENT_SECRET` |
| T3 | App en TikTok for Developers (plataforma Desktop) en Sandbox, con Login Kit + Content Posting API y tu cuenta como usuario de prueba | Te da `TIKTOK_CLIENT_KEY` y `TIKTOK_CLIENT_SECRET` |
| T4 | Instalar **uv** (o Python 3.12+), **FFmpeg** (trae `ffprobe`) y **cloudflared** | Arrancar la app, validar videos y crear el túnel de Instagram |

En las tres consolas, la **Redirect URI** tiene que ser exactamente (sin barra al final):

```
http://localhost:8000/auth/instagram/callback
http://localhost:8000/auth/youtube/callback
http://localhost:8000/auth/tiktok/callback
```

Para comprobar T4, abrí una terminal (PowerShell) y corré estos tres comandos. Cada uno tiene que mostrar una versión, no un error:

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
4. Elegí **Ahora** o **Programar** y tocá Publicar.
5. Vas al detalle: cada red muestra su estado (`Subiendo…`, `Procesando…`, `Publicado`, `Borrador enviado`, `Error`…) y el link cuando existe. Si una falla, **Reintentar** vuelve a intentar solo esa.
6. **Historial** muestra todo, con filtros por "con error" y "programadas".

### Qué hace cada red por dentro

- **Instagram:** Meta no acepta el archivo directo, lo descarga de una URL pública. La app abre un **túnel temporal** (`cloudflared`) que expone solo ese video, en una ruta con un token aleatorio, y lo cierra apenas Instagram terminó de procesarlo (o a los 15 min como máximo).
- **YouTube:** sube el video en partes. Si programaste, lo sube ya como privado con fecha de publicación (`publishAt`) y YouTube lo hace público solo a esa hora, aunque tu PC esté apagada.
- **TikTok:** según el modo en **Ajustes**:
  - *Borrador* (por defecto): el video llega a tu bandeja de TikTok y lo terminás de publicar desde el celular.
  - *Manual*: la app no llama a TikTok. Deja el video y el texto en `data/para-tiktok/publicacion-N/`; desde el detalle tocás "Copiar texto y abrir TikTok", lo subís a mano y después "Ya lo subí".
  - *Directo* (avanzado): publica solo, pero sin auditoría de TikTok sale privado (solo vos lo ves). Si lo activás, reconectá TikTok.

### Programación

- YouTube usa su programación propia.
- Instagram y TikTok los dispara la app a la hora indicada **si está abierta**. Si estaba cerrada, salen apenas la abrís y quedan marcados "salió tarde".
- Mientras no empezó, un trabajo programado se puede **cancelar** o **reprogramar** desde el detalle.

## 5. Fase 0: primera prueba real (checklist)

Hacela con un clip vertical cortito (10–30 s) que no te moleste publicar.

- [ ] La app arranca y en **Ajustes → Herramientas** aparecen ✓ ffprobe y ✓ cloudflared.
- [ ] **Cuentas:** conectar Instagram. *Si Meta rechaza la redirect `http://localhost...`, avisale a Claude: hay plan B (variable `INSTAGRAM_REDIRECT_URI`).*
- [ ] **Cuentas:** conectar YouTube. Si Google muestra "Google no verificó esta app", tocá "Avanzado → Ir a … (no seguro)": es tu propia app.
- [ ] **Cuentas:** conectar TikTok (con la cuenta agregada como usuario de prueba del Sandbox).
- [ ] Publicar al instante en las 3 redes y anotar el resultado de cada una:
  - [ ] Instagram: ¿aparece el Reel? ¿el estado dice Publicado con link? (Esto confirma que Meta pudo bajar el video por el túnel.)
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
  tunnel.py        mini servidor de un archivo + cloudflared
  platforms/       instagram.py, youtube.py, tiktok.py (misma interfaz: base.py)
  static/          index.html, app.js, styles.css
tests/
```

Datos locales (no se comparten): `data/app.db` (tokens e historial), `data/uploads/` (videos subidos), `data/para-tiktok/` (modo manual).
