"use strict";

// ── Config ─────────────────────────────────────────────────────────────────────
const DOC_BASE_URL = "https://www.interior.gob.cl/transparenciaactiva";

// ── State ──────────────────────────────────────────────────────────────────────
let currentPage = 1;
let currentTotal = 0;
const PAGE_SIZE = 50;

// ── Utilities ──────────────────────────────────────────────────────────────────

function debounce(fn, delay) {
  let timer;
  return function () {
    clearTimeout(timer);
    timer = setTimeout(() => fn.apply(this, arguments), delay);
  };
}

/** Escape HTML special characters to prevent XSS. */
function escapeHtml(str) {
  return (str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// ── Data loading ───────────────────────────────────────────────────────────────

async function loadData() {
  const statusEl = document.getElementById("status");
  statusEl.textContent = "Cargando…";
  try {
    const [secciones, anios] = await Promise.all([
      fetch("/api/secciones").then((r) => r.json()),
      fetch("/api/anios").then((r) => r.json()),
    ]);

    const secSelect = document.getElementById("filter-seccion");
    secciones.forEach((s) => {
      const opt = document.createElement("option");
      opt.value = s;
      opt.textContent = s;
      secSelect.appendChild(opt);
    });

    const anioSelect = document.getElementById("filter-anio");
    anios.forEach((y) => {
      const opt = document.createElement("option");
      opt.value = y;
      opt.textContent = y;
      anioSelect.appendChild(opt);
    });
  } catch (err) {
    console.error("loadData error:", err);
  }
  await applyFilters(1);
}

// ── Filtering ──────────────────────────────────────────────────────────────────

async function applyFilters(page = 1) {
  const statusEl = document.getElementById("status");
  currentPage = page;

  const params = new URLSearchParams();
  const nombre = document.getElementById("filter-nombre").value.trim();
  const numero = document.getElementById("filter-numero").value.trim();
  const anio = document.getElementById("filter-anio").value;
  const descripcion = document
    .getElementById("filter-descripcion")
    .value.trim();
  const seccion = document.getElementById("filter-seccion").value;

  if (nombre) params.set("nombre", nombre);
  if (numero) params.set("numero", numero);
  if (anio) params.set("anio", anio);
  if (descripcion) params.set("descripcion", descripcion);
  if (seccion) params.set("seccion", seccion);
  params.set("page", page);
  params.set("page_size", PAGE_SIZE);

  statusEl.textContent = "Buscando…";
  statusEl.classList.remove("status--error");

  try {
    const resp = await fetch(`/api/resoluciones?${params}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const result = await resp.json();
    currentTotal = result.total;
    renderTable(result.data);
    renderPagination(result.total, result.page, result.page_size);
    statusEl.textContent = `${result.total.toLocaleString("es-CL")} registros`;
  } catch (err) {
    statusEl.textContent = "Error al conectar con el servidor.";
    statusEl.classList.add("status--error");
    console.error("applyFilters error:", err);
  }
}

// ── Rendering ──────────────────────────────────────────────────────────────────

function renderTable(records) {
  const tbody = document.getElementById("results-body");

  if (!records || records.length === 0) {
    tbody.innerHTML =
      '<tr><td colspan="9" class="no-results">No se encontraron registros</td></tr>';
    document.getElementById("count-label").textContent = "0 resultados";
    return;
  }

  const start = (currentPage - 1) * PAGE_SIZE + 1;
  const end = start + records.length - 1;
  document.getElementById("count-label").textContent =
    `Mostrando ${start}–${end} de ${currentTotal.toLocaleString("es-CL")} registros`;

  const rows = records.map((r) => {
    let resolvedUrl = null;
    if (r.enlace) {
      const path = r.enlace.replace(/^\.\.\//, "");
      resolvedUrl = `${DOC_BASE_URL}/${path}`;
    }
    const enlaceHtml = resolvedUrl
      ? `<a href="${escapeHtml(resolvedUrl)}" target="_blank" rel="noopener noreferrer">Ver</a>`
      : "—";

    return `<tr>
      <td data-label="Año">${escapeHtml(String(r.anio))}</td>
      <td data-label="N°">${escapeHtml(r.numero)}</td>
      <td data-label="Nombre / Título">${escapeHtml(r.nombre_titulo)}</td>
      <td data-label="Fecha">${escapeHtml(r.fecha)}</td>
      <td data-label="Fecha Public.">${escapeHtml(r.fecha_publicacion)}</td>
      <td data-label="Descripción">${escapeHtml(r.descripcion)}</td>
      <td data-label="Sección">${escapeHtml(r.seccion)}</td>
      <td data-label="Página">${escapeHtml(String(r.pagina ?? ""))}</td>
      <td data-label="Enlace">${enlaceHtml}</td>
    </tr>`;
  });

  tbody.innerHTML = rows.join("");
}

function renderPagination(total, page, pageSize) {
  const totalPages = Math.ceil(total / pageSize);
  document.getElementById("btn-prev").disabled = page <= 1;
  document.getElementById("btn-next").disabled = page >= totalPages;
  document.getElementById("page-label").textContent =
    totalPages > 0 ? `Página ${page} de ${totalPages}` : "";
  const jumpInput = document.getElementById("page-jump-input");
  jumpInput.max = totalPages;
  jumpInput.value = page;
  document.getElementById("btn-jump").disabled = totalPages <= 1;
}

// ── Event wiring ───────────────────────────────────────────────────────────────

const debouncedFilter = debounce(() => applyFilters(1), 400);

document
  .getElementById("filter-nombre")
  .addEventListener("input", debouncedFilter);
document
  .getElementById("filter-numero")
  .addEventListener("input", debouncedFilter);
document
  .getElementById("filter-anio")
  .addEventListener("change", () => applyFilters(1));
document
  .getElementById("filter-descripcion")
  .addEventListener("input", debouncedFilter);
document
  .getElementById("filter-seccion")
  .addEventListener("change", () => applyFilters(1));

document.getElementById("btn-prev").addEventListener("click", () => {
  if (currentPage > 1) {
    applyFilters(currentPage - 1);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
});

document.getElementById("btn-next").addEventListener("click", () => {
  applyFilters(currentPage + 1);
  window.scrollTo({ top: 0, behavior: "smooth" });
});

function jumpToPage() {
  const input = document.getElementById("page-jump-input");
  const target = parseInt(input.value, 10);
  if (!target || target < 1) return;
  const totalPages = Math.ceil(currentTotal / PAGE_SIZE);
  const page = Math.min(target, totalPages);
  if (page !== currentPage) {
    applyFilters(page);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
}

document.getElementById("btn-jump").addEventListener("click", jumpToPage);
document.getElementById("page-jump-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") jumpToPage();
});

document.getElementById("btn-clear").addEventListener("click", () => {
  document.getElementById("filter-nombre").value = "";
  document.getElementById("filter-numero").value = "";
  document.getElementById("filter-anio").value = "";
  document.getElementById("filter-descripcion").value = "";
  document.getElementById("filter-seccion").value = "";
  applyFilters(1);
});

// ── Init ───────────────────────────────────────────────────────────────────────
loadData();
