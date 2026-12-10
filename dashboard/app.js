const COLORS = ["#176b58", "#d88943", "#477d9b", "#8870a8", "#b45e5e"];
const fmt = (value, digits = 1) => new Intl.NumberFormat("es-CL", { maximumFractionDigits: digits }).format(value);
const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);

function showError(message) {
  const status = document.querySelector("#status");
  status.classList.add("error");
  status.textContent = message;
}

function metric(label, value, unit) {
  return `<article class="metric"><span class="metric-label">${label}</span><strong class="metric-value">${value}</strong><span class="metric-unit">${unit}</span></article>`;
}

function renderSummary(data) {
  const k = data.resumen;
  document.querySelector("#summary").innerHTML = [
    metric("Usuarios del análisis", fmt(k.usuarios, 0), "personas con cobertura válida"),
    metric("Días de mediciones", fmt(k.dias, 0), "período observado"),
    metric("Ejemplos de modelamiento", fmt(k.filas_modelamiento, 0), "filas agregadas para E3"),
    metric("Filas de evaluación", fmt(k.filas_prueba, 0), "conjunto de prueba de E3")
  ].join("");
}

function renderProfiles(profiles) {
  document.querySelector("#profiles").innerHTML = profiles.map((p) => `
    <article class="profile-card">
      <h3>${p.grupo}</h3>
      <div class="profile-stat"><span>Usuarios</span><strong>${fmt(p.usuarios, 0)}</strong></div>
      <div class="profile-stat"><span>FC en reposo</span><strong>${fmt(p.fc_reposo)} bpm</strong></div>
      <div class="profile-stat"><span>Pasos al día</span><strong>${fmt(p.pasos, 0)}</strong></div>
      <div class="profile-stat"><span>Sesión al día</span><strong>${fmt(p.minutos_sesion)} min</strong></div>
      <div class="profile-stat"><span>Sodio registrado</span><strong>${fmt(p.sodio, 0)} mg</strong></div>
      <div class="profile-stat"><span>Grasa saturada</span><strong>${fmt(p.grasa_saturada)} g</strong></div>
      <div class="profile-stat"><span>Fibra</span><strong>${fmt(p.fibra)} g</strong></div>
    </article>`).join("");
}

function renderWeekly(data, selectedModel = "Todos") {
  const rows = data.semanal.filter((r) => selectedModel === "Todos" || r.modelo === selectedModel);
  const models = [...new Set(rows.map((r) => r.modelo))];
  const weeks = [...new Set(rows.map((r) => r.semana))].sort();
  const width = 900, height = 290, pad = { left: 56, right: 18, top: 20, bottom: 48 };
  const plotW = width - pad.left - pad.right, plotH = height - pad.top - pad.bottom;
  const max = Math.max(1000, ...rows.map((r) => r.pasos));
  const x = (index) => pad.left + (weeks.length < 2 ? plotW / 2 : index * plotW / (weeks.length - 1));
  const y = (value) => pad.top + plotH - (value / max) * plotH;
  let svg = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Promedio semanal de pasos por usuario y modelo de reloj">`;
  for (let i = 0; i <= 4; i++) {
    const value = max * i / 4, yy = y(value);
    svg += `<line class="grid-line" x1="${pad.left}" x2="${width - pad.right}" y1="${yy}" y2="${yy}"/><text class="axis-label" x="${pad.left - 8}" y="${yy + 4}" text-anchor="end">${fmt(value / 1000, 1)}k</text>`;
  }
  weeks.forEach((week, i) => { svg += `<text class="axis-label" x="${x(i)}" y="${height - 17}" text-anchor="middle">${week}</text>`; });
  models.forEach((model, seriesIndex) => {
    const series = weeks.map((week, i) => ({ i, point: rows.find((r) => r.semana === week && r.modelo === model) })).filter((d) => d.point);
    const color = COLORS[seriesIndex % COLORS.length];
    svg += `<polyline class="series-line" stroke="${color}" points="${series.map((d) => `${x(d.i)},${y(d.point.pasos)}`).join(" ")}"/>`;
    series.forEach((d) => {
      const countText = data.regla_privacidad.usuarios_semanales_es_cota_inferior ? `al menos ${d.point.usuarios}` : d.point.usuarios;
      svg += `<circle class="point" cx="${x(d.i)}" cy="${y(d.point.pasos)}" r="4.5" fill="${color}"><title>${model}, ${weeks[d.i]}: ${fmt(d.point.pasos, 0)} pasos; ${countText} usuarios</title></circle>`;
    });
  });
  svg += "</svg>";
  document.querySelector("#weekly-chart").innerHTML = rows.length ? svg : "<p>No hay semanas que cumplan el mínimo de publicación.</p>";
  document.querySelector("#legend").innerHTML = models.map((model, i) => `<span><i style="background:${COLORS[i % COLORS.length]}"></i>${escapeHtml(model)}</span>`).join("");
}

function renderModel(model) {
  const target = document.querySelector("#model-results");
  if (!model) {
    target.innerHTML = "<p>Las métricas agregadas de E3 aún no están disponibles.</p>";
    return;
  }
  const rows = [["Referencia: mediana", model.baseline], ["Regresión lineal", model.ols]];
  target.innerHTML = `<table><thead><tr><th>Modelo</th><th>MAE (bpm)</th><th>RMSE (bpm)</th><th>R²</th></tr></thead><tbody>${rows.map(([name, m]) => `<tr><td>${name}</td><td class="num">${fmt(m.mae_bpm, 4)}</td><td class="num">${fmt(m.rmse_bpm, 4)}</td><td class="num">${fmt(m.r2, 4)}</td></tr>`).join("")}</tbody></table><p class="chart-note">Evaluación temporal agregada: ${fmt(model.filas_test, 0)} observaciones en prueba. No se muestran observaciones individuales.</p>`;
}

async function main() {
  try {
    const response = await fetch("./data/dashboard.json", { cache: "no-store" });
    if (!response.ok) throw new Error("Todavía no existe el archivo agregado. Ejecute el generador local después del pipeline E2.");
    const data = await response.json();
    if (data.schema_version !== 1) throw new Error("El formato del archivo de datos no corresponde a esta versión del dashboard.");
    document.querySelector("#period").textContent = `Período agregado: ${data.periodo.inicio} a ${data.periodo.fin} · actualizado ${data.generado}`;
    renderSummary(data);
    renderProfiles(data.perfiles);
    renderWeekly(data);
    renderModel(data.modelo_e3);
    const select = document.querySelector("#model-filter");
    select.innerHTML = `<option>Todos</option>${[...new Set(data.semanal.map((r) => r.modelo))].map((m) => `<option>${escapeHtml(m)}</option>`).join("")}`;
    select.addEventListener("change", () => renderWeekly(data, select.value));
    document.querySelector("#status").hidden = true;
    document.querySelector("#dashboard").hidden = false;
  } catch (error) {
    showError(`${error.message} Los datos individuales y las fuentes originales no se publican en el sitio.`);
  }
}

main();
