#!/usr/bin/env python3
"""
Flask server for Buscador de Resoluciones.

Serves static web files and provides /api/* endpoints backed by SQLite.

Usage:
    python web/server.py            # default port 3080
    python web/server.py --port 3080
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent.parent
DB_FILE = ROOT / "data" / "resoluciones.db"
WEB_DIR = Path(__file__).resolve().parent

app = Flask(__name__)


# ── DB helpers ─────────────────────────────────────────────────────────────────

def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def fts5_phrase(term: str) -> str:
    """Wrap term as an FTS5 phrase query, escaping internal double quotes."""
    return '"' + term.replace('"', '""') + '"'


def db_exists() -> bool:
    return DB_FILE.exists()


# ── API routes ─────────────────────────────────────────────────────────────────

@app.route("/api/secciones")
def api_secciones():
    if not db_exists():
        return jsonify([])
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT seccion FROM resoluciones ORDER BY seccion"
    ).fetchall()
    conn.close()
    return jsonify([r["seccion"] for r in rows])


@app.route("/api/anios")
def api_anios():
    if not db_exists():
        return jsonify([])
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT anio FROM resoluciones ORDER BY anio"
    ).fetchall()
    conn.close()
    return jsonify([r["anio"] for r in rows])


@app.route("/api/resoluciones")
def api_resoluciones():
    if not db_exists():
        return jsonify({"total": 0, "page": 1, "page_size": 50, "data": []})

    nombre = request.args.get("nombre", "").strip()
    numero = request.args.get("numero", "").strip()
    anio = request.args.get("anio", "").strip()
    descripcion = request.args.get("descripcion", "").strip()
    seccion = request.args.get("seccion", "").strip()

    try:
        page = max(1, int(request.args.get("page", 1)))
        page_size = min(200, max(1, int(request.args.get("page_size", 50))))
    except ValueError:
        page, page_size = 1, 50

    where_clauses: list[str] = []
    params: list = []

    if nombre or descripcion:
        fts_parts = []
        if nombre:
            fts_parts.append(f"nombre_titulo: {fts5_phrase(nombre)}")
        if descripcion:
            fts_parts.append(f"descripcion: {fts5_phrase(descripcion)}")
        fts_query = " AND ".join(fts_parts)
        where_clauses.append(
            "r.id IN (SELECT rowid FROM resoluciones_fts WHERE resoluciones_fts MATCH ?)"
        )
        params.append(fts_query)

    if numero:
        where_clauses.append("r.numero = ?")
        params.append(numero)

    if anio:
        try:
            where_clauses.append("r.anio = ?")
            params.append(int(anio))
        except ValueError:
            pass

    if seccion:
        where_clauses.append("r.seccion = ?")
        params.append(seccion)

    where_sql = ("WHERE " + " AND ".join(where_clauses)
                 ) if where_clauses else ""
    offset = (page - 1) * page_size

    conn = get_db()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) FROM resoluciones r {where_sql}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"""SELECT r.* FROM resoluciones r {where_sql}
                ORDER BY r.anio DESC, CAST(r.numero AS INTEGER)
                LIMIT ? OFFSET ?""",
            params + [page_size, offset],
        ).fetchall()
    finally:
        conn.close()

    return jsonify({
        "total": total,
        "page": page,
        "page_size": page_size,
        "data": [dict(r) for r in rows],
    })


# ── Static files ───────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory(WEB_DIR, "index.html")


@app.route("/<path:path>")
def static_files(path: str):
    if path.startswith("api/"):
        abort(404)
    return send_from_directory(WEB_DIR, path)


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=3080)
    args = parser.parse_args()
    print(f"Starting server → http://localhost:{args.port}/")
    app.run(host="0.0.0.0", port=args.port, debug=False)
