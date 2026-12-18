// Ouvrage demo page. All text from the server is set with textContent (never innerHTML).
const $ = (s) => document.querySelector(s);
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined) e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return e;
}
async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
}
const WEIGHTS = { BLOQUANT: 25, MAJEUR: 10, MINEUR: 3, SUGGESTION: 0 };
const EV_LABEL = { verified_primary: "texte officiel lu", verified_secondary: "source secondaire", inferred: "bonne pratique / déduction",
  foreign_reference: "référence étrangère (non contraignante)", company_policy: "politique interne" };
let state = { doc: null, report: null, ignored: new Set() };

// ---------- tabs
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("hidden", p.id !== "tab-" + b.dataset.tab));
  if (b.dataset.tab === "company") loadCompany();
}));

api("/api/health").then((h) => {
  const l = h.llm || {};
  $("#status").textContent = `${h.rules} règles · LLM : ${l.provider}${l.judge_model ? " (" + l.judge_model + ")" : ""} · embeddings : ${h.embeddings}`;
}).catch(() => {});

// ---------- step 1: upload
async function analyze(fd) {
  $("#upload-msg").className = "msg"; $("#upload-msg").textContent = "Analyse en cours…";
  try {
    const s = fd ? await api("/api/documents", { method: "POST", body: fd }) : await api("/api/demo", { method: "POST" });
    state.doc = s; renderFacts(s); $("#upload-msg").textContent = "";
  } catch (e) { $("#upload-msg").className = "msg err"; $("#upload-msg").textContent = e.message; }
}
$("#upload-form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const f = $("#cdc-file").files[0]; if (!f) return;
  const fd = new FormData(); fd.append("file", f); analyze(fd);
});
$("#demo-btn").addEventListener("click", () => analyze(null));

// ---------- step 2: facts
function renderFacts(s) {
  $("#step-facts").classList.remove("hidden");
  const info = $("#doc-info"); info.replaceChildren(
    el("p", { class: "meta", text: `${s.filename} · ${s.pages} page(s) · ${s.sections.length} sections · rapprochement : ` +
      `${s.mapping_stats.alias} par titre, ${s.mapping_stats.key_terms} par mots-clés, ${s.mapping_stats.ai} par IA, ${s.mapping_stats.unmatched} non rapprochées · faits proposés par ${s.facts_proposal.method}` }),
    ...(s.warnings || []).map((w) => el("p", { class: "msg err", text: w })));
  const t = el("table", {}, el("tr", {}, el("th", { text: "p." }), el("th", { text: "Section du document" }), el("th", { text: "Section type" }), el("th", { text: "Méthode" })));
  for (const x of s.sections) t.append(el("tr", {}, el("td", { text: x.page }), el("td", { text: x.heading }), el("td", { text: x.standard_title || "—" }), el("td", { text: x.method })));
  $("#mapping").replaceChildren(t);
  const grid = $("#facts-grid"); grid.replaceChildren();
  const facts = s.facts_proposal.facts || {};
  for (const [k, spec] of Object.entries(s.facts_schema)) {
    const v = facts[k];
    let input;
    if (spec.type === "enum") {
      input = el("select", { name: k }, el("option", { value: "", text: "— inconnu —" }), ...spec.values.map((o) => el("option", { value: o, text: o, selected: v === o })));
    } else if (spec.type === "bool") {
      input = el("select", { name: k, "data-type": "bool" }, el("option", { value: "", text: "— inconnu —" }),
        el("option", { value: "true", text: "oui", selected: v === true }), el("option", { value: "false", text: "non", selected: v === false }));
    } else if (spec.type === "list" && spec.values) {
      input = el("div", { class: "checks", "data-list": k }, ...spec.values.map((o) => el("label", {}, el("input", { type: "checkbox", value: o, checked: (v || []).includes(o) }), o)));
    } else if (spec.type === "list") {
      input = el("input", { name: k, "data-type": "csv", value: (v || []).join(", "), placeholder: "séparés par des virgules" });
    } else if (spec.type === "number") {
      input = el("input", { name: k, type: "number", "data-type": "number", value: v ?? "" });
    } else input = el("input", { name: k, value: v ?? "" });
    grid.append(el("label", {}, k, input));
  }
  $("#step-report").classList.add("hidden");
}
function readFacts() {
  const f = {};
  document.querySelectorAll("#facts-grid [name]").forEach((i) => {
    const v = i.value;
    if (v === "") { f[i.name] = null; return; }
    if (i.dataset.type === "bool") f[i.name] = v === "true";
    else if (i.dataset.type === "number") f[i.name] = Number(v);
    else if (i.dataset.type === "csv") f[i.name] = v.split(",").map((x) => x.trim()).filter(Boolean);
    else f[i.name] = v;
  });
  document.querySelectorAll("#facts-grid [data-list]").forEach((d) => {
    f[d.dataset.list] = [...d.querySelectorAll("input:checked")].map((x) => x.value);
  });
  return f;
}
$("#facts-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const btn = ev.submitter; btn.disabled = true;
  $("#audit-msg").className = "msg"; $("#audit-msg").textContent = "Audit en cours (extraction, contrôles, jugement)…";
  try {
    const r = await api(`/api/documents/${state.doc.doc_id}/audit`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ facts: readFacts(), tenant: $("#tenant").value.trim() || null }) });
    state.report = r; state.ignored = new Set(); renderReport(); $("#audit-msg").textContent = "";
  } catch (e) { $("#audit-msg").className = "msg err"; $("#audit-msg").textContent = e.message; }
  btn.disabled = false;
});

// ---------- step 3: report
function computeScore() {
  const counted = state.report.findings.filter((f) => f.counts_in_score && !state.ignored.has(f.rule_id));
  const score = Math.max(0, 100 - counted.reduce((a, f) => a + WEIGHTS[f.severity], 0));
  const blocked = counted.some((f) => f.severity === "BLOQUANT");
  return { score, verdict: blocked ? "NON CONFORME" : score < 85 ? "CONFORME AVEC RÉSERVES" : "CONFORME", counted };
}
function renderSummary() {
  const { score, verdict, counted } = computeScore();
  const cls = verdict === "NON CONFORME" ? "nc" : verdict === "CONFORME" ? "c" : "r";
  const n = (s) => counted.filter((f) => f.severity === s).length;
  $("#summary").replaceChildren(el("div", { class: "score", text: score }), el("span", { class: "verdict " + cls, text: verdict }),
    el("span", { class: "meta", text: `${n("BLOQUANT")} bloquant · ${n("MAJEUR")} majeur · ${n("MINEUR")} mineur · ${n("SUGGESTION")} suggestion · ${state.report.rules_applicable} règles applicables · ${state.report.seconds}s · LLM ${state.report.llm.provider}` }));
}
function legalBlock(l) {
  const body = l.text ? el("pre", { text: l.text }) :
    el("div", {}, l.quote ? el("blockquote", { text: "« " + l.quote + " »" }) : null, el("div", { class: "meta", text: "Résumé (non officiel) : " + (l.summary || "") }));
  return el("details", {}, el("summary", { text: `${l.instrument} art. ${l.article} – ${l.title} (${l.status})` }), body);
}
function findingCard(f) {
  const lawLike = !f.never_say_law;
  const card = el("div", { class: `finding ${f.severity}` + (state.ignored.has(f.rule_id) ? " ignored" : "") });
  if (f.needs_confirmation) {
    const cb = el("input", { type: "checkbox", checked: state.ignored.has(f.rule_id) });
    cb.addEventListener("change", () => { cb.checked ? state.ignored.add(f.rule_id) : state.ignored.delete(f.rule_id); renderReport(); });
    card.append(el("label", { class: "ignore" }, cb, " présent dans le document (ignorer)"));
  }
  card.append(el("div", {}, el("span", { class: "pill sev-" + f.severity, text: f.severity }), el("span", { class: "pill ev", text: f.status_label }),
    el("span", { class: "title", text: `${f.rule_id} · ${f.title}` })));
  card.append(el("div", { class: "msgtxt", text: f.message }));
  for (const o of f.occurrences || []) {
    if (!o.quote) continue;
    card.append(el("blockquote", {}, o.quote, el("div", { class: "meta", text: [o.article ? "art. " + o.article : null, o.page ? "p. " + o.page : null, o.reason].filter(Boolean).join(" · ") })));
  }
  if (!f.occurrences?.length && f.status === "missing") card.append(el("div", { class: "meta", text: "Non trouvé dans le document. " + (f.reasons || []).join(" ") }));
  card.append(el("div", { class: "meta" }, el("span", { class: "pill " + (lawLike ? "ev-law" : "ev"), text: EV_LABEL[f.evidence] || f.evidence }),
    (lawLike ? "Base : " : "Référence (pas une obligation légale) : ") + (f.basis || "")));
  for (const l of f.legal || []) card.append(legalBlock(l));
  if (f.company_source) card.append(el("details", {}, el("summary", { text: `Source interne : ${f.company_source.title} v${f.company_source.version} (${f.company_source.status}) art. ${f.company_source.article ?? "?"}` }), el("pre", { text: f.company_source.text })));
  const fx = f.fix || {};
  if (fx.clause) card.append(el("details", {}, el("summary", { text: `Correction proposée : clause ${fx.clause.id}` + (fx.clause.legal_review ? " (à valider par un juriste)" : "") }),
    el("pre", { text: fx.clause.text }), el("div", { class: "meta", text: "Provenance : " + (fx.clause.provenance || "") })));
  else if (fx.hint) card.append(el("div", { class: "meta", text: "Correction : " + fx.hint }));
  if (fx.company_example) card.append(el("details", {}, el("summary", { text: `Votre propre clause : ${fx.company_example.title}, art. ${fx.company_example.article ?? "?"}` }), el("pre", { text: fx.company_example.text })));
  for (const r of f.reference || []) card.append(el("details", {}, el("summary", { text: `Pourquoi / comment (guide : ${r.title}, ${r.authority})` }), el("pre", { text: r.text })));
  return card;
}
function renderReport() {
  const r = state.report;
  $("#step-report").classList.remove("hidden");
  const root = $("#report");
  root.replaceChildren(el("div", { class: "summary", id: "summary" }));
  renderSummary();
  if (r.company_rule_conflicts?.length) root.append(el("div", { class: "msg err", text: "Règles internes non encodées (plus permissives que la loi) : " + r.company_rule_conflicts.map((c) => c.rule + " – " + c.issue).join(" ; ") }));
  for (const f of r.findings) root.append(findingCard(f));
  if (r.positives?.length) { root.append(el("h3", { text: "Bons points" })); for (const p of r.positives) root.append(el("div", { class: "finding positive" }, el("div", { class: "title", text: `${p.rule_id} · ${p.title}` }), el("div", { text: p.message }), ...p.occurrences.map((o) => el("blockquote", { text: o.quote || "" })))); }
  if (r.to_confirm?.length) root.append(el("h3", { text: "À confirmer (fait inconnu)" }), el("p", { class: "meta", text: r.to_confirm.map((x) => `${x.rule_id} ${x.title}`).join(" · ") }));
  if (r.to_review?.length) root.append(el("h3", { text: "À vérifier (jugement LLM requis ou indisponible)" }), el("p", { class: "meta", text: r.to_review.map((x) => `${x.rule_id} ${x.title}`).join(" · ") }));
  root.append(el("p", { class: "meta", text: r.scoring }), el("p", { class: "meta", text: r.disclaimer }));
  root.append(el("details", {}, el("summary", { text: "JSON complet" }), el("pre", { text: JSON.stringify(r, null, 2) })));
}

// ---------- company docs
async function loadCompany() {
  const t = $("#c-tenant").value.trim(); if (!t) return;
  try {
    const docs = await api(`/api/tenants/${encodeURIComponent(t)}/documents`);
    const tb = el("table", {}, el("tr", {}, ...["Titre", "Type", "Version", "Date", "Statut", "Extraits", ""].map((h) => el("th", { text: h }))));
    for (const d of docs) {
      const btn = d.status === "current" ? el("button", { class: "secondary", text: "Marquer remplacé", onclick: async () => {
        await api(`/api/tenants/${encodeURIComponent(t)}/supersede`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ doc_id: d.doc_id }) }); loadCompany(); } }) : "";
      tb.append(el("tr", {}, el("td", { text: d.title }), el("td", { text: d.doc_type }), el("td", { text: d.version }), el("td", { text: d.date }), el("td", { text: d.status }), el("td", { text: d.chunks }), el("td", {}, btn)));
    }
    $("#company-list").replaceChildren(tb);
  } catch (e) { $("#company-msg").className = "msg err"; $("#company-msg").textContent = e.message; }
}
$("#c-tenant").addEventListener("change", loadCompany);
$("#company-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const t = $("#c-tenant").value.trim();
  const fd = new FormData();
  fd.append("file", $("#c-file").files[0]); fd.append("doc_type", $("#c-type").value);
  if ($("#c-title").value) fd.append("title", $("#c-title").value);
  fd.append("version", $("#c-version").value || "1"); fd.append("status", $("#c-status").value);
  try { const r = await api(`/api/tenants/${encodeURIComponent(t)}/documents`, { method: "POST", body: fd });
    $("#company-msg").className = "msg"; $("#company-msg").textContent = `${r.title} : ${r.chunks} extraits indexés.`; loadCompany();
  } catch (e) { $("#company-msg").className = "msg err"; $("#company-msg").textContent = e.message; }
});

// ---------- ask
$("#ask-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const out = $("#ask-out"); out.replaceChildren(el("p", { class: "msg", text: "Recherche…" }));
  try {
    const r = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: $("#ask-q").value, scope: $("#ask-scope").value, tenant: $("#c-tenant").value.trim() || "demo-univ" }) });
    out.replaceChildren(r.answer ? el("div", { class: "finding" }, el("div", { text: r.answer })) : el("p", { class: "meta", text: r.note || "" }),
      el("h3", { text: "Passages" }), ...r.passages.map((p) => el("details", {}, el("summary", { text: `[${p.id}] ${p.title} – score ${p.score}` + (p.official_text === false ? " (résumé non officiel)" : "") }), el("pre", { text: p.text }))));
  } catch (e) { out.replaceChildren(el("p", { class: "msg err", text: e.message })); }
});
