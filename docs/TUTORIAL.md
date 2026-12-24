# Tutorial: poner a andar Clip Uploader

Es gratis y se hace una sola vez. Necesitás Windows 10 u 11 y una cuenta de Google.

| | Paso | Qué hacés |
|---|:---:|---|
| **Preparación** | 1 | [Instalar la app](#paso-1-instalar-la-app) |
| | 2 | [Publicar tu página web en GitHub](#paso-2-tu-página-web-en-github) |
| **Redes** (solo las que uses) | 3 | [Conectar TikTok](#paso-3-tiktok) |
| | 4 | [Conectar YouTube](#paso-4-youtube) |
| | 5 | [Conectar Instagram](#paso-5-instagram) |
| **A publicar** | 6 | [Subir tu primer clip](#paso-6-primer-clip) |

## Paso 1: Instalar la app

1. En la [página del proyecto](https://github.com/juanmacristobo/clip-uploader), tocá **Code → Download ZIP**.
2. Clic derecho en el ZIP → **Extraer todo**.
3. En la carpeta nueva, doble clic en **`instalar.bat`** y esperá a que diga **Listo**. Si Windows lo frena: **Más información → Ejecutar de todas formas**.
4. Doble clic en **`iniciar.bat`**. La app se abre en http://localhost:8000.

No cierres la ventana negra mientras uses la app.

## Paso 2: Tu página web en GitHub

Hacelo antes de conectar cualquier red: TikTok y YouTube piden una página web tuya con política de privacidad, e Instagram la usa para volver a la app después de iniciar sesión. Las páginas ya están hechas, solo hay que subirlas.

1. Creá una cuenta gratis en [GitHub](https://github.com/signup), si no tenés.
2. [Creá un repositorio](https://github.com/new) **Public** con el nombre `TU-USUARIO.github.io`.
3. En el repositorio, tocá **uploading an existing file**. Arrastrá **todo lo que hay dentro** de la carpeta `docs/sitio` de la app, también la carpeta `cb`, y tocá **Commit changes**.
4. Esperá unos minutos y abrí `https://TU-USUARIO.github.io/`. Si ves la página de Clip Uploader, está lista.

Acá y en los pasos que siguen, cambiá `TU-USUARIO` por tu usuario de GitHub. No borres el repositorio: las redes lo siguen usando.

## Paso 3: TikTok

1. En [developers.tiktok.com](https://developers.tiktok.com/), iniciá sesión y tocá **Manage apps → Connect an app**. Elegí tu cuenta individual y poné un nombre.
2. Al lado del nombre, cambiá **Production** por **Sandbox** y tocá **Create Sandbox**.
3. Completá **App details**:

   | Campo | Qué poner |
   |---|---|
   | App icon | El archivo `docs/icono.png` |
   | Category | Productivity |
   | Description | `Personal tool to upload my own videos to my TikTok account.` |
   | Terms of Service URL | `https://TU-USUARIO.github.io/terminos.html` |
   | Privacy Policy URL | `https://TU-USUARIO.github.io/privacidad.html` |
   | Platforms | Solo **Desktop** |

4. En **Add products**, agregá **Login Kit** y **Content Posting API**.
5. En **Login Kit**, Redirect URI: `http://localhost:8000/auth/tiktok/callback`
6. En **Content Posting API**, activá **Direct Post**.
7. En **Scopes**, dejá `user.info.basic`, `video.upload` y `video.publish`. Tocá **Apply changes**.
8. En **Sandbox settings → Target users → Add account**, entrá con la cuenta de TikTok donde vas a publicar. Puede tardar hasta una hora en activarse.
9. En **Credentials**, copiá el **Client key** y el **Client secret**. Pegalos en la app, en **Cuentas → TikTok**, y tocá **Guardar claves** y **Conectar**.

Los videos llegan como borrador a tu TikTok y los publicás desde el celular.

## Paso 4: YouTube

1. En [console.cloud.google.com](https://console.cloud.google.com/), abrí el selector de proyectos y tocá **New project**. Creá uno llamado `clip-uploader` y dejalo seleccionado.
2. En **APIs & Services → Library**, buscá **YouTube Data API v3** y tocá **Enable**.
3. En **Google Auth Platform → Get started**, poné el nombre `Clip Uploader`, tu mail y **External**. Tocá **Create**.
4. En **Data access → Add or remove scopes**, marcá `youtube.upload` y `youtube.readonly`. Tocá **Update** y **Save**.
5. En **Clients → Create client**, elegí **Web application**. En **Authorized redirect URIs** poné `http://localhost:8000/auth/youtube/callback` y tocá **Create**.
6. Copiá el **Client ID** y el **Client secret**. Pegalos en la app, en **Cuentas → YouTube**, y tocá **Guardar claves**.
7. En [Search Console](https://search.google.com/search-console), tocá **Agregar propiedad → Prefijo de URL** y poné `https://TU-USUARIO.github.io/`. Elegí **Archivo HTML**, descargalo, subilo a tu repositorio del paso 2 y tocá **Verificar**.
8. En **Google Auth Platform → Branding**, completá y guardá:

   | Campo | Qué poner |
   |---|---|
   | Página principal | `https://TU-USUARIO.github.io/` |
   | Política de privacidad | `https://TU-USUARIO.github.io/privacidad.html` |
   | Dominio autorizado | `TU-USUARIO.github.io` |

9. En **Audience**, tocá **Publish app**. Tiene que decir **In production**; si no, YouTube se desconecta cada 7 días.
10. En la app, tocá **Conectar**. Si Google avisa que no verificó la app: **Configuración avanzada → Ir a Clip Uploader**.

## Paso 5: Instagram

Tu cuenta de Instagram tiene que ser **profesional** y **pública**.

1. En [developers.facebook.com/apps](https://developers.facebook.com/apps), tocá **Create App** y elegí **Manage messaging & content on Instagram**. Si no aparece, elegí **Other → Business**.
2. Cuando pida un **Business portfolio**, creá uno. Es gratis y no necesitás una empresa.
3. En **App roles → Roles → Add People**, elegí **Instagram Tester** y poné tu usuario de Instagram.
4. En la compu, entrá a Instagram con esa cuenta y aceptá la invitación en [esta página](https://www.instagram.com/accounts/manage_access/), pestaña **Invitaciones de evaluador**.
5. En Meta, abrí **Instagram → API setup with Unified login**, tocá **Create new configuration** y elegí:

   | Campo | Qué poner |
   |---|---|
   | Login variation | General |
   | Access token | System-user access token |
   | Vencimiento | Never |
   | Assets | Tu cuenta de Instagram |
   | Permisos | `instagram_basic` e `instagram_content_publish` (si Meta no te deja sacar otros, dejalos) |

6. En **Redirect URL** poné `https://TU-USUARIO.github.io/cb/instagram.html` y guardá.
7. En la app, abrí **Cuentas → Instagram** y pegá:

   | Campo | De dónde sale |
   |---|---|
   | App ID y App secret | Meta → **App settings → Basic** |
   | Configuration ID | Meta → **Facebook Login for Business → Configurations** |
   | Página puente | `https://TU-USUARIO.github.io/cb/instagram.html` |

8. Tocá **Guardar claves** y **Conectar**, y elegí tu cuenta.

## Paso 6: Primer clip

1. En **Nueva publicación**, arrastrá un clip vertical de 10 a 30 segundos.
2. Elegí las redes, escribí el texto y tocá **Publicar**.
3. Mirá el resultado en **Historial**.

## Problemas comunes

| Qué ves | Qué hacer |
|---|---|
| La página de la app no abre | Abrí `iniciar.bat` y dejá la ventana negra abierta. |
| No encuentra **winget** | Instalalo desde [aka.ms/getwinget](https://aka.ms/getwinget) y repetí `instalar.bat`. |
| Error de **redirect URI** | Copiá de nuevo la dirección del tutorial, sin barra al final. |
| TikTok no conecta | Esperá una hora desde que agregaste tu cuenta en **Target users**. |
| El borrador no llega al celular | En el detalle de la publicación: **Reenviar a TikTok**. |
| No aparece **Unified login** | Conectá la app de Meta a un Business portfolio. |
| Instagram no encuentra tu cuenta | Creá una página de Facebook, vinculala a ese Instagram y tocá **Conectar** de nuevo. |

## Importante

- **No compartas tu carpeta de la app:** adentro quedan tus claves. Para recomendarla, pasá el link del proyecto.
- **Para actualizar:** cerrá la app, bajá el ZIP nuevo y copiá su contenido encima de tu carpeta. Tus claves y tu historial se conservan.
