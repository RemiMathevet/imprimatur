// Confort seulement : tout marche sans, sauf l'aperçu et le brouillon local.
const $ = (s, d = document) => d.querySelector(s);
$("[data-auto]")?.addEventListener("change", e => e.target.form.submit());
document.addEventListener("click", e => document.querySelectorAll(".menu[open]").forEach(m => m.contains(e.target) || (m.open = false)));
document.addEventListener("keydown", e => e.key === "Escape" && document.querySelectorAll(".menu[open]").forEach(m => { m.open = false; $("summary", m).focus(); }));
if ($("[data-recharge]")) setTimeout(() => location.reload(), 5000);
document.addEventListener("click", e => { const b = e.target.closest("[data-propose]"); if (b) $(`[name="${b.dataset.propose}"]`).value = b.textContent; });
document.addEventListener("click", e => { const c = e.target.closest("[data-copie]"); if (c) { c.select(); navigator.clipboard?.writeText(c.value).catch(() => {}); } });
document.addEventListener("submit", e => { const b = e.submitter, dit = e.target.dataset.patience; if (!b || !dit) return; const avant = b.textContent; setTimeout(() => b.textContent = dit); addEventListener("pagehide", () => b.textContent = avant, { once: true }); });
const lu = $("[data-enregistre]"); if (lu) localStorage.removeItem("brouillon-" + lu.dataset.enregistre);

// Bulle : ce que d'autres ont fait depuis la dernière visite. Demandé à l'ouverture, puis chaque minute.
const bulle = $("#bulle");
if (bulle) {
  const vues = new Set(JSON.parse(sessionStorage.getItem("bulles") || "[]")), nom = document.title, bouton = $("[data-prevenir]", bulle); let N = [], connues = null;
  const montrer = () => {
    const L = N.filter(x => !vues.has(x.cle)), x = L[0]; bulle.hidden = !x; document.title = (L.length ? `(${L.length}) ` : "") + nom; if (!x) return;
    $("b", bulle).textContent = x.dit; $("span", bulle).textContent = `« ${x.titre} », ${x.manuscrit}` + (L.length > 1 ? `, et ${L.length - 1} autre${L.length > 2 ? "s" : ""}` : ""); $("a", bulle).href = x.lien;
    bouton.hidden = !("Notification" in window) || Notification.permission !== "default" || !matchMedia("(pointer:fine)").matches; // un téléphone n'accepte pas ces notifications d'une simple page
  };
  const demander = async () => {
    const r = await fetch("/nouveautes").catch(() => null); if (!r?.ok) return; N = await r.json(); montrer();
    if (connues && document.hidden && window.Notification?.permission === "granted") for (const x of N.filter(x => !connues.has(x.cle))) { try { const n = new Notification(x.dit, { body: `« ${x.titre} », ${x.manuscrit}`, tag: x.cle }); n.onclick = () => { window.focus(); location = x.lien; }; } catch {} }
    connues = new Set(N.map(x => x.cle));
  };
  $("[data-plus-tard]", bulle).addEventListener("click", () => { N.forEach(x => vues.add(x.cle)); sessionStorage.setItem("bulles", JSON.stringify([...vues])); montrer(); });
  bouton.addEventListener("click", async () => { await Notification.requestPermission(); montrer(); });
  demander(); setInterval(demander, 60000);
}

const depot = $("[data-depot]");
if (depot) for (const [t, on] of [["dragover", 1], ["dragleave", 0], ["drop", 0]]) depot.addEventListener(t, e => {
  e.preventDefault(); depot.classList.toggle("dessus", !!on);
  if (t === "drop" && e.dataTransfer.files.length) $("input[type=file]", depot).files = e.dataTransfer.files;
});

const ed = $("#editeur");
if (ed) {
  const z = $("#texte"), cle = "brouillon-" + ed.dataset.cle, depart = z.value, base = ed.base.value, vu = $("#apercu"), avis = $("#brouillon");
  // grand écran : le texte à gauche, le rendu à droite, qui suit ; petit écran : l'un ou l'autre
  const grand = matchMedia("(min-width:1100px)"), voir = $("[data-voir]"), cote = () => grand.matches && localStorage.getItem("cote") !== "non"; let tour = 0, attente;
  const rendre = async () => {
    const n = ++tour, r = await fetch(ed.dataset.apercu, { method: "POST", body: new URLSearchParams({ texte: z.value, partie: ed.dataset.partie }) }); if (!r.ok) return;
    const t = document.createElement("template"), la = {}; t.innerHTML = await r.text(); if (n !== tour) return; // HTML rendu et échappé par le serveur ; une réponse en retard n'écrase pas la suivante
    vu.querySelectorAll("img").forEach(i => la[i.getAttribute("src")] = i); const M = []; // les photos déjà là ne se rechargent pas : une marque tient leur place, puis elles y reviennent
    t.content.querySelectorAll("img").forEach(i => { const s = i.getAttribute("src"), v = la[s]; if (!v) return; delete la[s]; v.alt = i.alt; const m = document.createElement("i"); i.replaceWith(m); M.push([m, v]); });
    vu.replaceChildren(t.content); M.forEach(([m, v]) => m.replaceWith(v));
  };
  const disposer = () => { const c = cote(); ed.classList.toggle("cote", c); vu.hidden = !c; z.hidden = false; voir.textContent = c ? "Masquer l’aperçu" : "Aperçu"; if (c) rendre(); };
  const garder = () => { if (!vu.hidden) { clearTimeout(attente); attente = setTimeout(rendre, 400); } return z.value === depart ? localStorage.removeItem(cle) : localStorage.setItem(cle, JSON.stringify({ base, t: z.value })); };
  // brouillon : sur cet appareil à chaque frappe, sur le serveur une seconde et demie plus tard ; une seule demande à la fois, donc jamais dans le désordre
  const etat = $("#etat"), dire = (t, grave) => { etat.textContent = t; etat.className = grave ? "alerte ko" : "doux"; }; let jeton = ed.dataset.jeton, sale = false, fini = false, encours = null, minuteur = null;
  const envoyer = (texte, plus = {}) => fetch(ed.dataset.brouillon, { method: "POST", body: new URLSearchParams({ texte, jeton, base: ed.base.value, ...plus }), signal: AbortSignal.timeout(10000), keepalive: document.hidden && texte.length < 10000 }).catch(() => null);
  const sauver = () => encours ??= (async () => {
    clearTimeout(minuteur); minuteur = null;
    while (sale && !fini) {
      sale = false; const texte = z.value, r = await envoyer(texte);
      if (r?.ok) {
        const x = await r.json(); jeton = x.jeton; if (z.value === texte) localStorage.removeItem(cle);
        x.version > +ed.base.value ? dire(`Brouillon gardé, mais ${x.par} a enregistré la version ${x.version} entre-temps : ta version te sera montrée à côté avant de la remplacer.`, 1) : dire(`Brouillon gardé à ${new Date().toLocaleTimeString("fr", { hour: "2-digit", minute: "2-digit" })}. Le bouton en fait une version.`);
      } else if (r?.status === 409) {
        fini = true; localStorage.setItem(cle + "-autre", JSON.stringify({ base, t: z.value })); dire("Ce texte a changé sur un autre appareil ou dans un autre onglet : ici, le brouillon n’est plus gardé sur le serveur. Recharge la page pour voir l’autre ; le tien te sera proposé.", 1);
      } else {
        sale = true; minuteur = setTimeout(sauver, 10000);
        dire(`Pas gardé sur le serveur (${!r ? "connexion perdue" : r.status === 401 ? "tu es déconnecté, reconnecte-toi dans un autre onglet" : "erreur " + r.status}). Ton texte est gardé sur cet appareil ; nouvel essai toutes les dix secondes.`, 1); break;
      }
    }
  })().finally(() => encours = null);
  const tape = () => { garder(); sale = true; if (fini) localStorage.setItem(cle + "-autre", JSON.stringify({ base, t: z.value })); else minuteur ??= setTimeout(sauver, 1500); };
  document.addEventListener("visibilitychange", () => document.hidden && sauver()); addEventListener("online", sauver);
  document.addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); sauver(); } }); // le réflexe Ctrl+S garde le brouillon, au lieu d'enregistrer la page web
  ed.addEventListener("submit", async e => { e.preventDefault(); fini = true; clearTimeout(minuteur); garder(); await encours; ed.submit(); }); // un brouillon encore en route n'arrive pas après la version
  addEventListener("pageshow", e => e.persisted && location.reload()); // « Précédent » ne rend pas une page périmée
  z.addEventListener("scroll", () => { if (cote()) vu.scrollTop = z.scrollTop / Math.max(1, z.scrollHeight - z.clientHeight) * (vu.scrollHeight - vu.clientHeight); });
  grand.addEventListener("change", disposer); disposer();
  const mettre = (avant, apres = "") => { // execCommand : la seule insertion qui garde l'annulation du navigateur
    const s = z.value.slice(z.selectionStart, z.selectionEnd); z.focus();
    if (!document.execCommand("insertText", false, avant + s + apres)) z.setRangeText(avant + s + apres, z.selectionStart, z.selectionEnd, "end");
    if (!s && apres) z.selectionEnd = z.selectionStart -= apres.length;
    tape();
  };
  const titre = () => { let n = 1; while (z.value.includes(`{#tbl:t${n}}`)) n++; return `Table:  {#tbl:t${n}}`; }; // légende laissée vide : l'aperçu la réclame en rouge
  const bloc = t => { const i = z.value.indexOf("\n\n", z.selectionEnd), f = i < 0 ? z.value.length : i; z.setSelectionRange(f, f); mettre((z.value.trim() ? "\n\n" : "") + t); };
  z.addEventListener("input", tape);
  z.addEventListener("paste", e => { // cellules copiées d'un tableur : tabulations et lignes
    const L = e.clipboardData.getData("text/plain").replace(/\r/g, "").replace(/\n$/, "").split("\n").map(l => l.split("\t"));
    if (L.length < 2 || L[0].length < 2 || L.some(l => l.length !== L[0].length)) return;
    e.preventDefault(); const [t, ...r] = L.map(l => "| " + l.map(c => c.trim().replace(/\|/g, "\\|")).join(" | ") + " |");
    bloc([titre() + "\n", t, "|" + "---|".repeat(L[0].length), ...r].join("\n"));
  });
  const image = $("#image"), figure = k => bloc(`![](fig:${k})`);
  $("[data-figure]").addEventListener("change", e => { const k = e.target.value; e.target.value = ""; k === "*" ? image.click() : k && figure(k); });
  image.addEventListener("change", async () => {
    const f = new FormData(); f.append("image", image.files[0]); image.value = "";
    const r = await fetch(ed.dataset.figures, { method: "POST", body: f }), k = new URL(r.url).searchParams.get("ajoutee"); // la page répond par une redirection qui porte la clé
    k ? figure(k) : ($("#refus").hidden = false);
  });
  const lire = k => JSON.parse(localStorage.getItem(k) || "null"), deux = [cle, cle + "-autre"], b = deux.map(lire).find(x => x && x.t !== depart), oublier = () => { deux.forEach(k => lire(k)?.t === b.t && localStorage.removeItem(k)); avis.hidden = true; };
  if (b && b.t !== depart) avis.hidden = false;
  ed.addEventListener("click", async e => {
    const d = e.target.closest("button")?.dataset; if (!d) return;
    if (d.entoure) mettre(d.entoure, d.entoure);
    if ("tableau" in d) bloc(`${titre()}\n\n| Colonne 1 | Colonne 2 |\n|---|---|\n| a | b |`);
    if (d.debut) { const i = z.value.lastIndexOf("\n", z.selectionStart - 1) + 1; z.setSelectionRange(i, i); mettre(d.debut); }
    if ("reprendre" in d) { z.value = b.t; ed.base.value = b.base; oublier(); tape(); }
    if ("jeter" in d) oublier();
    if ("abandonner" in d) { const t = z.value; sale = false; fini = true; await encours; const r = await envoyer(t, { acte: "jeter" }); if (!r?.ok) return dire("Pas de réponse du serveur : le brouillon est toujours là. Recharge la page.", 1); localStorage.setItem(cle, JSON.stringify({ base, t })); location.reload(); } // abandonné par erreur : la page rechargée propose de le reprendre
    if ("voir" in d) {
      if (grand.matches) { localStorage.setItem("cote", cote() ? "non" : "oui"); return disposer(); }
      if (vu.hidden) await rendre();
      vu.hidden = !vu.hidden; z.hidden = !vu.hidden; e.target.textContent = vu.hidden ? "Aperçu" : "Écrire";
    }
  });
  $("[data-cite]").addEventListener("change", e => { if (e.target.value) mettre(`[@${e.target.value}]`); e.target.value = ""; });
}
