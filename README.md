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
- `SESSION_SECRET` (opcional; segredo para firmar a cookie de sesión do CMR. Por defecto derívase das credenciais admin)
- `SESSION_TTL_HOURS` (default: 12)

## Configuración da web (táboa `app_config`)

Editable no CMR (pestana *Config*) ou con `PUT /api/v1/admin/config/{key}`:

- `direccion`: enderezo en texto que se amosa na web (por defecto `Zona dos Viños, A Estrada`).
- `url-google-maps`: ligazón a Google Maps (`https://maps.app.goo.gl/...` ou `https://www.google.com/maps/...`). Se está baleira, o enderezo amósase sen ligazón.
- `telefono-contacto`, `mail-contacto`, `horario`, `reserva-activa`, `url-img-hone`, `url-hone`.

As claves que falten créanse soas ao arrancar a API.

## Modo mantemento

- Actívase coa clave de configuración `modo-mantenimiento` (`true`/`false`), desde o CMR (pestana *Config*) ou con `PUT /api/v1/admin/config/modo-mantenimiento`.
- `mensaje-mantenimiento` (opcional) é o texto que ven os visitantes.
- Mentres está activo, a API pública responde `503` (`{"error": {"code": "MAINTENANCE"}}`) agás `/api/v1/status`, `/api/v1/config`, `/api/v1/auth/*` e `/api/v1/admin/*`.
- Ao iniciar sesión no CMR (`POST /api/v1/auth/session` con Basic Auth) o backend fixa unha cookie HttpOnly firmada; con ela a web vese con normalidade aínda en mantemento. `DELETE /api/v1/auth/session` pecha a sesión.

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
