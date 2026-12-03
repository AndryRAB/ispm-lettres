// Éditeur de gabarits JSON : vérification et aperçu en direct, ajouts guidés, IA.
(function () {
  "use strict";

  const zone = document.getElementById("json");
  const diag = document.getElementById("diagnostic");
  const iframe = document.getElementById("apercu");
  const idOrigine = window.ID_ORIGINE || "";
  let modifie = false;

  // ---- import depuis la page Modèles
  if (new URLSearchParams(location.search).get("import")) {
    const t = sessionStorage.getItem("gabarit-import");
    if (t) { zone.value = t; sessionStorage.removeItem("gabarit-import"); modifie = true; }
  }

  function echapper(s) {
    return s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  function afficher(d) {
    let html = "";
    if (d.erreurs && d.erreurs.length) {
      html += `<div class="diag-erreurs"><b>${d.erreurs.length} erreur(s) à corriger</b><ul>` +
        d.erreurs.map((e) => `<li>${echapper(e)}</li>`).join("") + "</ul></div>";
    } else {
      html += `<div class="diag-ok">✓ Gabarit valide — l'aperçu utilise les valeurs de « exemple ».</div>`;
    }
    if (d.avertissements && d.avertissements.length) {
      html += `<div class="diag-avert"><ul>` +
        d.avertissements.map((e) => `<li>${echapper(e)}</li>`).join("") + "</ul></div>";
    }
    diag.innerHTML = html;
  }

  // ---- vérification + aperçu
  let minuteur = null, n = 0;
  async function verifier() {
    const k = ++n;
    try {
      const r = await fetch("/api/gabarit/verifier", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ texte: zone.value, id_origine: idOrigine }),
      });
      if (r.status === 401) { location.href = "/connexion"; return; }
      const d = await r.json();
      if (k !== n) return;
      afficher(d);
      if (d.apercu) iframe.srcdoc = d.apercu;
      zone.classList.toggle("invalide", !d.ok);
    } catch (e) { /* hors ligne */ }
  }
  function planifier() { clearTimeout(minuteur); minuteur = setTimeout(verifier, 500); }
  zone.addEventListener("input", () => { modifie = true; planifier(); });
  verifier();

  // ---- tabulation = 2 espaces
  zone.addEventListener("keydown", (e) => {
    if (e.key !== "Tab") return;
    e.preventDefault();
    const { selectionStart: a, selectionEnd: b } = zone;
    zone.setRangeText("  ", a, b, "end");
    planifier();
  });

  // ---- ajouts guidés (sur le JSON décodé, puis remis en forme)
  function lire() {
    try { return JSON.parse(zone.value); }
    catch (e) { alert("Le JSON contient une erreur : corrigez-la avant d'utiliser ce bouton."); return null; }
  }
  function ecrire(g) {
    zone.value = JSON.stringify(g, null, 2) + "\n";
    modifie = true;
    verifier();
  }
  function nomLibre(g, base) {
    const pris = new Set((g.champs || []).map((c) => c.nom));
    let i = 1;
    while (pris.has(`${base}${i}`)) i++;
    return `${base}${i}`;
  }
  const AJOUTS = {
    champ: (g) => { const nom = nomLibre(g, "champ"); (g.champs ||= []).push({ nom, label: "Nouveau champ", type: "texte", largeur: "demi" }); return nom; },
    champ_date: (g) => { const nom = nomLibre(g, "date"); (g.champs ||= []).push({ nom, label: "Date", type: "date", largeur: "tiers" }); return nom; },
    champ_choix: (g) => { const nom = nomLibre(g, "choix"); (g.champs ||= []).push({ nom, label: "Choix", type: "choix", options: ["Option 1", "Option 2"], largeur: "tiers" }); return nom; },
    paragraphe: (g) => { (g.corps ||= []).push("Nouveau paragraphe. Insérez des valeurs avec {{ nom_du_champ }}."); },
    si: (g) => {
      const c = (g.champs || []).find((x) => x.type === "texte_long") || (g.champs || [])[0];
      (g.corps ||= []).push({ si: c ? c.nom : "nom_du_champ", alors: "Paragraphe imprimé seulement si le champ est rempli." });
    },
    liste: (g) => {
      const nom = nomLibre(g, "liste");
      (g.champs ||= []).push({ nom, label: "Éléments de la liste", type: "texte_long", aide: "Un élément par ligne." });
      (g.corps ||= []).push({ liste: nom });
    },
  };
  document.querySelectorAll("[data-ajout]").forEach((b) => b.addEventListener("click", () => {
    const g = lire();
    if (!g) return;
    if (!Array.isArray(g.corps) && typeof g.corps === "string") g.corps = [g.corps];
    AJOUTS[b.dataset.ajout](g);
    ecrire(g);
  }));
  document.getElementById("formater").addEventListener("click", () => { const g = lire(); if (g) ecrire(g); });

  // ---- enregistrement
  document.getElementById("enregistrer").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const r = await fetch("/api/gabarit/enregistrer", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ texte: zone.value, id_origine: idOrigine }),
      });
      const d = await r.json();
      if (!d.ok) { afficher({ erreurs: d.erreurs, avertissements: [] }); diag.scrollIntoView({ behavior: "smooth" }); return; }
      modifie = false;
      location.href = "/modeles?ok=enregistre";
    } finally { btn.disabled = false; }
  });

  // ---- téléchargement du JSON
  document.getElementById("telecharger").addEventListener("click", () => {
    let id = "gabarit";
    try { id = JSON.parse(zone.value).id || id; } catch (e) { /* garde le nom générique */ }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([zone.value], { type: "application/json" }));
    a.download = `${id}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  });

  // ---- génération par l'IA à partir d'une lettre exemple
  const btnIA = document.getElementById("ia-generer");
  if (btnIA) btnIA.addEventListener("click", async () => {
    const etat = document.getElementById("ia-etat");
    if (modifie && !confirm("Remplacer le gabarit en cours par celui de l'IA ?")) return;
    btnIA.disabled = true;
    etat.textContent = "Analyse de la lettre et construction du gabarit… (jusqu'à une minute)";
    try {
      const r = await fetch("/api/gabarit/ia", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lettre: document.getElementById("ia-lettre").value,
          consigne: document.getElementById("ia-consigne").value,
        }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.erreur || "Erreur inconnue");
      zone.value = d.texte;
      modifie = true;
      etat.textContent = "Gabarit proposé : vérifiez les champs et l'aperçu, puis enregistrez.";
      document.getElementById("bloc-ia").open = false;
      verifier();
    } catch (e) {
      etat.textContent = e.message;
    } finally {
      btnIA.disabled = false;
    }
  });

  window.addEventListener("beforeunload", (e) => { if (modifie) { e.preventDefault(); e.returnValue = ""; } });
})();
