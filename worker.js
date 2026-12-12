/*
 * Vettorializzazione - worker di calcolo
 *
 * Gira in un thread separato, cosi' la pagina resta reattiva. Fa tre cose:
 *   1. legge le slice (DXF di punti) e la nuvola campionata (LAS) un pezzo alla volta;
 *      la nuvola resta divisa in pezzi da 2 milioni di punti (12 byte per punto) e, se supera il massimo
 *      indicato dalla pagina, viene diradata in modo uniforme mentre si legge;
 *      senza slice basta la nuvola: Python analizza le altezze dell'edificio e taglia da solo le tre sezioni;
 *   2. avvia Python nel browser (Pyodide, con numpy e scipy) e carica il codice della cartella py/;
 *   3. lancia l'algoritmo e restituisce il DXF alla pagina.
 * I file del progetto Trimble Connect vengono scaricati dagli indirizzi temporanei che la pagina
 * chiede a Connect: il token dell'utente resta nella pagina e non arriva mai qui.
 */
"use strict";

// Versione di Pyodide: per cambiarla basta questa riga (elenco su https://pyodide.org).
var PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/";
var CODICE = ["vettorializza_slice.py", "ricostruisci.py", "volume.py", "leggi_punti.py", "esegui_browser.py"];
var MARGINE = 1.5;   // metri attorno alle slice entro cui si tengono i punti della nuvola

var python = null;        // promessa di Pyodide pronto
var attese = {};          // indirizzi temporanei richiesti alla pagina

function dico(tipo, dati) {
  var m = dati || {};
  m.tipo = tipo;
  postMessage(m);
}

function megabyte(byte) { return (byte / 1048576).toFixed(0) + " MB"; }

// Avanzamento della lettura: un messaggio alla pagina solo quando cambia la percentuale.
function avanzamentoLettura(totale) {
  var ultima = -1;
  return function (byte) {
    var percento = totale ? Math.floor(100 * byte / totale) : -2;
    if (percento === ultima) return;
    ultima = percento;
    dico("avanzamento", { frazione: totale ? byte / totale : null });
  };
}

function avviaPython(versione) {
  if (python) return python;
  python = (async function () {
    importScripts(PYODIDE + "pyodide.js");
    var py = await loadPyodide({ indexURL: PYODIDE });
    await py.loadPackage(["numpy", "scipy"]);
    py.FS.mkdirTree("/codice");
    py.FS.mkdirTree("/dati");
    for (var i = 0; i < CODICE.length; i++) {
      var r = await fetch("py/" + CODICE[i] + "?v=" + encodeURIComponent(versione), { cache: "no-cache" });
      if (!r.ok) throw new Error("Codice non trovato: py/" + CODICE[i] + " (" + r.status + ")");
      py.FS.writeFile("/codice/" + CODICE[i], await r.text());
    }
    py.runPython("import sys\nif '/codice' not in sys.path:\n    sys.path.insert(0, '/codice')");
    return py;
  })();
  python.catch(function () { python = null; });
  return python;
}

// Indirizzo temporaneo di un file del progetto: lo chiede alla pagina e aspetta la risposta.
function chiediIndirizzo(indice) {
  return new Promise(function (ok, no) {
    attese[indice] = { ok: ok, no: no };
    dico("serve_url", { indice: indice });
  });
}

async function apri(sorgente, indice) {
  if (sorgente.file) return { flusso: sorgente.file.stream(), byte: sorgente.file.size };
  var url = await chiediIndirizzo(indice);
  var r;
  try { r = await fetch(url); } catch (e) { throw new Error("Il browser non riesce a scaricare " + sorgente.nome + "."); }
  if (!r.ok || !r.body) throw new Error("Scaricamento di " + sorgente.nome + " non riuscito (errore " + r.status + ").");
  return { flusso: r.body, byte: Number(r.headers.get("Content-Length")) || sorgente.byte || 0 };
}

function comeByte(vettore) { return new Uint8Array(vettore.buffer, vettore.byteOffset, vettore.byteLength); }

async function elabora(m) {
  var pronto = avviaPython(m.versione);
  pronto.catch(function () {});          // l'errore viene raccolto piu' sotto, all'await
  var Lettori = self.Lettori;
  var slice = [];
  var area = null;

  for (var k = 0; k < 3; k++) {
    var s = m.sorgenti[k];
    if (!s) continue;
    dico("stato", { testo: "Lettura di " + s.nome + "…" });
    var a = await apri(s, k);
    var r = await Lettori.leggiDxfPunti(a.flusso, avanzamentoLettura(a.byte));
    if (r.punti < 100) {
      throw new Error(s.nome + ": trovati solo " + r.punti + " punti. Serve un DXF di punti (entità POINT) esportato dalla slice.");
    }
    var box = Lettori.ingombro(r.xyz);
    area = area ? { xmin: Math.min(area.xmin, box.xmin), xmax: Math.max(area.xmax, box.xmax),
                    ymin: Math.min(area.ymin, box.ymin), ymax: Math.max(area.ymax, box.ymax) } : box;
    dico("log", { testo: s.nome + ": " + r.punti.toLocaleString("it-IT") + " punti, quota " + r.xyz[2].toFixed(2) + " m" });
    slice.push(r.xyz);
  }
  if (!slice.length && !m.sorgenti[3]) throw new Error("Servono le tre slice oppure la nuvola campionata.");

  var nuvola = null;
  var diradata = 1;
  var sn = m.sorgenti[3];
  if (sn) {
    dico("stato", { testo: "Lettura di " + sn.nome + "…" });
    var an = await apri(sn, 3);
    // Senza slice non c'e' un'area da ritagliare: si tiene tutta la nuvola e le sezioni le taglia Python.
    var limiti = area ? { xmin: area.xmin - MARGINE, xmax: area.xmax + MARGINE, ymin: area.ymin - MARGINE, ymax: area.ymax + MARGINE } : null;
    var rn = await Lettori.leggiLas(an.flusso, limiti, avanzamentoLettura(an.byte), { massimo: m.massimo_punti || 0 });
    dico("log", { testo: sn.nome + ": LAS " + rn.intestazione.versione + ", " + rn.letti.toLocaleString("it-IT") +
      " punti, " + rn.tenuti.toLocaleString("it-IT") + (area ? " nell'area delle slice (" : " tenuti (") + megabyte(12 * rn.tenuti) + ")" });
    if (rn.passo > 1) {
      dico("log", { testo: "La nuvola supera il massimo di " + Number(m.massimo_punti).toLocaleString("it-IT") +
        " punti per questo computer: è stata diradata tenendo un punto ogni " + rn.passo + "." });
    }
    if (rn.tenuti < 1000) {
      throw new Error(area
        ? sn.nome + ": quasi nessun punto cade nell'area delle slice. La nuvola deve essere nello stesso sistema di coordinate (UCS) delle slice."
        : sn.nome + ": la nuvola contiene meno di 1000 punti.");
    }
    if (!area) dico("log", { testo: "Slice non scelte: le tre sezioni vengono ricavate dalla nuvola campionata." });
    nuvola = rn.pezzi;
    diradata = rn.passo;
  }

  dico("stato", { testo: "Avvio di Python nel browser (la prima volta scarica alcune decine di MB)…" });
  var py = await pronto;

  // Dati per Python: file binari nella memoria di Pyodide.
  var vecchi = py.FS.readdir("/dati");
  for (var i = 0; i < vecchi.length; i++) {
    if (vecchi[i] !== "." && vecchi[i] !== "..") py.FS.unlink("/dati/" + vecchi[i]);
  }
  for (var j = 0; j < slice.length; j++) py.FS.writeFile("/dati/slice_" + j + ".bin", comeByte(slice[j]));
  // La nuvola resta a pezzi: ogni pezzo passa a Pyodide senza essere copiato e Python li legge uno alla volta.
  for (var q = 0; nuvola && q < nuvola.length; q++) {
    py.FS.writeFile("/dati/volume_" + ("000" + q).slice(-4) + ".bin", comeByte(nuvola[q]), { canOwn: true });
    nuvola[q] = null;
  }
  slice = null;
  nuvola = null;

  dico("stato", { testo: m.sorgenti[0] ? "Elaborazione: muri, aperture, controllo sulla nuvola…"
    : "Elaborazione: analisi delle altezze, taglio delle sezioni, muri, aperture…" });
  self.registraPy = function (testo) { dico("log", { testo: String(testo) }); };
  py.globals.set("parametri_json", JSON.stringify(m.parametri || {}));
  var riepilogo = await py.runPythonAsync(
    "import js, esegui_browser\n" +
    "esegui_browser.esegui('/dati', parametri_json, log=lambda *a: js.registraPy(' '.join(str(x) for x in a)), libera=True)\n");
  var esito = JSON.parse(String(riepilogo));
  esito.diradata = diradata;
  riepilogo = JSON.stringify(esito);
  var dxf = py.FS.readFile("/dati/risultato.dxf");
  var uscita = dxf.buffer.slice(dxf.byteOffset, dxf.byteOffset + dxf.byteLength);
  postMessage({ tipo: "finito", riepilogo: String(riepilogo), dxf: uscita }, [uscita]);
}

function messaggioChiaro(errore) {
  var testo = String((errore && errore.message) || errore || "errore sconosciuto");
  // Errori di Python: l'ultima riga e' quella utile, il resto va nel registro.
  var righe = testo.trim().split("\n");
  var ultima = righe[righe.length - 1].replace(/^(ValueError|RuntimeError|Exception):\s*/, "");
  if (/MemoryError|out of memory|Out of memory/i.test(testo)) {
    ultima = "Memoria del browser insufficiente per questi file. Chiudi le altre schede e riprova; se non basta usa una nuvola campionata più rada, oppure il programma sul computer (vedi LEGGIMI).";
  }
  return { messaggio: "Elaborazione non riuscita: " + ultima, dettaglio: testo };
}

self.onmessage = function (ev) {
  var m = ev.data || {};
  if (m.tipo === "url") {
    var attesa = attese[m.indice];
    delete attese[m.indice];
    if (attesa) { if (m.errore) attesa.no(new Error(m.errore)); else attesa.ok(m.url); }
  } else if (m.tipo === "avvia") {
    elabora(m).catch(function (e) { dico("errore", messaggioChiaro(e)); });
  }
};

importScripts("lettori.js" + (self.location && self.location.search ? self.location.search : ""));
