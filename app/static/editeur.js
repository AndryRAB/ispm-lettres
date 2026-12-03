// Éditeur de lettres : aperçu en direct, assistant IA, brouillons.
(function () {
  "use strict";

  const iframe = document.getElementById("apercu");
  const cadre = iframe && iframe.parentElement;
  const form = document.getElementById("form-lettre");

  // ---- mise à l'échelle de la feuille A4 dans la colonne d'aperçu
  const LARGEUR_A4 = 210 * 96 / 25.4 + 40; // feuille + marges grises, en px CSS
  function ajuster() {
    if (!iframe || !cadre) return;
    const echelle = Math.min(1, cadre.clientWidth / LARGEUR_A4);
    iframe.style.width = LARGEUR_A4 + "px";
    iframe.style.transform = `scale(${echelle})`;
    let hauteur = 1200;
    try {
      const doc = iframe.contentDocument;
      if (doc && doc.body) hauteur = doc.documentElement.scrollHeight;
    } catch (e) { /* ignore */ }
    iframe.style.height = hauteur + "px";
    cadre.style.height = hauteur * echelle + "px";
  }
  window.addEventListener("resize", ajuster);
  if (iframe) iframe.addEventListener("load", ajuster);

  if (!form) return; // page de consultation : rien d'autre à faire

  // ---- aperçu en direct
  let minuteur = null, requete = 0;
  async function rafraichir() {
    const n = ++requete;
    try {
      const r = await fetch("/api/apercu", { method: "POST", body: new FormData(form) });
      if (r.status === 401) { location.href = "/connexion"; return; }
      const html = await r.text();
      if (n !== requete) return; // une requête plus récente est partie
      iframe.srcdoc = html;
    } catch (e) { /* hors ligne : on garde l'aperçu précédent */ }
  }
  function planifier() {
    clearTimeout(minuteur);
    minuteur = setTimeout(rafraichir, 450);
  }
  form.addEventListener("input", planifier);
  form.addEventListener("change", planifier);
  rafraichir();

  // ---- texte final retouché à la main
  const corpsPerso = document.getElementById("corps_personnalise");
  const btnCharger = document.getElementById("charger-corps");
  const btnVider = document.getElementById("vider-corps");
  if (btnCharger) btnCharger.addEventListener("click", async () => {
    if (corpsPerso.value.trim() && !confirm("Remplacer le texte retouché par le texte généré ?")) return;
    const fd = new FormData(form);
    fd.delete("corps_personnalise");
    const r = await fetch("/api/corps", { method: "POST", body: fd });
    const d = await r.json();
    corpsPerso.value = d.corps || "";
    corpsPerso.focus();
    planifier();
  });
  if (btnVider) btnVider.addEventListener("click", () => {
    corpsPerso.value = "";
    planifier();
  });

  // ---- assistant IA
  document.querySelectorAll(".outils-ia").forEach((bloc) => {
    const champ = bloc.dataset.champ;
    const zone = form.elements[champ];
    const consigne = bloc.querySelector(".consigne");
    const etat = bloc.querySelector(".etat");
    const annuler = bloc.querySelector(".annuler");
    let precedent = null;

    bloc.querySelectorAll("button[data-action]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const action = btn.dataset.action;
        if (action !== "rediger" && !zone.value.trim()) {
          etat.textContent = "Le champ est vide : utilisez « Rédiger ».";
          return;
        }
        const fd = new FormData(form);
        fd.set("champ", champ);
        fd.set("action", action);
        fd.set("consigne", consigne.value);
        bloc.classList.add("occupe");
        bloc.querySelectorAll("button").forEach((b) => (b.disabled = true));
        etat.textContent = "Rédaction en cours…";
        try {
          const r = await fetch("/api/ia", { method: "POST", body: fd });
          const d = await r.json();
          if (!r.ok) throw new Error(d.erreur || "Erreur inconnue");
          precedent = zone.value;
          zone.value = d.texte;
          annuler.hidden = false;
          etat.textContent = "Texte proposé par l'IA — relisez-le avant d'enregistrer.";
          planifier();
        } catch (e) {
          etat.textContent = e.message;
        } finally {
          bloc.classList.remove("occupe");
          bloc.querySelectorAll("button").forEach((b) => (b.disabled = false));
        }
      });
    });

    annuler.addEventListener("click", () => {
      if (precedent === null) return;
      zone.value = precedent;
      precedent = null;
      annuler.hidden = true;
      etat.textContent = "Texte précédent rétabli.";
      planifier();
    });
  });

  // ---- brouillons (sans numéro, sans enregistrement)
  document.querySelectorAll("[data-brouillon]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const format = btn.dataset.brouillon;
      btn.disabled = true;
      try {
        const r = await fetch(`/api/brouillon?format=${format}`, { method: "POST", body: new FormData(form) });
        if (!r.ok) throw new Error("Génération impossible");
        const blob = await r.blob();
        const nom = decodeURIComponent(
          ((r.headers.get("Content-Disposition") || "").match(/filename\*=UTF-8''([^;]+)/) || [])[1] || `brouillon.${format}`
        );
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = nom;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      } catch (e) {
        alert(e.message);
      } finally {
        btn.disabled = false;
      }
    });
  });

  // ---- avertir si on quitte avec des modifications non enregistrées
  let modifie = false;
  form.addEventListener("input", () => (modifie = true));
  form.addEventListener("submit", () => (modifie = false));
  window.addEventListener("beforeunload", (e) => {
    if (modifie) { e.preventDefault(); e.returnValue = ""; }
  });
})();
