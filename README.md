# ArialatabernaBE
Backend de Ariala Taberna.

## Run (Docker)

1. Arrancar MySQL + API:
   `docker compose up --build`
2. API dispoñible en:
   `http://localhost:8000`
3. Swagger:
   `http://localhost:8000/docs`

## Variables de contorno (API)

- `DATABASE_URL` (ex: `mysql+pymysql://ariala:ariala@db:3306/ariala`)
- `ADMIN_USERNAME`
- `ADMIN_PASSWORD`
- `CORS_ORIGINS` (separadas por coma)
- `RESERVATION_SLOT_CAPACITY` (default: 10)
- `SESSION_SECRET` (opcional; segredo para firmar a cookie de sesión do CRM. Por defecto derívase das credenciais admin)
- `SESSION_TTL_HOURS` (default: 12)

## Configuración da web (táboa `app_config`)

Editable no CRM (pestana *Config*) ou con `PUT /api/v1/admin/config/{key}`:

- `direccion`: enderezo en texto que se amosa na web (por defecto `Zona dos Viños, Vedra`).
- `url-google-maps`: ligazón a Google Maps (`https://maps.app.goo.gl/...` ou `https://www.google.com/maps/...`). Se está baleira, o enderezo amósase sen ligazón.
- `telefono-contacto`, `mail-contacto`, `horario`, `reserva-activa`, `url-img-hone`, `url-hone`.

As claves que falten créanse soas ao arrancar a API.

## Fotos, galería e portadas

- As fotos gárdanse na base de datos (non hai que montar volumes). Ao subilas, o servidor valida que sexan imaxes de verdade, corrixe a orientación, limita o lado maior a 2400 px e crea unha miniatura (640 px). Só se serve JPEG ou PNG (nunca o ficheiro orixinal).
- Cada foto ten unha ligazón interna aleatoria: `/api/v1/photos/{uid}/file` (e `/thumb`).
- `MAX_UPLOAD_MB` (default 15): tamaño máximo por foto. Se hai un nginx/proxy diante da API, sube tamén o seu `client_max_body_size`.
- Público: `GET /api/v1/gallery`, `GET /api/v1/covers`.
- Admin: `GET/POST /admin/photos`, `PUT /admin/photos/{id}`, `POST /admin/photos/move`, `POST /admin/photos/delete`, `PUT /admin/covers`, `GET/POST/PUT/DELETE /admin/photo-folders`.
- Carpetas ocultas (`isPublic: false`) non saen na galería pública. Ao borrar unha carpeta, as súas fotos pasan a "sen carpeta".

## Categorías de eventos

Edítanse no CRM (*Xestión Eventos*): `GET/POST/PUT/DELETE /api/v1/admin/event-categories`, `PUT /admin/event-categories/order`. Ao renomear, actualízanse os eventos; non se pode borrar unha categoría que teña eventos. Opcionalmente cada unha ten nome en castelán e inglés. Público: `GET /api/v1/event-categories`.

## Modo mantemento

- Actívase coa clave de configuración `modo-mantenimiento` (`true`/`false`), desde o CRM (pestana *Config*) ou con `PUT /api/v1/admin/config/modo-mantenimiento`.
- `mensaje-mantenimiento` (opcional) é o texto que ven os visitantes.
- Mentres está activo, a API pública responde `503` (`{"error": {"code": "MAINTENANCE"}}`) agás `/api/v1/status`, `/api/v1/config`, `/api/v1/auth/*` e `/api/v1/admin/*`.
- Ao iniciar sesión no CRM (`POST /api/v1/auth/session` con Basic Auth) o backend fixa unha cookie HttpOnly firmada; con ela a web vese con normalidade aínda en mantemento. `DELETE /api/v1/auth/session` pecha a sesión.

## Endpoints públicos

- `GET /api/v1/status` (estado do modo mantemento)
- `GET /api/v1/menu`
- `GET /api/v1/menu/food`
- `GET /api/v1/menu/wines`
- `GET /api/v1/schedule`
- `GET /api/v1/availability?date=YYYY-MM-DD&partySize=N`
- `POST /api/v1/reservations`
- `GET /api/v1/reservations/{id}`
- `POST /api/v1/reservations/{id}/cancel`
- `POST /api/v1/contacts/projects`

## Endpoints admin (Basic Auth)

- `GET /api/v1/admin/config`
- `PUT /api/v1/admin/config/{key}`
- `POST /api/v1/admin/menu/food`
- `POST /api/v1/admin/menu/wines`
- `POST /api/v1/admin/schedule/day`
- `POST /api/v1/admin/schedule/window`


## Límite de intentos de login
- Tras `LOGIN_MAX_ATTEMPTS` (5) fallos desde a mesma IP, bloquéase `LOGIN_LOCKOUT_MINUTES` (15) minutos: 429 con `Retry-After`, aínda que despois acerte o contrasinal. Un login correcto borra os fallos. Aplícase a `POST /auth/session` e a Basic Auth en `/admin/*`.
- A IP real lese da última entrada de `X-Forwarded-For` cando a petición chega por un proxy local/privado (nginx, Docker). O nginx debe enviar `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`.
- A conta vive en memoria do proceso (con varios workers cada un leva a súa).

## Imaxes dos pratos/viños
- `POST /api/v1/admin/menu/image` (multipart `file`) garda a foto (mesmo procesado que a galería, táboa `photos` con `in_gallery=false`) e devolve `{url, thumbUrl}`; esa `url` vai en `imageUrl` do prato/viño. Non aparecen na galería nin nas portadas.
- Os items xa non gardan base64: se `imageUrl` chega como data URL (clientes antigos) conviértese a ficheiro. Ao arrancar migran as imaxes base64 que xa había. Ao cambiar/borrar un item bórrase a foto interna se ninguén máis a usa.


## Horario de cociña
Clave de configuración `horario-cocina` (liñas separadas por `|`). Amósase na carta (apartado Cociña) e en Reservas; baleira = non se amosa.

## Fotos agochadas e icona da web
- Unha foto pode estar **agochada** (`isHidden`): fica na biblioteca do admin pero non sae na galería pública. Pódese subir xa agochada (campo `hidden`) ou cambiar con `PUT /admin/photos/{id}` ou en bloque con `POST /admin/photos/visibility` (`{ids, hidden}`).
- A icona da web gárdase na config `icono-web` (uid dunha foto). `GET /api/v1/photos/{uid}/icon` devolve un PNG cadrado de 256×256 (público, tamén en mantemento). Baleiro = icona por defecto.
- A columna `photos.is_hidden` engádese soa ao arrancar.

## Analítica propia
- A web pública avisa de cada páxina vista en `POST /api/v1/analytics/collect` (tamén en mantemento). **Sen cookies e sen gardar a IP**: só un hash diario non reversible (IP + user-agent + sal secreto + día) para contar visitantes únicos, máis dispositivo, navegador, idioma e orixe (só o dominio). Ignórase bots, `/crm` e os ids de reserva (`/reservas/xxx` cóntase como `/reservas`).
- Admin: `GET /api/v1/admin/analytics/summary?days=30` (1–365): visitas, visitantes (suma dos únicos de cada día), xente agora (5 min), serie diaria, seccións, páxinas, orixes, dispositivos, navegadores e idiomas. No CRM: pestana **Estatísticas**.
- Táboa `page_views` (créase soa). Bórranse as visitas de máis de 400 días ao arrancar.
- Se tes varios workers/réplicas da API, o antirrebote e o límite por IP son por proceso.

## Imaxes dos eventos
As imaxes dos eventos gárdanse sempre como ficheiro (URL `/api/v1/photos/<uid>/file`), nunca en base64: ao gardar un evento cunha imaxe base64 conviértese; ao arrancar migráronse as antigas e repáranse as que apuntaban á súa propia ruta `/events/evt_N/image`.

## Rider técnico (ficheiro descargable)
- CRM → Config → **Rider técnico**: sube un PDF, PNG ou JPG (máx. `MAX_UPLOAD_MB`, 15 por defecto). Amósase na páxina de Proxectos, debaixo do título e antes do formulario, cun botón de descarga. Sen ficheiro, non se amosa nada.
- API: `GET /api/v1/site-files` (listado público), `GET /api/v1/site-files/rider-tecnico` (descarga), `POST|DELETE /api/v1/admin/site-files/rider-tecnico` (admin). O tipo valídase polo contido real do ficheiro; gárdase na táboa `site_files`.

## Regras das reservas (editables desde o CRM)
CRM → Reservas → **Regras das reservas**. Gárdanse na config (`app_config`) e valídanse no servidor:
`reservas-max-por-slot` (reservas á mesma hora; por defecto o valor de `RESERVATION_SLOT_CAPACITY`), `reservas-max-persoas` (6) e `reservas-min-persoas` (1) por reserva, `reservas-max-persoas-slot` (total de comensais por hora, 0 = sen límite), `reservas-duracion-slot` (10–120 min, 30), `reservas-antelacion-horas` (0 = sen mínimo) e `reservas-dias-max` (0 = sen límite).
Aplícanse á disponibilidade (`GET /availability`, motivo `FULL` ou `PARTY_SIZE`) e á creación (`POST /reservations`, 400/409). Os valores iniciais crébanse ao arrancar; despois mandan os do CRM, non a variable de entorno.

## Crear reservas desde o CRM
`POST /api/v1/admin/reservations` (admin): `{date, time, partySize, customer:{name, phone?, email?}, notes?, status: CONFIRMED|PENDING, ignoreLimits?, sendEmail?}`. Por defecto queda confirmada, envía o correo de confirmación se hai correo, e devolve 409 se o slot está cheo (con `ignoreLimits: true` créase igualmente). Non se aplican antelación mínima nin días máximos, e o máximo de persoas por reserva pode superarse desde o CRM.

## Plantillas de email

Os emails usan `app/email_templates/_base.html` (cabeceira/pé con logos) e `_macros.html`.
Os logos (`assets/`) van incrustados no correo (CID), non precisan URL externa.
O pé toma enderezo, teléfono e email da configuración do CRM. Cada plantilla ten versión `.html` e `.txt`.

## Enlaces de reserva

O enlace público de cada reserva usa un UUID aleatorio (`/reservas/<uuid>`), non o id numérico.
Os enlaces antigos `resv_N` xa non serven; as reservas existentes reciben o seu UUID ao arrancar.
