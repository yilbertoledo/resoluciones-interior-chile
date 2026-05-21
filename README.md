# Buscador de Resoluciones — Transparencia Activa

Herramienta local para buscar y filtrar resoluciones de todas las secciones de **Actos y Resoluciones con efectos sobre terceros** del Ministerio del Interior de Chile, sobre los datos publicados en [interior.gob.cl](https://www.interior.gob.cl/transparenciaactiva).

![Screenshot de la aplicación](screenshot.png)

## Estructura del proyecto

```
resolucion/
├── scraper/
│   └── scraper.py          # Script de scraping (Python + SQLite)
├── web/
│   ├── server.py           # Servidor Flask con API REST
│   ├── index.html          # Interfaz de búsqueda
│   ├── app.js              # Lógica de filtrado y paginación (API-based)
│   └── style.css           # Estilos
├── data/
│   └── resoluciones.db     # Base de datos SQLite (creada por el scraper)
├── requirements.txt        # Dependencias
└── README.md
```

---

## 1. Instalar dependencias

```bash
pip install -r requirements.txt
```

---

## 2. Ejecutar el scraper

**Modo test** (2 páginas por sección/año — para validar que funciona):

```bash
python scraper/scraper.py --test
```

**Modo completo** (todas las secciones y años configurados):

```bash
python scraper/scraper.py
```

**Forzar re-scraping** (ignorar runs previos completados):

```bash
python scraper/scraper.py --force
```

Si el scraper se interrumpe, basta con volver a ejecutar el mismo comando: retomará automáticamente desde la última página completada gracias a los checkpoints guardados en `data/.progress_{seccion}_{año}.json`.

---

## 3. Iniciar el servidor web

```bash
python web/server.py
```

Luego abrir en el navegador: **http://localhost:3080/**

Puerto personalizado:

```bash
python web/server.py --port 3080
```

---

## Secciones disponibles (13)

| Sección                                          | Slug                                             |
| ------------------------------------------------ | ------------------------------------------------ |
| Instrucciones, dictámenes, circulares            | `instrucciones-dictamenes-circulares`            |
| Reconocimiento de derechos                       | `reconocimiento-de-derechos`                     |
| Concesiones, autorizaciones, otros permisos      | `concesiones-autorizaciones-otros-permisos`      |
| Actos expropiatorios                             | `actos-expropiatorios`                           |
| Llamados a concurso de personal                  | `llamados-a-concurso-de-personal`                |
| Llamados a concurso y convocatorias              | `llamados-a-concurso-y-convocatorias`            |
| Convocatorias participación ciudadana            | `convocatorias-participacion-ciudadana`          |
| Convenios                                        | `convenios`                                      |
| Sanciones                                        | `sanciones`                                      |
| Nombramientos y Renuncias autoridades            | `nombramientos-y-renuncias-autoridades`          |
| Transferencias de fondos                         | `transferencias-de-fondos`                       |
| Reconocimiento de derechos (Extranjería)         | `reconocimiento-de-derechos-extranjeria`         |
| Reconocimiento de derechos (Pensiones de gracia) | `reconocimiento-de-derechos-pensiones-de-gracia` |

Los años configurados por defecto son **2019–2023** (editar `YEARS` en `scraper/scraper.py` para cambiarlos).

---

## API

El servidor expone tres endpoints:

| Método | Ruta                | Descripción                           |
| ------ | ------------------- | ------------------------------------- |
| GET    | `/api/resoluciones` | Búsqueda paginada                     |
| GET    | `/api/secciones`    | Lista de secciones presentes en la BD |
| GET    | `/api/anios`        | Lista de años presentes en la BD      |

### Parámetros de `/api/resoluciones`

| Parámetro     | Tipo    | Descripción                                      |
| ------------- | ------- | ------------------------------------------------ |
| `nombre`      | string  | Búsqueda de texto en `nombre_titulo` (FTS5)      |
| `descripcion` | string  | Búsqueda de texto en `descripcion` (FTS5)        |
| `numero`      | string  | Coincidencia exacta con el número de resolución  |
| `anio`        | integer | Coincidencia exacta con el año                   |
| `seccion`     | string  | Coincidencia exacta con el slug de sección       |
| `page`        | integer | Página (por defecto: 1)                          |
| `page_size`   | integer | Registros por página (por defecto: 50, máx: 200) |

Respuesta: `{ "total": N, "page": 1, "page_size": 50, "data": [...] }`

---

## Modelo de datos

La base de datos SQLite (`data/resoluciones.db`) tiene tres tablas:

```
resoluciones          ← datos scrapeados
resoluciones_fts      ← índice de texto completo (FTS5, gestionado por SQLite)
scrape_log            ← historial de ejecuciones del scraper
```

### `resoluciones`

| Campo                        | Tipo    | Notas                                                             |
| ---------------------------- | ------- | ----------------------------------------------------------------- |
| `id`                         | INTEGER | Clave primaria autoincremental                                    |
| `seccion`                    | TEXT    | Slug de la sección (ej. `reconocimiento-de-derechos-extranjeria`) |
| `denominacion`               | TEXT    |                                                                   |
| `tipo_norma`                 | TEXT    | Ej. `RESOLUCION EXENTA`                                           |
| `numero`                     | TEXT    | Número de la resolución                                           |
| `nombre_titulo`              | TEXT    | Nombre del acto — indexado con FTS5                               |
| `fecha`                      | TEXT    |                                                                   |
| `fecha_publicacion`          | TEXT    |                                                                   |
| `medio_publicacion`          | TEXT    | Ej. `Presencial, Personal`                                        |
| `efectos_generales`          | TEXT    |                                                                   |
| `fecha_ultima_actualizacion` | TEXT    |                                                                   |
| `descripcion`                | TEXT    | Descripción del acto — indexada con FTS5                          |
| `enlace`                     | TEXT    | URL relativa al PDF; `NULL` si no está disponible digitalmente    |
| `anio`                       | INTEGER | Año de la página scrapeada                                        |
| `pagina`                     | INTEGER | Número de página de origen                                        |

**Restricción de unicidad:** `(seccion, tipo_norma, numero, anio, fecha, descripcion)` — los re-runs con `INSERT OR IGNORE` no crean duplicados.

**Índices:** `seccion`, `anio`, `numero`.

### `resoluciones_fts`

Tabla virtual FTS5 que permite búsquedas de texto completo (`MATCH`) sobre `nombre_titulo` y `descripcion`. No almacena datos propios (`content=resoluciones`); lee directamente de `resoluciones` y se mantiene sincronizada mediante tres triggers (`res_ai`, `res_au`, `res_ad`).

SQLite crea automáticamente cuatro tablas de soporte internas (`_data`, `_idx`, `_docsize`, `_config`) que no deben modificarse directamente.

### `scrape_log`

Un registro por cada par `(seccion, anio)` por ejecución del scraper.

| Campo             | Tipo    | Notas                                                      |
| ----------------- | ------- | ---------------------------------------------------------- |
| `id`              | INTEGER | Clave primaria autoincremental                             |
| `run_id`          | TEXT    | UUID compartido por todas las filas de una misma ejecución |
| `mode`            | TEXT    | `test` o `full`                                            |
| `started_at`      | TEXT    | ISO-8601 UTC                                               |
| `finished_at`     | TEXT    | ISO-8601 UTC; `NULL` hasta completar                       |
| `anio`            | INTEGER |                                                            |
| `seccion`         | TEXT    | Slug de la sección                                         |
| `pages_scraped`   | INTEGER | Páginas procesadas                                         |
| `records_scraped` | INTEGER | Registros nuevos insertados en ese run                     |
| `status`          | TEXT    | `ok` / `skipped` / `already_done` / `error`                |
| `description`     | TEXT    | Mensaje legible (ej. `"No data for this year"`)            |

El campo `status` controla el comportamiento del scraper en runs sucesivos: si existe una fila con `status='ok'` para `(seccion, anio, mode)`, ese par se omite automáticamente. Usar `--force` para ignorarlo.

---

## Esquema de cada registro (SQLite)

| Campo                        | Tipo    | Notas                                        |
| ---------------------------- | ------- | -------------------------------------------- |
| `id`                         | INTEGER | Clave primaria                               |
| `seccion`                    | TEXT    | Slug de la sección                           |
| `denominacion`               | TEXT    |                                              |
| `tipo_norma`                 | TEXT    |                                              |
| `numero`                     | TEXT    |                                              |
| `nombre_titulo`              | TEXT    | Indexado con FTS5                            |
| `fecha`                      | TEXT    |                                              |
| `fecha_publicacion`          | TEXT    |                                              |
| `medio_publicacion`          | TEXT    |                                              |
| `efectos_generales`          | TEXT    |                                              |
| `fecha_ultima_actualizacion` | TEXT    |                                              |
| `descripcion`                | TEXT    | Indexado con FTS5                            |
| `enlace`                     | TEXT    | URL relativa al PDF; `null` si no disponible |
| `anio`                       | INTEGER |                                              |
| `pagina`                     | INTEGER | Número de página de origen                   |

Restricción de unicidad: `(seccion, tipo_norma, numero, anio, fecha, descripcion)` — los re-runs no crean duplicados.
