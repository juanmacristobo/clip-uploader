<div align="center">

<img src="docs/icono.png" alt="Clip Uploader" width="120">

# Clip Uploader

**Subí un clip una vez y publicalo en Instagram, YouTube y TikTok.**<br>
App local que corre en tu PC: al instante o programado, sin servicios pagos.

![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-0078D4?logo=windows&logoColor=white)
<br>
![Instagram Reels](https://img.shields.io/badge/Instagram-Reels-E4405F?logo=instagram&logoColor=white)
![YouTube Shorts](https://img.shields.io/badge/YouTube-Shorts-FF0000?logo=youtube&logoColor=white)
![TikTok](https://img.shields.io/badge/TikTok-000000?logo=tiktok&logoColor=white)

</div>

---

## ✨ Qué hace

- 📤 **Una subida, tres redes:** escribís el texto una vez (con plantillas para hashtags y firma) y sale en las tres.
- 🔍 **Revisa el clip antes** con `ffprobe` y te dice qué red lo acepta y por qué no.
- 🗓️ **Ahora o programado**, con reintentos por red (Instagram reintenta solo).
- 🖼️ **Miniatura de YouTube** desde un cuadro del clip o una imagen tuya.
- 📁 **Carpeta vigilada:** los clips que exportás aparecen solos en la app (no publica nada sin vos). Si el clip viene de [Clip Maker](https://github.com/juanmacristobo/clip-maker), también carga su título, descripción y hashtags.
- 📊 **Métricas:** vistas, likes, comentarios y compartidos de cada red.

## 🚀 Inicio rápido

1. Bajá la app: **Code → Download ZIP** en esta página, y descomprimila en una carpeta tuya (por ejemplo, el Escritorio).
2. Doble clic en **`instalar.bat`**: instala uv, FFmpeg y cloudflared. Saltea lo que ya tengas.
3. Doble clic en **`iniciar.bat`**: abre http://localhost:8000. La ventana negra tiene que quedar abierta mientras uses la app.
4. En **Cuentas**, pegá las claves de cada red y tocá **Conectar**.

Las claves las sacás vos, gratis, de Meta, Google y TikTok. Es la parte más larga y se hace una sola vez: **[tutorial paso a paso](docs/TUTORIAL.md)**. No hace falta usar las tres redes: podés empezar por una.

¿Algo no anda? Mirá **[Problemas comunes](docs/TUTORIAL.md#problemas-comunes)**.

## 🔌 Cómo publica cada red

| Red | Cómo |
|---|---|
| ![Instagram](https://img.shields.io/badge/-Instagram-E4405F?logo=instagram&logoColor=white) | Subida directa a Meta (hasta 3 intentos). Si falla o el clip dura más de ~40 s, usa un **túnel temporal** (Cloudflare, o serveo si no levanta) que expone solo ese video. Si igual falla, reintenta sola a los 5, 15 y 30 min. |
| ![YouTube](https://img.shields.io/badge/-YouTube-FF0000?logo=youtube&logoColor=white) | Sube en partes. Lo programado usa `publishAt`, así sale aunque tu PC esté apagada. La miniatura propia necesita el canal verificado en [youtube.com/verify](https://www.youtube.com/verify). |
| ![TikTok](https://img.shields.io/badge/-TikTok-000000?logo=tiktok&logoColor=white) | **Borrador** (por defecto): llega a tu bandeja y lo publicás desde el celular; si no aparece, **Reenviar a TikTok**. También hay modo **Manual** y **Directo** (sale privado sin auditoría). |

Instagram y TikTok programados salen a la hora **si la app está abierta**; si no, apenas la abrís.

<details>
<summary><b>📊 Permisos para métricas</b></summary>

- **YouTube:** nada extra.
- **Instagram:** likes y comentarios ya andan. Para vistas y compartidos, sumá `instagram_manage_insights` y `pages_read_engagement` en Facebook Login for Business y reconectá.
- **TikTok:** agregá el scope `video.list` a la app, activá *Métricas de TikTok* en Ajustes y reconectá. Al tocar **Actualizar métricas**, la app encuentra sola el video publicado desde el borrador (por descripción y duración); si no, pegás el link a mano.

</details>
