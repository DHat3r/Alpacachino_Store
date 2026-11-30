# AlpacachinoStore

Tienda chilena de manga y cómics con un foro donde la comunidad comenta cada tomo.
El pago activo es **transferencia bancaria manual**: el cliente reserva su pedido, transfiere,
y el administrador confirma el pago a mano. Incluye un **bot de WhatsApp** que responde precios,
stock y estado de pedidos, y avisa a la tienda de las posibles ventas (sección 7). Las pasarelas en
línea están fuera del alcance actual; el código de Mercado Pago y Webpay existe pero no es el flujo activo.

| Capa | Tecnología |
|---|---|
| Backend | FastAPI, SQLAlchemy, Alembic, Celery + Redis |
| Base de datos | PostgreSQL en Supabase (el de Docker solo para pruebas) |
| Frontend | React 18, TypeScript, Vite, Tailwind v4, TanStack Query, Zustand |
| Bot | WhatsApp Cloud API (Meta), con comandos fijos |
| Despliegue | Vercel (tienda), Render (API y Redis, plan gratuito), Supabase (base y Storage) |
| Correo en desarrollo | Mailhog |

> La referencia detallada de cada endpoint está en [`docs/API.md`](docs/API.md).
> El sistema visual del frontend está en [`docs/DISENO.md`](docs/DISENO.md).

---

## Demo en producción

| | |
|---|---|
| **Tienda** | https://alpacachino-store.vercel.app/ |
| **API** | https://alpacachino-api.onrender.com (estado: `/api/health`) |

```
 Navegador ──▶ Vercel (tienda React, estática)
                  │  VITE_API_URL
                  ▼
              Render (API FastAPI + Redis, plan gratuito) ──▶ Supabase (PostgreSQL y Storage)
                  ▲
 WhatsApp ──▶ Meta ──┘  POST firmado a /api/webhooks/whatsapp
```

> **La API corre en el plan gratuito de Render:** se duerme tras unos 15 minutos sin visitas y la
> primera petición tarda cerca de un minuto en despertarla. La documentación interactiva (`/docs`)
> está oculta en producción (`DEBUG=false`); la referencia de endpoints está en la sección 6.

Capturas tomadas en producción el 29-11-2026. El catálogo es el real (192 títulos, todavía sin
portadas: se ve el marcador de la alpaca). En las del panel de administración el nombre de usuario
se reemplazó por «cliente».

| | |
|---|---|
| <img src="docs/img/portada.jpg" alt="Portada de la tienda" width="100%"><br>**Portada** | <img src="docs/img/catalogo.jpg" alt="Catálogo con filtros, orden y búsqueda" width="100%"><br>**Catálogo**: búsqueda, categorías, orden y stock |
| <img src="docs/img/ficha-producto.jpg" alt="Ficha de producto" width="100%"><br>**Ficha de producto**: precio, stock, despacho y reseñas | <img src="docs/img/admin-resumen.jpg" alt="Panel de administración, pestaña Resumen" width="100%"><br>**Panel admin, Resumen**: métricas y estado del sistema |
| <img src="docs/img/admin-inventario.jpg" alt="Panel de administración, pestaña Inventario" width="100%"><br>**Panel admin, Inventario**: paginado, con orden por columna y ajuste de stock | <img src="docs/img/catalogo-movil.jpg" alt="Catálogo en celular" width="60%"><br>**En celular** |

---

## 1. Cómo funciona, de punta a punta

### 1.1 El camino de una compra

```
 Cliente                       API                              Administrador
 ───────                       ───                              ─────────────
 navega catálogo ───────────▶  GET /products
 se registra / entra ───────▶  POST /auth/register · /auth/login
 arma el carrito (en el navegador, Zustand)
 confirma el pedido ────────▶  POST /orders/checkout
                               · valida productos activos
                               · RESERVA stock (atómico, sin sobreventa)
                               · calcula precios y envío en el servidor
                               · crea el pedido PENDING con vencimiento
                               ◀── order_id + datos de transferencia
 transfiere desde su banco
 ve el pedido y la cuenta
 regresiva ─────────────────▶  GET /orders/{id}
                                                              ve el pedido PENDING
                               PATCH /orders/admin/{id}/status ◀── marca PAID
                               · la reserva pasa a venta firme
                               · se registra el pago manual
                                                              prepara y despacha
                               PATCH …/status ◀──────────────  SHIPPED → DELIVERED
 reseña el tomo comprado ───▶  POST /forum/posts (con rating)
```

Tres reglas sostienen todo el flujo:

1. **El servidor manda en los precios.** El carrito solo envía `product_id` y cantidad; el
   subtotal, el envío y el total se calculan en el backend con el precio vigente.
2. **El stock se reserva, no se descuenta a ciegas.** Al hacer checkout se ejecuta un
   `UPDATE … WHERE quantity >= :qty` atómico. Si dos personas compran el último tomo a la vez,
   una de las dos recibe `409`. Cada cambio de stock deja un registro en `inventory_movements`.
3. **Las reservas vencen.** Un pedido `PENDING` guarda stock hasta `expires_at`. Si no se paga,
   una tarea de Celery lo pasa a `EXPIRED` y devuelve el stock (en la demo gratuita de Render no
   corre el worker; ver 1.6).

### 1.2 Estados de un pedido

```
            ┌──────────▶ PAID ──────▶ SHIPPED ──────▶ DELIVERED
            │             │
 PENDING ───┤             └────────▶ CANCELLED   (repone el stock vendido)
            ├──────────▶ CANCELLED  (el cliente o el admin; libera la reserva)
            ├──────────▶ EXPIRED    (automático; libera la reserva)
            └──────────▶ FAILED     (libera la reserva)
```

`FAILED`, `EXPIRED`, `CANCELLED` y `DELIVERED` son finales. Cualquier otra transición devuelve
`409`. Qué le pasa al stock en cada salto:

| Transición | Efecto en inventario |
|---|---|
| (checkout) → `PENDING` | `quantity − n`, `reserved + n` |
| `PENDING` → `PAID` | `reserved − n` (la unidad ya estaba descontada) |
| `PENDING` → `CANCELLED` / `EXPIRED` / `FAILED` | `quantity + n`, `reserved − n` |
| `PAID` → `CANCELLED` | `quantity + n` (reposición con auditoría) |

### 1.3 Plazo de la reserva

El plazo depende del medio de pago y lo informa `GET /api/config` (`reservation_minutes`),
así el frontend nunca lo escribe a mano:

- `PAYMENT_PROVIDER=manual` → `MANUAL_PAYMENT_HOURS` (24 h por defecto).
- Con una pasarela en línea → `STOCK_RESERVATION_MINUTES` (15 min por defecto).

### 1.4 Foro y reseñas

El foro tiene dos tipos de publicación: **discusión** (sin `rating`) y **reseña** (con `rating`
de 1 a 5 y un `product_id`). Para reseñar hay que haber comprado el producto: el backend exige
un pedido `PAID` que lo contenga, y solo se permite una reseña por usuario y producto.
Los borrados son lógicos (`is_hidden`), así el equipo de moderación puede revisarlos.
Cualquier usuario puede reportar una publicación o comentario; moderadores y administradores
resuelven los reportes, y pueden ocultar, fijar o cerrar hilos.

### 1.5 Roles

| Rol | Puede |
|---|---|
| `customer` | Comprar, ver sus pedidos, publicar y comentar, reportar |
| `moderator` | Todo lo anterior + moderar el foro (ocultar, fijar, cerrar, resolver reportes) |
| `admin` | Todo + catálogo, inventario, pedidos de todos, usuarios y panel de métricas |

### 1.6 Tareas en segundo plano

Celery (worker + beat) corre tres tareas programadas, en zona horaria `America/Santiago`:

| Tarea | Frecuencia | Qué hace |
|---|---|---|
| `expire_reservations` | cada 60 s | Pasa a `EXPIRED` los pedidos vencidos y libera su stock |
| `daily_report` | 08:00 | Envía al admin un resumen de pedidos, ingresos y stock bajo |
| `ping` | cada 5 min | Latido de prueba del worker |

Además, el correo de confirmación del pedido se envía con `send_order_confirmation`
(por SMTP; en desarrollo se ve en Mailhog).

> **En la demo de producción no hay worker ni beat:** son servicios de pago en Render y se dejaron
> fuera de `render.yaml`. Consecuencia: las reservas vencidas **no se liberan solas** (un pedido
> sin pagar mantiene su stock hasta que se cancela desde «Mis pedidos» o el panel admin) y no
> llega el resumen diario. Con `docker compose up` en local todo funciona como se describe arriba.

### 1.7 Privacidad

`DELETE /api/auth/me` **anonimiza** la cuenta en vez de borrarla: se pierden los datos
personales y el acceso, pero se conservan los pedidos (obligación tributaria) y el foro queda
con «usuario eliminado». El registro guarda la fecha y la versión de los términos aceptados.

---

## 2. Estructura del repositorio

```
Alpacachino_Store/
├── back/                    API (FastAPI)
│   ├── app/
│   │   ├── main.py          punto de entrada, CORS, cabeceras de seguridad
│   │   ├── api/routes/      auth, products, orders, payments, admin, forum, config, health, webhooks
│   │   ├── api/deps.py      usuario actual y control de roles
│   │   ├── models/          tablas SQLAlchemy
│   │   ├── schemas/         validación de entrada/salida (Pydantic)
│   │   ├── services/        inventario, pagos, correo, keepalive, bot y cliente de WhatsApp
│   │   ├── tasks.py         tareas Celery
│   │   └── worker.py        configuración de Celery y calendario (beat)
│   ├── alembic/             migraciones
│   ├── scripts/             seed_demo.py, import_catalog.py, check_db.py
│   └── tests/               pruebas (pytest)
├── front/                   Tienda (React + Vite)
├── docs/
│   ├── API.md               referencia de endpoints
│   ├── DISENO.md            sistema visual, modo oscuro, panel de administración
│   └── img/                 capturas de producción del README
├── .github/workflows/ci.yml pytest + build/tests del front + imágenes Docker
├── docker-compose.yml       db, redis, api, worker, beat, web, mailhog, adminer
├── render.yaml              despliegue del backend en Render (API y Redis, plan gratuito)
├── front/vercel.json        despliegue del frontend en Vercel
└── .env.example             variables de entorno documentadas
```

`PASOS_A_SEGUIR.md` (hoja de ruta) y `DEPLOY.md` (despliegue) son notas locales: están en
`.gitignore` y no se versionan.

---

## 3. Puesta en marcha local

Requisitos: Docker Desktop abierto y un proyecto de Supabase. La base de datos es **Supabase**:
la API, el worker y beat se conectan con `DATABASE_URL`. El PostgreSQL de Docker (`db`) ya no
se levanta por defecto; queda en el perfil `local-db` para las pruebas o para trabajar sin
conexión.

```bash
cp .env.example .env          # completa DATABASE_URL y las claves de Supabase (sección 4)
docker compose up -d
docker compose exec -T api python scripts/check_db.py        # confirma que conecta a Supabase
docker compose exec -T api alembic upgrade head              # deja el esquema al día
```

Sin conexión, deja `DATABASE_URL` vacía y levanta también la base local:
`docker compose --profile local-db up -d`.

| Servicio | Dirección |
|---|---|
| Tienda (frontend) | http://localhost:5173 |
| API | http://localhost:8001 (puerto de `API_PORT`; `.env.example` trae 8000) |
| Documentación interactiva | http://localhost:8001/docs (solo con `DEBUG=true`) |
| Correos de prueba (Mailhog) | http://localhost:8025 |
| Adminer (base de datos) | http://localhost:8081 (perfil `tools`) |
| PostgreSQL local | `localhost:5433` (perfil `local-db`) |

`seed_demo.py` crea categorías, ~48 productos, 5 usuarios `@demo.cl`, hilos del foro y pedidos
en todos los estados. Es idempotente; con `--reset` lo regenera. Los usuarios demo comparten la
clave `Demo1234`. **Solo contra la base local: con `DATABASE_URL` definida escribiría en Supabase.**

Apagar y encender:

```bash
docker compose stop        # apaga, conserva contenedores y datos
docker compose up -d       # vuelve a encender
docker compose down        # elimina contenedores (los datos siguen en el volumen)
```

### Pruebas

```bash
docker compose --profile local-db up -d db    # las pruebas usan el PostgreSQL local
docker compose exec -T api pytest
```

La suite crea su propia base `<POSTGRES_DB>_test` en el PostgreSQL local y **nunca toca
Supabase**: `conftest.py` vacía `DATABASE_URL` antes de cargar la app. En el front, `npm test` corre Vitest. La CI
(`.github/workflows/ci.yml`) ejecuta ambas en cada push o PR a `main`/`develop`, valida las
migraciones y construye las imágenes Docker de producción.

### Scripts del backend

```bash
docker compose exec -T api python scripts/seed_demo.py [--reset]
docker compose exec -T api python scripts/import_catalog.py --file data/catalogo.xlsx --dry-run
docker compose exec -T api python scripts/check_db.py [--loop 5]
```

`import_catalog.py` carga un Excel con columnas `sku`, `titulo`, `precio` y `stock` (obligatorias)
y `autor`, `editorial`, `descripcion`, `categoria` (opcionales); acepta precios como `$12.990`.
`--dry-run` valida sin escribir y `--limit N` procesa solo las primeras filas. Si el SKU ya existe,
actualiza el producto en vez de duplicarlo.

`clean_marketplace.py` convierte el Excel extraído de Facebook Marketplace (columnas `Título del
Manga`, `Editorial`, `Tomo / Volumen`, `Condición`, `Precio (CLP)`) al formato del importador:
genera SKU estables (`MP-…`), corrige columnas corridas y erratas, asigna categoría y deja una hoja
`revisar` con lo que conviene mirar a mano. Los casos especiales (filas con todo en el título,
títulos mal escritos) están en los diccionarios del principio del script.

```bash
docker compose cp Archivos/catalogo.xlsx api:/tmp/catalogo.xlsx
docker compose exec -T api python scripts/clean_marketplace.py --file /tmp/catalogo.xlsx --out /tmp/limpio.xlsx
docker compose exec -T api python scripts/import_catalog.py --file /tmp/limpio.xlsx --dry-run
```

`check_db.py` comprueba la conexión configurada y muestra el latido de stock.

### Frontend sin Docker

```bash
cd front
npm install
npm run dev        # http://localhost:5173 (proxy /api → localhost:8001)
npm run build      # tsc + vite build
npm test           # Vitest
npm run schema     # regenera src/api/schema.d.ts desde back/openapi.json
```

En producción el front usa `VITE_API_URL` para apuntar a la API; `VITE_PROXY_TARGET` cambia el
destino del proxy en desarrollo. `VITE_WHATSAPP_NUMBER` (número con código de país, por ejemplo
`56912345678`) activa el botón flotante de WhatsApp; sin ella el botón no se muestra. Se define en
Vercel, no en el código.

---

## 4. Configuración (`.env`)

Las variables más importantes. La lista completa, comentada, está en `.env.example`.

| Variable | Para qué |
|---|---|
| `SECRET_KEY` | Firma de los JWT (mínimo 32 caracteres) |
| `ENV`, `DEBUG` | `production` activa HSTS; `DEBUG=false` oculta `/docs` |
| `DATABASE_URL` | Conexión a la base de Supabase (cadena del *Session pooler*, puerto 5432). Si está vacía se usan las `POSTGRES_*` del Docker local |
| `SUPABASE_URL`, `SUPABASE_SECRET_KEY` | API de Supabase: Storage (portadas) y el latido de `/health`. **No** conectan la base de datos |
| `BACKEND_CORS_ORIGINS`, `PUBLIC_SITE_URL`, `PUBLIC_API_URL` | Orígenes permitidos (lista exacta, sin comodines) y URLs públicas del sitio y de la API. El bot usa `PUBLIC_SITE_URL` en sus enlaces |
| `PAYMENT_PROVIDER` | `manual` para transferencia (flujo activo). **Ojo:** el valor por defecto y el de `.env.example` es `mercadopago`, hay que cambiarlo |
| `DB_KEEPALIVE_SECONDS` | Cada cuánto la API consulta la base para mantener viva la sesión de Supabase (300; `0` lo apaga) |
| `MANUAL_PAYMENT_HOURS` | Plazo de la reserva en transferencia (24) |
| `BANK_NAME`, `BANK_ACCOUNT_TYPE`, `BANK_ACCOUNT_NUMBER`, `BANK_HOLDER`, `BANK_RUT`, `BANK_EMAIL` | Datos que ve el cliente para transferir |
| `SHIPPING_COST`, `FREE_SHIPPING_FROM` | Envío fijo y umbral de envío gratis (CLP) |
| `SELLER_NAME`, `SELLER_EMAIL`, `SELLER_PHONE` | Datos del vendedor mostrados en el sitio |
| `SMTP_*`, `MAIL_FROM` | Correo saliente (Mailhog en local) |
| `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET` | Bot de WhatsApp: verificación del webhook, envío de mensajes y validación de la firma de Meta. Las cuatro son obligatorias para activarlo |
| `WHATSAPP_STORE_NUMBER`, `WHATSAPP_NOTIFY_TEMPLATE` | Número de la tienda que recibe los avisos (con código de país, sin `+`) y, opcional, plantilla aprobada para avisar fuera de la ventana de 24 h |
| `SUPABASE_STORAGE_BUCKET` | Bucket público de portadas (`product-covers`) |
| `ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS` | Vida de los tokens (30 min / 7 días) |

> `.env` contiene secretos y no se versiona. Si una clave se filtra, rótala.

---

## 5. Seguridad en una mirada

- Contraseñas con hash; JWT de acceso (30 min) y de refresco (7 días).
- Límites de tasa por IP: registro 5/min, login 10/min, publicar 10/min, comentar 20/min.
- Cabeceras `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`.
- Row Level Security activada en las 15 tablas de Supabase; la API entra con credenciales de
  servidor y la Data API no expone ninguna tabla.
- Los webhooks de pago son idempotentes (se registra el evento antes de procesarlo).
- El webhook de WhatsApp valida la firma `X-Hub-Signature-256` (HMAC SHA-256 con `WHATSAPP_APP_SECRET`)
  y **falla cerrado**: sin secreto configurado rechaza todo con `403`. Los mensajes repetidos se ignoran.
- El bot no entrega datos bancarios (`pago` solo explica el flujo) y `pedido` solo responde si el
  teléfono coincide con el de despacho, con la misma respuesta si el pedido no existe.
- CORS con lista exacta de orígenes (sin comodines).

---

## 6. Endpoints de la API

Todos cuelgan de `/api`. La referencia con campos y ejemplos está en [`docs/API.md`](docs/API.md).
**Acceso:** *Público* no pide sesión; *Sesión* pide iniciar sesión; *Admin* y *Moderación* piden además ese rol.

<details>
<summary>Ver los 62 endpoints</summary>

#### Administración

| Método | Ruta | Acceso |
|---|---|---|
| GET | `/api/admin/dashboard` | Admin |
| GET | `/api/admin/integrations` | Admin |
| DELETE | `/api/admin/integrations/{platform}` | Admin |
| PUT | `/api/admin/integrations/{platform}` | Admin |
| GET | `/api/admin/inventory` | Admin |
| GET | `/api/admin/inventory/low-stock` | Admin |
| GET | `/api/admin/inventory/movements/{product_id}` | Admin |
| PATCH | `/api/admin/inventory/{product_id}` | Admin |
| GET | `/api/admin/users` | Admin |
| PATCH | `/api/admin/users/{user_id}/role` | Admin |
| PATCH | `/api/admin/users/{user_id}/toggle-active` | Admin |

#### Autenticación

| Método | Ruta | Acceso |
|---|---|---|
| POST | `/api/auth/change-password` | Sesión |
| POST | `/api/auth/login` | Público (formulario) |
| DELETE | `/api/auth/me` | Sesión |
| GET | `/api/auth/me` | Sesión |
| PATCH | `/api/auth/me` | Sesión |
| POST | `/api/auth/refresh` | Público |
| POST | `/api/auth/register` | Público |

#### Catálogo

| Método | Ruta | Acceso |
|---|---|---|
| GET | `/api/products` | Público |
| GET | `/api/products/admin` | Admin |
| POST | `/api/products/admin` | Admin |
| POST | `/api/products/admin/categories` | Admin |
| DELETE | `/api/products/admin/categories/{category_id}` | Admin |
| PATCH | `/api/products/admin/categories/{category_id}` | Admin |
| DELETE | `/api/products/admin/{product_id}` | Admin |
| PATCH | `/api/products/admin/{product_id}` | Admin |
| POST | `/api/products/admin/{product_id}/cover` | Admin |
| GET | `/api/products/categories` | Público |
| GET | `/api/products/{sku_or_id}` | Público |

#### Configuración pública

| Método | Ruta | Acceso |
|---|---|---|
| GET | `/api/config` | Público |

#### Foro

| Método | Ruta | Acceso |
|---|---|---|
| PATCH | `/api/forum/admin/comments/{comment_id}/hide` | Moderación |
| PATCH | `/api/forum/admin/posts/{post_id}/hide` | Moderación |
| PATCH | `/api/forum/admin/posts/{post_id}/lock` | Moderación |
| PATCH | `/api/forum/admin/posts/{post_id}/pin` | Moderación |
| GET | `/api/forum/admin/reports` | Moderación |
| PATCH | `/api/forum/admin/reports/{report_id}/resolve` | Moderación |
| DELETE | `/api/forum/comments/{comment_id}` | Sesión |
| PATCH | `/api/forum/comments/{comment_id}` | Sesión |
| POST | `/api/forum/comments/{comment_id}/report` | Sesión |
| GET | `/api/forum/posts` | Público |
| POST | `/api/forum/posts` | Sesión |
| DELETE | `/api/forum/posts/{post_id}` | Sesión |
| GET | `/api/forum/posts/{post_id}` | Sesión |
| PATCH | `/api/forum/posts/{post_id}` | Sesión |
| GET | `/api/forum/posts/{post_id}/comments` | Sesión |
| POST | `/api/forum/posts/{post_id}/comments` | Sesión |
| POST | `/api/forum/posts/{post_id}/report` | Sesión |

#### Salud

| Método | Ruta | Acceso |
|---|---|---|
| GET | `/api/health` | Público |
| GET | `/api/ready` | Público |

#### Pedidos

| Método | Ruta | Acceso |
|---|---|---|
| GET | `/api/orders` | Sesión |
| GET | `/api/orders/admin/all` | Admin |
| PATCH | `/api/orders/admin/{order_id}/status` | Admin |
| POST | `/api/orders/checkout` | Sesión |
| GET | `/api/orders/{order_id}` | Sesión |
| POST | `/api/orders/{order_id}/cancel` | Sesión |

#### Pagos (pasarelas)

| Método | Ruta | Acceso |
|---|---|---|
| POST | `/api/payments/webhook/mercadopago` | Público |
| GET | `/api/payments/webhook/webpay` | Público |
| POST | `/api/payments/webhook/webpay` | Público |

#### Webhooks (bots)

| Método | Ruta | Acceso |
|---|---|---|
| GET | `/api/webhooks/instagram` | Público |
| POST | `/api/webhooks/instagram` | Público |
| GET | `/api/webhooks/whatsapp` | Público |
| POST | `/api/webhooks/whatsapp` | Público (el POST exige firma de Meta) |

Total: 62 endpoints

</details>

---

## 7. Bot de WhatsApp

Un cliente escribe al número de la tienda y el bot responde precios, stock y estado de pedidos.
No usa IA: entiende **comandos fijos** y, si no reconoce el texto, muestra el menú. Además avisa a
la tienda por WhatsApp cuando hay una posible venta.

```
 Cliente ──▶ WhatsApp ──▶ Meta ──▶ POST /api/webhooks/whatsapp (firmado)
                                      · valida la firma, descarta duplicados
                                      · guarda la conversación y los mensajes
                                      · arma la respuesta ──▶ API de Meta ──▶ Cliente
                                      · si corresponde, avisa a la tienda ──▶ WhatsApp de la tienda
```

### Comandos

| Comando | Qué responde |
|---|---|
| `catalogo` | Enlace al catálogo del sitio |
| `buscar <texto>` | Hasta 5 títulos que coinciden, con precio y stock |
| `precio <título>` | Precio y disponibilidad de un título |
| `stock <título>` | Disponibilidad y precio de un título |
| `pedido <número>` | Estado del pedido, **solo** si el teléfono que escribe coincide con el de despacho |
| `pago` | Explica cómo pagar por transferencia; no entrega datos bancarios |
| `humano` | Marca la conversación como «necesita atención» y avisa a la tienda |
| cualquier otro texto | Muestra el menú |

Ejemplo de conversación (las respuestas son las reales del bot, generadas en una base de pruebas;
no es una captura de WhatsApp):

```
Cliente > hola
Bot     > Hola, soy el asistente de AlpacachinoStore. Puedes escribirme:
          • catalogo: ver el catálogo
          • buscar <texto>: buscar un título o autor
          • precio <título>: precio de un título
          • stock <título>: disponibilidad de un título
          • pedido <número>: estado de tu pedido
          • pago: cómo pagar
          • humano: hablar con una persona
          Compra en https://alpacachino-store.vercel.app/catalogo

Cliente > precio naruto tomo 1
Bot     > Naruto — Tomo 1: $5.000. Disponible (3 unid.).

Cliente > stock naruto tomo 2
Bot     > Naruto — Tomo 2: Agotado. Precio $5.500.

Cliente > buscar black hammer
Bot     > Encontré esto:
          • Black Hammer — Tomos 1, 2: $40.000 · Disponible (1 unid.)

Cliente > pedido 1
Bot     > Pedido #1: Esperando pago. Total $8.500.

Cliente > humano
Bot     > Listo, avisé a la tienda. Te escribirá una persona pronto.
```

### Avisos a la tienda

El bot escribe al número definido en `WHATSAPP_STORE_NUMBER` en tres casos:

| Motivo | Cuándo | Ejemplo |
|---|---|---|
| **Posible venta** | El cliente pregunta `precio` o `stock` de un título **con stock** | `Posible venta: +56912345678 preguntó por Naruto — Tomo 1 ($5.000, 3 en stock)` |
| **Pedido nuevo** | Se crea un pedido en la tienda (en segundo plano; un fallo no afecta el checkout) | `Pedido nuevo #4: $8.500 (1 unid.) · Tel. +56911111111` |
| **Pide atención** | El cliente escribe `humano` | `Atención: +56912345678 pide hablar con una persona. Último mensaje: humano` |

Para no llenar el teléfono, la posible venta se avisa **una vez por cliente y título cada 6 horas**,
y solo si el título tiene stock.

### Cómo activarlo

1. Crear una app de WhatsApp Business en Meta y obtener el token, el id del número y la clave secreta de la app.
2. Cargar en Render `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`,
   `WHATSAPP_APP_SECRET` y `WHATSAPP_STORE_NUMBER`. No están en `render.yaml` a propósito, para no
   bloquear los despliegues ni versionar secretos.
3. En Meta, configurar el webhook con la URL `https://alpacachino-api.onrender.com/api/webhooks/whatsapp`
   y el mismo token de verificación, y suscribirlo al campo `messages`.
4. Opcional: aprobar una plantilla y poner su nombre en `WHATSAPP_NOTIFY_TEMPLATE`.

### Estado y límites

- **El código está desplegado pero inactivo** hasta cargar las variables: sin ellas el webhook
  responde `403` a todo y el checkout no avisa. **No se ha probado contra Meta real**; está cubierto
  con 42 pruebas automáticas con payloads simulados (firma válida e inválida, duplicados, cada comando
  y los avisos).
- Meta solo permite texto libre dentro de las 24 h posteriores al último mensaje del destinatario.
  Fuera de esa ventana el aviso a la tienda necesita una plantilla aprobada; sin ella no se entrega, no
  rompe nada y queda en el log del servicio.
- Si el aviso no llega, solo `humano` deja marcada la conversación en la base como «necesita atención».
- Como la API gratuita se duerme, un cliente que escribe con el servidor dormido espera cerca de un minuto.
- Instagram solo tiene la verificación del webhook; no responde mensajes.

---

## 8. Dónde seguir

Ya están hechas las pestañas del panel admin para productos, categorías y moderación, la subida
de portadas a Supabase Storage, el orden por columna del inventario, el despliegue en Vercel y
Render y el bot de WhatsApp (código y pruebas).

Pendiente:

- Recuperación de contraseña (requiere un endpoint nuevo y un proveedor de correo SMTP).
- Activar el bot con una cuenta real de Meta y probarlo de punta a punta.
- Subir las portadas de los productos (hoy se ve el marcador de la alpaca).
- Worker y beat en producción (hoy las reservas vencidas no se liberan solas) y un dominio propio.
- Que el login acepte también el nombre de usuario (hoy solo el correo).
