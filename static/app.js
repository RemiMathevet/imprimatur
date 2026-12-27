// Confort seulement : tout marche sans, sauf l'aperçu et le brouillon local.
const $ = (s, d = document) => d.querySelector(s);
const mem = { get: k => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch {} }, del: k => { try { localStorage.removeItem(k); } catch {} } }; // stockage plein ou interdit par le navigateur : on s'en passe, et « Enregistrer » marche toujours
$("[data-auto]")?.addEventListener("change", e => e.target.form.submit());
document.addEventListener("click", e => document.querySelectorAll(".menu[open]").forEach(m => m.contains(e.target) || (m.open = false)));
document.addEventListener("keydown", e => e.key === "Escape" && document.querySelectorAll(".menu[open]").forEach(m => { m.open = false; $("summary", m).focus(); }));
if ($("[data-recharge]")) { let saisi = false; addEventListener("input", () => saisi = true); setInterval(() => saisi || document.activeElement?.matches("input,textarea,select") || location.reload(), 5000); } // jamais sous les doigts de quelqu'un qui remplit un formulaire
document.addEventListener("keydown", e => { if (e.target.matches?.("select[data-figure],select[data-cite]") && /^Arrow(Up|Down)$/.test(e.key) && !e.altKey && e.target.showPicker) { e.preventDefault(); e.target.showPicker(); } }); // ces menus agissent dès qu'on choisit : au clavier, la flèche ouvre la liste au lieu de choisir à chaque pas
document.addEventListener("click", e => { const b = e.target.closest("[data-confirme]"); if (b && !confirm(b.dataset.confirme)) e.preventDefault(); }); // ce qui ne se rattrape pas
document.addEventListener("click", e => { const b = e.target.closest("[data-propose]"); if (b) $(`[name="${b.dataset.propose}"]`).value = b.textContent; });
document.addEventListener("click", e => { const c = e.target.closest("[data-copie]"); if (c) { c.select(); navigator.clipboard?.writeText(c.value).catch(() => {}); } });
// un lien qui prépare un fichier : le menu se referme et la page dit, en haut, que le fichier arrive
document.addEventListener("click", e => { const a = e.target.closest("a[data-patience]"); if (!a) return; a.closest(".menu")?.removeAttribute("open"); let p = $("#patience"); if (!p) { p = document.createElement("p"); p.id = "patience"; p.className = "alerte ok"; p.setAttribute("role", "status"); $("main").prepend(p); } p.textContent = a.dataset.patience; p.scrollIntoView({ block: "nearest" }); });
// réglages rapides du bandeau : appliqués sans recharger, le menu reste ouvert pour le réglage suivant
$(".vite")?.addEventListener("submit", e => { const b = e.submitter; if (!b) return; e.preventDefault(); fetch("/parametres", { method: "POST", body: new FormData(e.target, b) }).then(r => { if (!r.ok) return location.reload(); const H = document.documentElement; if (["auto", "normale"].includes(b.value)) delete H.dataset[b.name]; else H.dataset[b.name] = b.value; e.target.querySelectorAll(`[name=${b.name}]`).forEach(x => x.setAttribute("aria-pressed", x === b)); }); });
$("nav [aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" }); // le ruban des rubriques s'ouvre sur celle où l'on est
document.addEventListener("click", e => { const b = e.target.closest("[data-copier]"); if (!b) return; const c = $(b.dataset.copier); c.select(); navigator.clipboard?.writeText(c.value).then(() => b.textContent = "Copié").catch(() => {}); });
{ const K = ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight", "b", "a"]; let k = 0; // pour le plaisir : le code Konami fait tourner les trois habillages cachés
  document.addEventListener("keydown", e => { k = e.key === K[k] ? k + 1 : +(e.key === K[0]); if (k < K.length) return; k = 0; const T = ["terminal", "win98", "synthwave"], f = new FormData(); f.set("theme", T[(T.indexOf(document.documentElement.dataset.theme) + 1) % 3]); fetch("/parametres", { method: "POST", body: f }).then(() => location.reload()); }); }
document.addEventListener("submit", e => { const b = e.submitter, dit = e.target.dataset.patience; if (!b || !dit) return; const avant = b.textContent; setTimeout(() => b.textContent = dit); addEventListener("pagehide", () => b.textContent = avant, { once: true }); });
const lu = $("[data-enregistre]"); if (lu) mem.del("brouillon-" + lu.dataset.enregistre);

// Bulle : ce que d'autres ont fait depuis la dernière visite. Demandé à l'ouverture, puis chaque minute.
const bulle = $("#bulle");
if (bulle) {
  // une annonce se montre une fois, sur une page : ensuite elle reste dans « À voir », sans rien recouvrir
  const vues = new Set(JSON.parse(sessionStorage.getItem("bulles") || "[]")), nom = document.title, bouton = $("[data-prevenir]"), ranger = () => sessionStorage.setItem("bulles", JSON.stringify([...vues])); let N = [], connues = null;
  addEventListener("pagehide", () => { if (!bulle.hidden) { N.forEach(x => vues.add(x.cle)); ranger(); } });
  const montrer = () => {
    N.forEach(x => new URL(x.lien, location).pathname === location.pathname && vues.add(x.cle)); // on y est déjà
    const L = N.filter(x => !vues.has(x.cle)), x = L[0]; bulle.hidden = !x; document.title = (N.length ? `(${N.length}) ` : "") + nom; if (!x) return;
    $("b", bulle).textContent = x.dit; $("span", bulle).textContent = `« ${x.titre} », ${x.manuscrit}` + (L.length > 1 ? `, et ${L.length - 1} autre${L.length > 2 ? "s" : ""}` : ""); $("a", bulle).href = x.lien;
    if (bouton) bouton.hidden = !("Notification" in window) || Notification.permission !== "default" || !matchMedia("(pointer:fine)").matches; // un téléphone n'accepte pas ces notifications d'une simple page
  };
  const demander = async () => {
    const r = await fetch("/nouveautes").catch(() => null); if (!r?.ok) return; N = await r.json(); montrer();
    if (connues && document.hidden && window.Notification?.permission === "granted") for (const x of N.filter(x => !connues.has(x.cle))) { try { const n = new Notification(x.dit, { body: `« ${x.titre} », ${x.manuscrit}`, tag: x.cle }); n.onclick = () => { window.focus(); location = x.lien; }; } catch {} }
    connues = new Set(N.map(x => x.cle));
  };
  $("[data-plus-tard]", bulle).addEventListener("click", () => { N.forEach(x => vues.add(x.cle)); ranger(); montrer(); });
  bouton?.addEventListener("click", async () => { await Notification.requestPermission(); montrer(); });
  demander(); setInterval(demander, 60000);
}

const depot = $("[data-depot]");
if (depot) for (const [t, on] of [["dragover", 1], ["dragleave", 0], ["drop", 0]]) depot.addEventListener(t, e => {
  e.preventDefault(); depot.classList.toggle("dessus", !!on);
  if (t === "drop" && e.dataTransfer.files.length) $("input[type=file]", depot).files = e.dataTransfer.files;
});

// un petit tableau à corriger : lignes en plus, collage depuis un tableur, Entrée descend d'une case au lieu d'enregistrer
const gr = $("#grille");
if (gr) {
  const corps = $("tbody", gr), plus = $("[data-ligne]", gr), dit = $("#etat"), vierge = corps.lastElementChild.cloneNode(true); let sale = "sale" in gr.dataset;
  const cases = tr => [...tr.querySelectorAll("[name=c]")], ajouter = () => { const tr = vierge.cloneNode(true); corps.append(tr); return tr; };
  plus.hidden = false; plus.addEventListener("click", () => { const libre = [...corps.rows].findLastIndex(r => r.querySelector("[name=retire]") || cases(r).some(c => c.value)) + 1; cases(corps.rows[libre] || ajouter())[0].focus(); });
  gr.addEventListener("keydown", e => { if (e.key !== "Enter" || !/^[ch]$/.test(e.target.name) || e.target.tagName === "TEXTAREA") return; e.preventDefault(); const tr = e.target.closest("tr"); if (e.target.name === "c") cases(tr.nextElementSibling || ajouter())[cases(tr).indexOf(e.target)].focus(); });
  gr.addEventListener("paste", e => {
    const t = e.clipboardData.getData("text/plain").replace(/\r/g, "").replace(/\n$/, ""); if (e.target.name !== "c" || !(e.target.tagName === "TEXTAREA" ? /\t/ : /[\t\n]/).test(t)) return;
    e.preventDefault(); let tr = e.target.closest("tr"), trop = 0; const i = cases(tr).indexOf(e.target);
    for (const l of t.split("\n")) { tr ||= ajouter(); const K = cases(tr); l.split("\t").forEach((v, j) => K[i + j] ? K[i + j].value = v.trim() : trop = Math.max(trop, i + j + 1 - K.length)); tr = tr.nextElementSibling; }
    sale = true; dit.textContent = trop ? `Collé, sauf ${trop} colonne${trop > 1 ? "s" : ""} qui dépasse${trop > 1 ? "nt" : ""} du tableau.` : "Collé. Rien n’est enregistré avant le bouton."; dit.className = trop ? "alerte att" : "doux";
  });
  gr.addEventListener("input", () => sale = true); gr.addEventListener("submit", () => sale = false); addEventListener("beforeunload", e => sale && e.preventDefault());
}

const ed = $("#editeur");
if (ed) {
  const z = $("#texte"), cle = "brouillon-" + ed.dataset.cle, depart = z.value, base = ed.base.value, vu = $("#apercu"), avis = $("#brouillon");
  // grand écran : le texte à gauche, le rendu à droite, qui suit ; petit écran : l'un ou l'autre
  const grand = matchMedia("(min-width:1100px)"), voir = $("[data-voir]"), cote = () => grand.matches && mem.get("cote") !== "non"; let tour = 0, attente;
  const rendre = async () => {
    const n = ++tour, r = await fetch(ed.dataset.apercu, { method: "POST", body: new URLSearchParams({ texte: z.value, partie: ed.dataset.partie }) }); if (!r.ok) return;
    const t = document.createElement("template"), la = {}; t.innerHTML = await r.text(); if (n !== tour) return; // HTML rendu et échappé par le serveur ; une réponse en retard n'écrase pas la suivante
    vu.querySelectorAll("img").forEach(i => la[i.getAttribute("src")] = i); const M = []; // les photos déjà là ne se rechargent pas : une marque tient leur place, puis elles y reviennent
    t.content.querySelectorAll("img").forEach(i => { const s = i.getAttribute("src"), v = la[s]; if (!v) return; delete la[s]; v.alt = i.alt; const m = document.createElement("i"); i.replaceWith(m); M.push([m, v]); });
    vu.replaceChildren(t.content); M.forEach(([m, v]) => m.replaceWith(v));
  };
  const disposer = () => { const c = cote(); ed.classList.toggle("cote", c); vu.hidden = !c; z.hidden = false; voir.textContent = c ? "Masquer l’aperçu" : "Aperçu"; if (c) rendre(); };
  const garder = () => { if (!vu.hidden) { clearTimeout(attente); attente = setTimeout(rendre, 400); } return z.value === depart ? mem.del(cle) : mem.set(cle, JSON.stringify({ base: ed.base.value, t: z.value })); };
  // brouillon : sur cet appareil à chaque frappe, sur le serveur une seconde et demie plus tard ; une seule demande à la fois, donc jamais dans le désordre
  const etat = $("#etat"), dire = (t, grave) => { etat.textContent = t; etat.className = grave ? "alerte ko" : "doux"; }; let jeton = ed.dataset.jeton, sale = false, fini = false, encours = null, minuteur = null;
  const envoyer = (texte, plus = {}) => fetch(ed.dataset.brouillon, { method: "POST", body: new URLSearchParams({ texte, jeton, base: ed.base.value, ...plus }), signal: AbortSignal.timeout(10000), keepalive: document.hidden && texte.length < 10000 }).catch(() => null);
  const sauver = () => encours ??= (async () => {
    clearTimeout(minuteur); minuteur = null;
    while (sale && !fini) {
      sale = false; const texte = z.value, r = await envoyer(texte);
      const x = r?.ok ? await r.json().catch(() => null) : null; // une page de connexion ou de mandataire rendue à la place de la réponse n'est pas un « gardé »
      if (x) {
        jeton = x.jeton; if (z.value === texte) mem.del(cle);
        x.version > +ed.base.value ? dire(`Brouillon gardé, mais ${x.par} a enregistré la version ${x.version} entre-temps : ta version te sera montrée à côté avant de la remplacer.`, 1) : dire(`Brouillon gardé à ${new Date().toLocaleTimeString("fr", { hour: "2-digit", minute: "2-digit" })}. Le bouton en fait une version.`);
      } else if (r?.status === 409) {
        fini = true; mem.set(cle + "-autre", JSON.stringify({ base: ed.base.value, t: z.value })); dire("Ce texte a changé sur un autre appareil ou dans un autre onglet : ici, le brouillon n’est plus gardé sur le serveur. Recharge la page pour voir l’autre ; le tien te sera proposé.", 1);
      } else {
        sale = true; minuteur = setTimeout(sauver, 10000);
        dire(`Pas gardé sur le serveur (${!r ? "connexion perdue" : r.status === 401 ? "tu es déconnecté, reconnecte-toi dans un autre onglet" : r.ok ? "réponse illisible" : "erreur " + r.status}). Ton texte est gardé sur cet appareil ; nouvel essai toutes les dix secondes.`, 1); break;
      }
    }
  })().finally(() => encours = null);
  const tape = () => { garder(); sale = true; if (fini) mem.set(cle + "-autre", JSON.stringify({ base: ed.base.value, t: z.value })); else minuteur ??= setTimeout(sauver, 1500); };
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
  const lire = k => JSON.parse(mem.get(k) || "null"), deux = [cle, cle + "-autre"], b = deux.map(lire).find(x => x && x.t !== depart), oublier = () => { deux.forEach(k => lire(k)?.t === b.t && mem.del(k)); avis.hidden = true; };
  if (b && b.t !== depart) avis.hidden = false;
  ed.addEventListener("click", async e => {
    const d = e.target.closest("button")?.dataset; if (!d) return;
    if (d.entoure) mettre(d.entoure, d.entoure);
    if ("tableau" in d) bloc(`${titre()}\n\n| Colonne 1 | Colonne 2 |\n|---|---|\n| a | b |`);
    if (d.debut) { const i = z.value.lastIndexOf("\n", z.selectionStart - 1) + 1; z.setSelectionRange(i, i); mettre(d.debut); }
    if ("reprendre" in d) { z.value = b.t; ed.base.value = b.base; oublier(); tape(); }
    if ("jeter" in d) oublier();
    if ("abandonner" in d) { const t = z.value; sale = false; fini = true; await encours; const r = await envoyer(t, { acte: "jeter" }); if (!r?.ok) return dire("Pas de réponse du serveur : le brouillon est toujours là. Recharge la page.", 1); mem.set(cle, JSON.stringify({ base: ed.base.value, t })); location.reload(); } // abandonné par erreur : la page rechargée propose de le reprendre
    if ("voir" in d) {
      if (grand.matches) { mem.set("cote", cote() ? "non" : "oui"); return disposer(); }
      if (vu.hidden) await rendre();
      vu.hidden = !vu.hidden; z.hidden = !vu.hidden; e.target.textContent = vu.hidden ? "Aperçu" : "Écrire";
    }
  });
  $("[data-cite]").addEventListener("change", e => { if (e.target.value) mettre(`[@${e.target.value}]`); e.target.value = ""; });
  // titres : le menu dit le style de la ligne où est le curseur et le change ; le plan est l'arbre des titres, il dit où l'on est et y mène
  const niveau = $("[data-niveau]"), plan = $("#plan"), arbre = $("ul", plan), bplan = $("[data-plan]"), TITRE = /^ {0,3}(#{1,6})[ \t]+(?=\S)/, ligne = () => { const i = z.value.lastIndexOf("\n", z.selectionStart - 1) + 1, f = z.value.indexOf("\n", i); return [i, z.value.slice(i, f < 0 ? undefined : f)]; };
  const aller = i => { z.focus(); z.setSelectionRange(i, i); z.scrollTop = Math.max(0, z.scrollHeight * z.value.slice(0, i).split("\n").length / z.value.split("\n").length - 40); z.blur(); z.focus(); situer(); }; // ponytail: défilement au prorata des lignes, puis le navigateur ramène le curseur à l'écran
  const situer = () => {
    const [i] = ligne(), T = []; let n = 0;
    for (const x of z.value.split("\n")) { const m = x.match(TITRE); if (m) T.push([n, Math.min(Math.max(m[1].length, 2), 4), x.slice(m[0].length).replace(/[ \t]*#*$/, "")]); n += x.length + 1; }
    niveau.value = (T.find(t => t[0] === i) || [0, 0])[1]; bplan.hidden = !T.length; if (!T.length) plan.open = false;
    const ici = T.findLast(t => t[0] <= i)?.[0];
    arbre.replaceChildren(...T.map(([n, k, t]) => { const li = document.createElement("li"), b = document.createElement("button"); li.className = "r" + (k - 2); b.type = "button"; b.textContent = t; b.dataset.va = n; if (n === ici) b.setAttribute("aria-current", "true"); li.append(b); return li; }));
  };
  const ouvrir = o => { plan.open = o; bplan.setAttribute("aria-expanded", o); bplan.textContent = o ? "Masquer le plan" : "Plan"; mem.set("plan", o ? "oui" : "non"); };
  bplan.addEventListener("click", () => ouvrir(!plan.open)); arbre.addEventListener("click", e => { const b = e.target.closest("[data-va]"); if (!b) return; if (z.hidden) vu.querySelectorAll("h1,h2,h3,h4,h5,h6")[[...arbre.querySelectorAll("[data-va]")].indexOf(b)]?.scrollIntoView({ block: "start" }); else aller(+b.dataset.va); if (!grand.matches) ouvrir(false); }); // ponytail: en aperçu seul, le n-ième titre du plan est le n-ième titre rendu (faux si un bloc de code contient une ligne « # »)
  niveau.addEventListener("change", () => {
    const [i, l] = ligne(), vieux = (l.match(/^ {0,3}#{1,6}[ \t]*/) || [""])[0], neuf = +niveau.value ? "#".repeat(niveau.value) + " " : "", ou = Math.max(z.selectionStart + neuf.length - vieux.length, i + neuf.length);
    z.focus(); z.setSelectionRange(i, i + vieux.length);
    if (!document.execCommand(neuf ? "insertText" : "delete", false, neuf)) z.setRangeText(neuf, i, i + vieux.length, "end");
    z.setSelectionRange(ou, ou); tape(); situer();
  });
  for (const t of ["keyup", "click", "focus", "input"]) z.addEventListener(t, situer); situer(); if (grand.matches && !bplan.hidden && mem.get("plan") === "oui") ouvrir(true);
}
