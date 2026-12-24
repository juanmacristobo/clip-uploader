# Tutorial: poner a andar Clip Uploader en tu PC

Al terminar vas a poder publicar un clip en Instagram, YouTube y TikTok desde una sola pantalla. Es gratis y lo de este tutorial se hace una sola vez.

**No hace falta hacer las tres redes.** Cada una funciona por separado: podés hacer solo YouTube y volver otro día por las demás.

| Paso | Qué hacés | ¿Es necesario? |
|:---:|---|---|
| [1](#paso-1-instalar-la-app) | Instalar la app | Sí |
| [2](#paso-2-tu-página-web-gratis) | Publicar una página web gratis | Sí, la piden las tres redes |
| [3](#paso-3-tiktok) | Claves de TikTok | Si querés TikTok |
| [4](#paso-4-youtube) | Claves de YouTube | Si querés YouTube |
| [5](#paso-5-instagram) | Claves de Instagram | Si querés Instagram |
| [6](#paso-6-primera-publicación) | Publicar el primer clip | Sí |

**Qué necesitás:** Windows 10 u 11, una cuenta de [GitHub](https://github.com/signup) (gratis), una cuenta de Google y las cuentas donde querés publicar.

> Las consolas de Meta, Google y TikTok cambian seguido. Estos pasos son de diciembre de 2026. Si un botón tiene otro nombre, buscá el más parecido.

## Antes de empezar: cinco palabras que se repiten

- **App (en la consola de una red):** una ficha que creás en Meta, Google o TikTok para que esa red reconozca a tu Clip Uploader. No es un programa nuevo, es un registro.
- **Claves (ID y secret):** el "usuario y contraseña" de esa ficha. El *ID* identifica a tu app. El *secret* demuestra que sos vos, así que **no se comparte nunca**.
- **OAuth:** el sistema por el que una red le da permiso a tu app sin que le des tu contraseña. Vos aprobás en la página de la red, y la red le entrega a la app un *token*.
- **Token:** la llave que recibe la app después de que aprobás. Con ella publica en tu cuenta. Queda guardada en tu PC.
- **Redirect URI:** la dirección a la que la red te devuelve después de aprobar. Tiene que estar escrita **igual, letra por letra**, en la consola de la red y en la app.

En resumen: creás una *app* en cada red, copiás sus *claves* a Clip Uploader, tocás **Conectar**, aprobás, y la red te devuelve por la *redirect URI* con un *token*.

---

## Paso 1: Instalar la app

1. En la [página del proyecto](https://github.com/juanmacristobo/clip-uploader), tocá **Code → Download ZIP**.
2. Clic derecho en el ZIP → **Extraer todo**. Elegí una carpeta que no vayas a mover, por ejemplo el Escritorio.
3. Entrá a la carpeta y hacé doble clic en **`instalar.bat`**. Si Windows muestra "Windows protegió su PC", tocá **Más información → Ejecutar de todas formas**.
4. Esperá a que diga **Listo**. Puede pedirte permiso de administrador.
5. Doble clic en **`iniciar.bat`**. Se abre http://localhost:8000 en tu navegador.

Qué instala:

- **uv:** baja Python y todo lo que la app necesita para arrancar.
- **FFmpeg:** revisa si tu clip cumple lo que pide cada red y saca las miniaturas.
- **cloudflared:** abre un enlace temporal para los clips largos de Instagram.

La ventana negra **es** la app: si la cerrás, se apaga. Para volver a usarla, otra vez `iniciar.bat`.

**Listo si:** en **Ajustes → Herramientas** ves ✓ en ffprobe y en cloudflared.

## Paso 2: Tu página web gratis

Las redes piden una página pública con tu política de privacidad. Además, Meta solo acepta una *redirect URI* (la dirección a la que te devuelve después de aprobar) que empiece con `https`, y tu app vive en `http://localhost`. Se resuelve con una **página puente**: una página `https` tuya que recibe esa vuelta y te reenvía al instante a la app.

Las páginas ya están hechas, en la carpeta `docs/sitio`. Las publicás con **GitHub Pages**, el alojamiento gratuito de GitHub:

1. En GitHub, tocá **New repository**. De nombre poné exactamente `TU-USUARIO.github.io`, con tu usuario de GitHub. Dejalo en **Public** y tocá **Create repository**.
2. Tocá **uploading an existing file**. Arrastrá **todo lo que hay adentro** de `docs/sitio`, incluida la carpeta `cb`, y tocá **Commit changes**.
3. Esperá uno o dos minutos y abrí `https://TU-USUARIO.github.io/`. Si no aparece, revisá en el repositorio **Settings → Pages** que la fuente sea la rama `main`.

Te quedan estas direcciones. Anotalas, porque las vas a pegar varias veces:

| Para qué | Dirección |
|---|---|
| Página principal | `https://TU-USUARIO.github.io/` |
| Política de privacidad | `https://TU-USUARIO.github.io/privacidad.html` |
| Términos de servicio | `https://TU-USUARIO.github.io/terminos.html` |
| Página puente de Instagram | `https://TU-USUARIO.github.io/cb/instagram.html` |

No borres ese repositorio: Google y Meta dependen de él.

> GitHub muestra en público el mail con el que subís archivos. Para ocultarlo, activá **Keep my email addresses private** en [GitHub → Settings → Emails](https://github.com/settings/emails) **antes** de subirlos.

**Listo si:** se abren las cuatro direcciones. La página puente te va a mandar a `localhost:8000`; es justo lo que tiene que hacer.

---

## Paso 3: TikTok

Hacelo primero: habilitar tu cuenta puede tardar hasta una hora.

Concepto nuevo: **Sandbox** es una versión de prueba de tu app que funciona sin que TikTok la revise, solo para las cuentas que vos agregues (hasta 10).

1. Entrá a [developers.tiktok.com](https://developers.tiktok.com/), iniciá sesión y andá a **Manage apps → Connect an app**. Como dueño elegí tu cuenta individual y poné un nombre.
2. Al lado del nombre de la app, cambiá **Production** por **Sandbox → Create Sandbox**, poné un nombre y tocá **Confirm**.
3. En **App details** completá:
   - **App icon:** el archivo `docs/icono.png`.
   - **Category:** Productivity, o Tools / Utilities.
   - **Description:** `Personal tool to upload my own short videos from my computer to my TikTok account as drafts or posts.`
   - **Terms of Service URL** y **Privacy Policy URL:** las del paso 2.
   - **Platforms:** solo **Desktop**. Con Web, TikTok no acepta `http://localhost`.
4. En **Add products**, agregá **Login Kit** y **Content Posting API**.
5. En **Login Kit**, como Redirect URI de Desktop poné: `http://localhost:8000/auth/tiktok/callback`
6. En **Content Posting API**, activá **Direct Post**.
7. En **Scopes** (los permisos de la app) tienen que estar `user.info.basic`, `video.upload` y `video.publish`. Si querés ver métricas, sumá `video.list`.
8. Tocá **Apply changes**.
9. En **Sandbox settings → Target users → Add account**, iniciá sesión con la cuenta de TikTok donde vas a publicar.
10. En Clip Uploader, andá a **Cuentas → TikTok** y pegá el **Client key** y el **Client secret** (las claves de tu app, en **Credentials**). Tocá **Guardar claves** y después **Conectar**.

Si sumaste `video.list`, activá **Métricas de TikTok** en **Ajustes** y tocá **Reconectar**.

**Listo si:** la tarjeta de TikTok dice "Conectada como…".

**Cómo publica:** el video llega como borrador a tu bandeja de TikTok y lo terminás de publicar desde el celular. Es lo que permite TikTok sin una auditoría.

## Paso 4: YouTube

Concepto nuevo: la **pantalla de consentimiento** es la página donde Google te pregunta si dejás que la app suba videos a tu canal. Si queda en modo *Testing*, el permiso vence cada 7 días. Por eso al final la publicás.

**Crear el proyecto**

1. Entrá a [console.cloud.google.com](https://console.cloud.google.com/). En el selector de proyectos de arriba, tocá **New project**, ponele `clip-uploader` y tocá **Create**. Fijate que quede seleccionado.
2. Menú ☰ → **APIs & Services → Library**. Buscá **YouTube Data API v3** y tocá **Enable**.
3. Menú ☰ → **Google Auth Platform → Get started**. Nombre: `Clip Uploader`. Mail: el tuyo. En **Audience** elegí **External**. Terminá con **Create**.
4. **Data access → Add or remove scopes**. Marcá `.../auth/youtube.upload` (subir videos) y `.../auth/youtube.readonly` (ver el nombre de tu canal y las métricas). Tocá **Update** y **Save**.

**Crear las claves**

5. **Clients → Create client**, tipo **Web application**. En **Authorized redirect URIs** agregá: `http://localhost:8000/auth/youtube/callback`
6. Tocá **Create**. En Clip Uploader, andá a **Cuentas → YouTube**, pegá el **Client ID** y el **Client secret** y tocá **Guardar claves**. Copiá el secret en el momento: después Google no lo vuelve a mostrar completo.

**Demostrar que la página es tuya**

7. Entrá a [Search Console](https://search.google.com/search-console) con la misma cuenta de Google. **Agregar propiedad → Prefijo de URL** → `https://TU-USUARIO.github.io/`.
8. Elegí **Archivo HTML**, descargalo, subilo a tu repositorio del paso 2 (**Add file → Upload files**), esperá un minuto y tocá **Verificar**. No borres ese archivo después.

**Publicar la app**

9. En **Google Auth Platform → Branding**, cargá la página principal y la política de privacidad del paso 2. En dominios autorizados poné `TU-USUARIO.github.io`. Guardá.
10. **Audience → Publish app → Confirm**. Tiene que decir **In production**. No hace falta pedir la verificación.
11. En Clip Uploader tocá **Conectar**. Google va a avisar que no verificó la app, y es normal porque la app es tuya: **Configuración avanzada → Ir a Clip Uploader**.

**Listo si:** la tarjeta de YouTube dice "Conectada como…" con el nombre de tu canal.

## Paso 5: Instagram

Es el paso más largo. Antes, revisá que la cuenta donde vas a publicar sea **profesional** (Creador o Empresa) y **pública**: en la app de Instagram, Configuración → *Tipo de cuenta y herramientas*.

Conceptos nuevos:

- **Portfolio de negocio:** la carpeta de Meta que agrupa tu app y tus cuentas. Es gratis y no necesitás una empresa.
- **Configuración:** una lista guardada en Meta con los permisos que pide tu app y el tipo de *token* (la llave) que recibe. Se identifica con un número, el **Configuration ID**.
- **Tester:** una cuenta que puede usar tu app sin que Meta la revise. Como la usás solo vos, alcanza.

Tu Facebook personal sirve para entrar como dueño de la app. No tiene que estar vinculado con el Instagram donde publicás.

**Crear la app**

1. Entrá a [developers.facebook.com/apps](https://developers.facebook.com/apps) y tocá **Create App**. Elegí el caso de uso **Manage messaging & content on Instagram**. Si no aparece, elegí **Other** y tipo **Business**.
2. Cuando pida un **Business portfolio**, creá uno o elegí el tuyo. Es necesario: sin portfolio no aparece la opción del paso siguiente.
3. Dentro de Instagram, abrí **API setup with Unified login**.

**Crear la configuración**

4. Tocá **Create new configuration** y elegí:
   - Login variation: **General**
   - Access token: **System-user access token**, vencimiento **Never** (así no tenés que reconectar)
   - Assets: solo tu cuenta de **Instagram**. Si te la pide, iniciá sesión con la cuenta de los clips.
   - Permisos: `instagram_basic` e `instagram_content_publish`. Para ver vistas y compartidos, sumá `instagram_manage_insights` y `pages_read_engagement`. Si Meta no te deja sacar alguno de los que vienen marcados, dejalo.
5. Como **Redirect URL** poné tu página puente: `https://TU-USUARIO.github.io/cb/instagram.html`. Guardá.

**Agregar tu cuenta como tester**

6. En **App roles → Roles → Add People**, elegí **Instagram Tester** y escribí el usuario de tu cuenta de clips.
7. En la compu, iniciá sesión en Instagram **con esa cuenta** y abrí [instagram.com/accounts/manage_access](https://www.instagram.com/accounts/manage_access/). En **Invitaciones de evaluador**, tocá **Aceptar**. En el celular muchas veces no aparece.

**Pasar las claves a la app**

8. En Clip Uploader, andá a **Cuentas → Instagram** y pegá:
   - **App ID** y **App secret:** en Meta, **App settings → Basic**. Ojo, no son el "Instagram app ID" ni el "Instagram app secret".
   - **Configuration ID:** en Meta, **Facebook Login for Business → Configurations**.
   - **Página puente:** la misma dirección del punto 5, letra por letra.
9. Tocá **Guardar claves**, después **Conectar**, y elegí tu cuenta de Instagram.

El botón **Generate token** de Meta no hace falta: la app consigue el token sola al conectar.

**Listo si:** la tarjeta de Instagram dice "Conectada como…" con el usuario de tus clips.

---

## Paso 6: Primera publicación

1. Si querés que la app detecte sola los clips que exportás, elegí tu carpeta en **Ajustes → Carpeta vigilada**. Por defecto mira la carpeta `Clips` dentro de tus Videos.
2. En **Nueva publicación**, arrastrá un clip vertical de 10 a 30 segundos.
3. Marcá las redes, escribí el texto y tocá **Publicar**.
4. Mirá el resultado en **Historial**. Si una red falla, ahí está el motivo y el botón **Reintentar**.

## Problemas comunes

| Qué ves | Qué hacer |
|---|---|
| `instalar.bat` dice que no encuentra **winget** | Instalá "Instalador de aplicación" desde [aka.ms/getwinget](https://aka.ms/getwinget) y ejecutalo de nuevo. |
| La página no abre | Fijate que la ventana negra siga abierta. Si no, `iniciar.bat`. |
| La ventana negra dice que el puerto 8000 está en uso | La app ya está abierta en otra ventana, o lo usa otro programa. Cerralo y probá de nuevo. |
| Error de **redirect URI** al conectar | La dirección de la consola y la de la tarjeta en **Cuentas** tienen que ser idénticas, sin barra al final. |
| Google: **"no verificó esta app"** | Es normal: **Configuración avanzada → Ir a Clip Uploader**. |
| YouTube se desconecta cada semana | La app de Google quedó en *Testing*. Publicala (paso 4, punto 10). |
| La miniatura de YouTube no se pone | Verificá tu canal con el teléfono en [youtube.com/verify](https://www.youtube.com/verify). |
| TikTok no te deja conectar | Tu cuenta tiene que estar en **Target users**. Puede tardar hasta una hora. |
| El borrador de TikTok no llega al celular | En el detalle de la publicación, tocá **¿No te llegó? Reenviar a TikTok**. |
| Meta no muestra **Unified login** | La app no está en un portfolio de negocio. Conectala a uno. |
| Meta: **"Enter a valid HTTPS URL"** | Ahí va tu página puente, no `http://localhost`. |
| Instagram se conecta, pero no encuentra tu cuenta | Revisá que la configuración tenga tu Instagram en **Assets**. Si sigue igual, creá una página de Facebook (gratis), vinculala a ese Instagram y reconectá. |

## Cuidá tus claves

- Quedan en el archivo `.env`, dentro de la carpeta de la app, y los tokens en `data`. **No compartas esa carpeta ya configurada:** quien la tenga puede publicar en tus cuentas. Para pasarle la app a alguien, mandale el link del proyecto.
- Si un secret se filtró, generá uno nuevo en la consola de esa red, cargalo en **Cuentas → Cambiar claves** y reconectá.

## Actualizar a una versión nueva

1. Cerrá la app y bajá el ZIP nuevo.
2. Descomprimilo y copiá su contenido **encima** de tu carpeta, aceptando reemplazar los archivos.
3. Abrí `iniciar.bat`. Tu `.env` y tu carpeta `data` no vienen en el ZIP, así que tus claves, cuentas e historial quedan como estaban.

## Fuentes

- Meta: [Unified login, primeros pasos](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/get-started) y [requisitos y problemas](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/eligibility-and-troubleshooting)
- TikTok: [Sandbox](https://developers.tiktok.com/docs/en/add-a-sandbox) y [Login Kit para Desktop](https://developers.tiktok.com/docs/en/login-kit-desktop)
- Google: [publicar la app](https://support.google.com/cloud/answer/15549945)
