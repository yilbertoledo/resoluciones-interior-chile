#!/usr/bin/env python3
"""
Scraper for interior.gob.cl — Actos y Resoluciones con efectos sobre terceros.

Extracts records for all sections and years, saving to data/resoluciones.db
(SQLite) with checkpoint/resume support and incremental runs.

Usage:
    python scraper.py           # Full scrape of configured sections/years
    python scraper.py --test    # First 2 pages per section/year (validation)
    python scraper.py --force   # Re-scrape even if previously completed
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

# ── Configuration ──────────────────────────────────────────────────────────────

# YEARS = [2019, 2020, 2021, 2022, 2023]
YEARS = [2016, 2017, 2018]

SECTIONS: dict[str, str] = {
    "instrucciones-dictamenes-circulares":            "Instrucciones, dict\u00e1menes, circulares",
    "reconocimiento-de-derechos":                     "Reconocimiento de derechos",
    "concesiones-autorizaciones-otros-permisos":      "Concesiones, autorizaciones, otros permisos",
    "actos-expropiatorios":                           "Actos expropiatorios",
    "llamados-a-concurso-de-personal":                "Llamados a concurso de personal",
    "llamados-a-concurso-y-convocatorias":            "Llamados a concurso y convocatorias",
    "convocatorias-participacion-ciudadana":           "Convocatorias participaci\u00f3n ciudadana",
    "convenios":                                      "Convenios",
    "sanciones":                                      "Sanciones",
    "nombramientos-renuncias-autoridades":            "Nombramientos y Renuncias autoridades",
    "transferencias-fondos":                          "Transferencias de fondos",
    "reconocimiento-de-derechos-extranjeria":         "Reconocimiento de derechos (Extranjer\u00eda)",
    "reconocimiento-de-derechos-pensiones-de-gracia": "Reconocimiento de derechos (Pensiones de gracia)",
}

BASE_URL = "https://www.interior.gob.cl/transparenciaactiva/sag"
NO_DATA_MARKER = "no ha realizado"

SLEEP_SECONDS = 0.5
MAX_RETRIES = 3
RETRY_DELAY = 5
TEST_PAGES = 2       # pages per section/year in --test mode

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_FILE = DATA_DIR / "resoluciones.db"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-CL,es;q=0.9",
}

# ── Database ───────────────────────────────────────────────────────────────────


def open_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS resoluciones (
            id                         INTEGER PRIMARY KEY AUTOINCREMENT,
            seccion                    TEXT    NOT NULL,
            denominacion               TEXT,
            tipo_norma                 TEXT,
            numero                     TEXT,
            nombre_titulo              TEXT,
            fecha                      TEXT,
            fecha_publicacion          TEXT,
            medio_publicacion          TEXT,
            efectos_generales          TEXT,
            fecha_ultima_actualizacion TEXT,
            descripcion                TEXT,
            enlace                     TEXT,
            anio                       INTEGER,
            pagina                     INTEGER,
            UNIQUE(seccion, tipo_norma, numero, anio, fecha, descripcion)
        );

        CREATE INDEX IF NOT EXISTS idx_res_seccion ON resoluciones(seccion);
        CREATE INDEX IF NOT EXISTS idx_res_anio    ON resoluciones(anio);
        CREATE INDEX IF NOT EXISTS idx_res_numero  ON resoluciones(numero);

        CREATE VIRTUAL TABLE IF NOT EXISTS resoluciones_fts
            USING fts5(
                nombre_titulo,
                descripcion,
                content=resoluciones,
                content_rowid=id
            );

        CREATE TRIGGER IF NOT EXISTS res_ai AFTER INSERT ON resoluciones BEGIN
            INSERT INTO resoluciones_fts(rowid, nombre_titulo, descripcion)
            VALUES (new.id, new.nombre_titulo, new.descripcion);
        END;

        CREATE TRIGGER IF NOT EXISTS res_au AFTER UPDATE ON resoluciones BEGIN
            INSERT INTO resoluciones_fts(resoluciones_fts, rowid, nombre_titulo, descripcion)
            VALUES ('delete', old.id, old.nombre_titulo, old.descripcion);
            INSERT INTO resoluciones_fts(rowid, nombre_titulo, descripcion)
            VALUES (new.id, new.nombre_titulo, new.descripcion);
        END;

        CREATE TRIGGER IF NOT EXISTS res_ad AFTER DELETE ON resoluciones BEGIN
            INSERT INTO resoluciones_fts(resoluciones_fts, rowid, nombre_titulo, descripcion)
            VALUES ('delete', old.id, old.nombre_titulo, old.descripcion);
        END;

        CREATE TABLE IF NOT EXISTS scrape_log (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id          TEXT    NOT NULL,
            mode            TEXT    NOT NULL,
            started_at      TEXT    NOT NULL,
            finished_at     TEXT,
            anio            INTEGER NOT NULL,
            seccion         TEXT    NOT NULL,
            pages_scraped   INTEGER DEFAULT 0,
            records_scraped INTEGER DEFAULT 0,
            status          TEXT,
            description     TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_log_seccion_anio
            ON scrape_log(seccion, anio, status);
    """)
    conn.commit()


def insert_records(conn: sqlite3.Connection, records: list) -> int:
    """INSERT OR IGNORE records. Returns count of newly inserted rows."""
    if not records:
        return 0
    before = conn.execute("SELECT COUNT(*) FROM resoluciones").fetchone()[0]
    conn.executemany("""
        INSERT OR IGNORE INTO resoluciones
            (seccion, denominacion, tipo_norma, numero, nombre_titulo,
             fecha, fecha_publicacion, medio_publicacion, efectos_generales,
             fecha_ultima_actualizacion, descripcion, enlace, anio, pagina)
        VALUES
            (:seccion, :denominacion, :tipo_norma, :numero, :nombre_titulo,
             :fecha, :fecha_publicacion, :medio_publicacion, :efectos_generales,
             :fecha_ultima_actualizacion, :descripcion, :enlace, :anio, :pagina)
    """, records)
    conn.commit()
    after = conn.execute("SELECT COUNT(*) FROM resoluciones").fetchone()[0]
    return after - before


# ── scrape_log helpers ─────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_already_done(conn: sqlite3.Connection, slug: str, year: int, mode: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM scrape_log WHERE seccion=? AND anio=? AND mode=? AND status='ok' LIMIT 1",
        (slug, year, mode),
    ).fetchone()
    return row is not None


def log_start(conn: sqlite3.Connection, run_id: str, mode: str, slug: str, year: int) -> int:
    cur = conn.execute(
        "INSERT INTO scrape_log(run_id, mode, started_at, anio, seccion) VALUES (?,?,?,?,?)",
        (run_id, mode, _now(), year, slug),
    )
    conn.commit()
    return cur.lastrowid


def log_finish(
    conn: sqlite3.Connection,
    log_id: int,
    pages: int,
    records: int,
    status: str,
    description: str = "",
) -> None:
    conn.execute(
        """UPDATE scrape_log
           SET finished_at=?, pages_scraped=?, records_scraped=?, status=?, description=?
           WHERE id=?""",
        (_now(), pages, records, status, description, log_id),
    )
    conn.commit()


# ── URL helpers ────────────────────────────────────────────────────────────────


def page_url(slug: str, year: int, page: int) -> str:
    stem = f"{BASE_URL}/{slug}_{year}"
    return f"{stem}.html" if page == 1 else f"{stem}_p{page}.html"


# ── HTTP ───────────────────────────────────────────────────────────────────────

def fetch(url: str) -> Optional[str]:
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            r.raise_for_status()
            r.encoding = r.apparent_encoding
            return r.text
        except requests.RequestException as exc:
            print(f"    [WARN] Attempt {attempt}/{MAX_RETRIES} failed: {exc}")
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY)
    print(f"    [ERROR] All retries exhausted for {url}")
    return None


# ── Parsing ────────────────────────────────────────────────────────────────────

def detect_total_pages(soup: BeautifulSoup, slug: str, year: int) -> int:
    """Read pagination links to find the highest page number."""
    pattern = re.compile(
        rf"{re.escape(slug)}_{year}_p(\d+)\.html",
        re.IGNORECASE,
    )
    max_page = 1
    for a in soup.find_all("a", href=True):
        m = pattern.search(a["href"])
        if m:
            max_page = max(max_page, int(m.group(1)))
    return max_page


def parse_rows(soup: BeautifulSoup, slug: str, year: int, page: int) -> list:
    """Extract all resolution records from a parsed page."""
    records = []
    table = soup.find("table")
    if not table:
        return records

    for tr in table.find_all("tr")[1:]:  # skip header row
        tds = tr.find_all("td")
        if len(tds) < 10:
            continue

        def text(idx):
            return tds[idx].get_text(separator=" ", strip=True)

        # Column 5: "dd-mm-yyyy, Presencial, Personal" — split date from medio
        col5 = text(5)
        m = re.match(r"^(\d{1,2}-\d{1,2}-\d{4})[,\s]*(.*)", col5, re.DOTALL)
        if m:
            fecha_pub = m.group(1).strip()
            medio = re.sub(r"\s+", " ", m.group(2)).strip().lstrip(",").strip()
        else:
            fecha_pub, medio = col5, ""

        # Column 9: real document URL — null if document not digitally available (marked *)
        anchor = tds[9].find("a", href=True)
        if anchor:
            href = anchor["href"].strip()
            enlace = href if href and not href.startswith("#") else None
        else:
            enlace = None

        records.append({
            "seccion":                    slug,
            "denominacion":               text(0),
            "tipo_norma":                 text(1),
            "numero":                     text(2),
            "nombre_titulo":              text(3),
            "fecha":                      text(4),
            "fecha_publicacion":          fecha_pub,
            "medio_publicacion":          medio,
            "efectos_generales":          text(6),
            "fecha_ultima_actualizacion": text(7),
            "descripcion":                text(8),
            "enlace":                     enlace,
            "anio":                       year,
            "pagina":                     page,
        })
    return records


# ── Checkpoint ─────────────────────────────────────────────────────────────────

def _progress_path(slug: str, year: int) -> Path:
    return DATA_DIR / f".progress_{slug}_{year}.json"


def load_checkpoint(slug: str, year: int):
    path = _progress_path(slug, year)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            last = data["last_page"]
            total = data["total_pages"]
            print(f"  [RESUME] Checkpoint: page {last}/{total}")
            return last, total
        except (json.JSONDecodeError, KeyError):
            pass
    return 0, 0


def save_checkpoint(slug: str, year: int, last: int, total: int) -> None:
    _progress_path(slug, year).write_text(
        json.dumps({"last_page": last, "total_pages": total},
                   ensure_ascii=False),
        encoding="utf-8",
    )


def clear_checkpoint(slug: str, year: int) -> None:
    p = _progress_path(slug, year)
    if p.exists():
        p.unlink()


# ── Scrape one section/year ────────────────────────────────────────────────────

def scrape_section_year(
    conn: sqlite3.Connection,
    run_id: str,
    mode: str,
    slug: str,
    year: int,
    max_pages: Optional[int],
    force: bool,
) -> None:
    label = f"{slug} / {year}"

    if not force and is_already_done(conn, slug, year, mode):
        log_id = log_start(conn, run_id, mode, slug, year)
        log_finish(conn, log_id, 0, 0, "already_done",
                   "Previously completed — use --force to re-scrape")
        print(f"  [SKIP] {label} — already done")
        return

    log_id = log_start(conn, run_id, mode, slug, year)
    last_done, saved_total = load_checkpoint(slug, year)

    if saved_total > 0 and last_done > 0:
        total_pages = saved_total
        print(f"  Resuming — {total_pages} pages total (from checkpoint)")
        soup1 = None
    else:
        print(f"  Fetching page 1\u2026")
        html1 = fetch(page_url(slug, year, 1))
        if html1 is None:
            log_finish(conn, log_id, 0, 0, "error", "Could not fetch page 1")
            print(f"  [ERROR] {label} — could not fetch page 1")
            return
        if NO_DATA_MARKER in html1.lower():
            log_finish(conn, log_id, 0, 0, "skipped",
                       "No data — site reports no activity for this section/year")
            print(f"  [SKIP] {label} — no data for this period")
            return
        soup1 = BeautifulSoup(html1, "lxml")
        total_pages = detect_total_pages(soup1, slug, year)
        print(f"  Detected {total_pages} pages")

    if max_pages is not None:
        total_pages = min(total_pages, max_pages)
        print(f"  [CAPPED] Running {total_pages} pages")

    pages_done = last_done
    records_inserted = 0
    start_page = last_done + 1

    if start_page == 1 and soup1 is not None:
        rows = parse_rows(soup1, slug, year, 1)
        new_count = insert_records(conn, rows)
        records_inserted += new_count
        pages_done = 1
        skipped = len(rows) - new_count
        skip_note = f"  [{skipped} duplicado(s) en origen]" if skipped else ""
        print(
            f"  Page   1/{total_pages}: {len(rows):>4} rows  (new: {new_count}){skip_note}")
        save_checkpoint(slug, year, 1, total_pages)
        start_page = 2

    for page in range(start_page, total_pages + 1):
        time.sleep(SLEEP_SECONDS)
        html = fetch(page_url(slug, year, page))
        if html is None:
            print(f"  [WARN] Skipped page {page} (all retries failed)")
            continue
        rows = parse_rows(BeautifulSoup(html, "lxml"), slug, year, page)
        new_count = insert_records(conn, rows)
        records_inserted += new_count
        pages_done += 1
        skipped = len(rows) - new_count
        skip_note = f"  [{skipped} duplicado(s) en origen]" if skipped else ""
        print(
            f"  Page {page:>3}/{total_pages}: {len(rows):>4} rows  (new: {new_count}){skip_note}")
        save_checkpoint(slug, year, page, total_pages)

    clear_checkpoint(slug, year)
    log_finish(conn, log_id, pages_done, records_inserted, "ok",
               f"Scraped {pages_done} pages, inserted {records_inserted} new records")
    print(
        f"  Done: {pages_done} pages, {records_inserted} new records inserted")


# ── Entry point ────────────────────────────────────────────────────────────────

def main() -> None:
    test_mode = "--test" in sys.argv
    force = "--force" in sys.argv
    mode = "test" if test_mode else "full"
    max_pages = TEST_PAGES if test_mode else None

    if test_mode:
        print(f"[TEST MODE] First {TEST_PAGES} pages per section/year\n")
    if force:
        print("[FORCE] Ignoring previous completion records\n")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = open_db()
    init_db(conn)

    run_id = str(uuid.uuid4())
    print(f"Run ID: {run_id}\n")

    for slug in SECTIONS:
        print(f"\n{'─' * 60}")
        print(f" {SECTIONS[slug]}")
        print(f"{'─' * 60}")
        for year in YEARS:
            print(f"\n  \u25b8 {slug} / {year}")
            scrape_section_year(conn, run_id, mode, slug,
                                year, max_pages, force)

    total = conn.execute("SELECT COUNT(*) FROM resoluciones").fetchone()[0]
    print(f"\n{'═' * 60}")
    print(f" Done — {total:,} total records in {DB_FILE}")
    print(f"{'═' * 60}")
    conn.close()


if __name__ == "__main__":
    main()
