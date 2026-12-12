/*
 * Vettorializzazione - estensione per Trimble Connect
 *
 * Da tre slice orizzontali di una nuvola di punti (DXF di punti esportati da Trimble RealWorks) e,
 * se c'e', dalla nuvola del piano campionata a 2 cm (LAS non compresso) produce la pianta in DXF.
 *
 * 1. Si compila il questionario (spessori dei muri, larghezze di finestre e porte, edificio regolare o no).
 * 2. Si scelgono i file tra quelli del progetto Trimble Connect, oppure dal computer.
 * 3. Il calcolo gira nel browser, su questo computer: i file vengono letti a pezzi e l'algoritmo
 *    (lo stesso codice Python della riga di comando, cartella py/) gira con Pyodide in un worker.
 *    Nessun dato passa da altri server.
 * 4. Il DXF si salva in una cartella del progetto e si puo' scaricare.
 *
 * Le parti 4 e 5 (collegamento a Trimble Connect e file del progetto) sono le stesse
 * dell'estensione "Punti in DXF", gia' verificate dentro Connect.
 * La pagina funziona anche aperta da sola, fuori da Trimble Connect, con i file del computer.
 */
(function () {
  "use strict";

  var VERSIONE = "4";            // cambia a ogni modifica: evita che il browser usi file vecchi
  var ESTENSIONI_SLICE = /\.dxf$/i;
  var ESTENSIONI_NUVOLA = /\.las$/i;

  function el(id) { return document.getElementById(id); }

  // Messaggio sotto i pulsanti. Tipo: "" (riuscito), "attesa" oppure "errore".
  function esito(testo, tipo) {
    el("esito").textContent = testo || "";
    el("esito").className = tipo || "";
  }

  // =====================================================================
  // 1. QUESTIONARIO
  // =====================================================================

  var VOCI = [
    ["muro_1", "Muro 1"], ["muro_2", "Muro 2"], ["muro_3", "Muro 3"], ["muro_4", "Muro 4"],
    ["muro_5", "Muro 5"], ["muro_6", "Muro 6"],
    ["finestra_1", "Finestra 1"], ["finestra_2", "Finestra 2"], ["finestra_3", "Finestra 3"], ["finestra_4", "Finestra 4"],
    ["porta_1", "Porta 1"], ["porta_2", "Porta 2"], ["porta_3", "Porta 3"], ["porta_4", "Porta 4"]
  ];

  function numeroCm(testo) {
    var t = String(testo || "").trim().replace(",", ".");
    if (!t) return null;
    var n = Number(t);
    return isFinite(n) && n > 0 ? n : NaN;
  }

  // Valori del questionario in metri. Lancia un errore con il nome della voce sbagliata.
  function leggiQuestionario() {
    var par = {};
    VOCI.forEach(function (v) {
      var n = numeroCm(el("q-" + v[0]).value);
      if (n === null) return;
      if (isNaN(n) || n > 1000) throw new Error("Valore non valido per " + v[1] + ": scrivi i centimetri, per esempio 30.");
      par[v[0]] = n / 100;
    });
    var s = numeroCm(el("q-scostamento").value);
    if (s === null || isNaN(s) || s > 50) throw new Error("Scostamento massimo non valido: scrivi i centimetri, per esempio 3.");
    par.scostamento_max = s / 100;
    // Edificio regolare: muri allineati e ad angolo retto, ricostruiti dagli spessori scritti sopra.
    // Servono tre slice, la nuvola campionata e almeno uno spessore: altrimenti il calcolo segue il percorso normale.
    par.muri_allineati = el("q-regolare").checked ? 1 : 0;
    // Sezioni ricavate dalla nuvola (usate solo se non si scelgono le slice): altezze dal pavimento in centimetri.
    // Vuote = le sceglie il programma dopo aver analizzato le altezze dell'edificio (soffitti, davanzali, architravi).
    var sezioni = [["sez-bassa", "sezione_bassa", "Sezione bassa", null], ["sez-media", "sezione_media", "Sezione media", null],
                   ["sez-alta", "sezione_alta", "Sezione alta", null], ["sez-spessore", "sezione_spessore", "Spessore delle sezioni", 10]];
    sezioni.forEach(function (v) {
      var testo = String(el("q-" + v[0]).value || "").trim().replace(",", ".");
      if (testo === "") { if (v[3] !== null) par[v[1]] = v[3] / 100; return; }
      var n = Number(testo);
      if (!isFinite(n) || n <= 0 || n > 1000) throw new Error(v[2] + ": \"" + testo + "\" non è una misura valida in centimetri.");
      par[v[1]] = n / 100;
    });
    var date = [par.sezione_bassa, par.sezione_media, par.sezione_alta].filter(function (q) { return q !== undefined; });
    for (var i = 1; i < date.length; i++) {
      if (date[i - 1] >= date[i]) throw new Error("Le altezze delle sezioni devono crescere: bassa, media, alta.");
    }
    if (par.sezione_spessore > 0.5) throw new Error("Spessore delle sezioni: al massimo 50 centimetri.");
    return par;
  }

  // Il questionario resta compilato tra una sessione e l'altra (solo in questo browser).
  function ricordaQuestionario() {
    try {
      var dati = {};
      VOCI.concat([["scostamento"]]).forEach(function (v) { dati[v[0]] = el("q-" + v[0]).value; });
      dati.regolare = el("q-regolare").checked ? "1" : "0";
      ["sez-bassa", "sez-media", "sez-alta", "sez-spessore"].forEach(function (k) { dati[k] = el("q-" + k).value; });
      window.localStorage.setItem("vettorializzazione.questionario", JSON.stringify(dati));
    } catch (e) { /* memoria del browser non disponibile: non importa */ }
  }

  function ripristinaQuestionario() {
    try {
      var dati = JSON.parse(window.localStorage.getItem("vettorializzazione.questionario") || "{}");
      Object.keys(dati).forEach(function (k) {
        if (k === "regolare") { el("q-regolare").checked = dati[k] !== "0"; return; }
        if (el("q-" + k) && dati[k] !== "") el("q-" + k).value = dati[k];
      });
    } catch (e) { /* come sopra */ }
  }

  // =====================================================================
  // 2. FILE SCELTI
  // =====================================================================

  // Quattro posti: tre slice e la nuvola campionata. Ogni scelta e'
  // { nome, byte, file }            file del computer
  // { nome, byte, id, cartella }    file del progetto Trimble Connect
  var POSTI = [
    { chiave: "slice-0", titolo: "Slice 1", regola: ESTENSIONI_SLICE, cosa: "DXF di punti" },
    { chiave: "slice-1", titolo: "Slice 2", regola: ESTENSIONI_SLICE, cosa: "DXF di punti" },
    { chiave: "slice-2", titolo: "Slice 3", regola: ESTENSIONI_SLICE, cosa: "DXF di punti" },
    { chiave: "nuvola", titolo: "Nuvola campionata", regola: ESTENSIONI_NUVOLA, cosa: "LAS non compresso" }
  ];
  var scelte = {};
  var postoAttivo = null;   // posto per cui e' aperto il navigatore del progetto
  var inCorso = false;      // elaborazione in corso
  var risultato = null;     // { nome, dxf (Uint8Array), riepilogo }

  // Numero massimo di punti della nuvola campionata. Nel browser ogni punto occupa 12 byte (tre coordinate),
  // quindi il limite dipende dalla memoria del computer: navigator.deviceMemory la da' in GB (al massimo 8,
  // solo in Chrome ed Edge). E' una stima prudente: oltre il limite la nuvola viene diradata mentre si legge.
  var BYTE_PER_PUNTO = 12;
  function massimoPunti() {
    var gb = Number(navigator.deviceMemory) || 0;
    if (gb >= 8) return 100e6;
    if (gb >= 4) return 40e6;
    if (gb > 0) return 15e6;
    return 40e6;                 // memoria non dichiarata dal browser: valore prudente
  }

  function milioni(n) {
    if (n >= 1e6) return (n / 1e6).toLocaleString("it-IT", { maximumFractionDigits: n >= 1e7 ? 0 : 1 }) + " milioni";
    return Math.round(n).toLocaleString("it-IT");
  }

  // Punti di un LAS del computer: si leggono dall'intestazione (i primi 375 byte), senza aprire tutto il file.
  function contaPuntiLas(file) {
    if (!file || !file.slice || !file.slice(0, 1).arrayBuffer) return Promise.resolve(null);
    return file.slice(0, 375).arrayBuffer().then(function (b) {
      if (b.byteLength < 227) return null;
      var v = new DataView(b);
      if (String.fromCharCode(v.getUint8(0), v.getUint8(1), v.getUint8(2), v.getUint8(3)) !== "LASF") return null;
      var punti = v.getUint32(107, true);
      if (v.getUint8(25) >= 4 && v.getUint16(94, true) >= 375 && b.byteLength >= 255) {
        var grande = Number(v.getBigUint64(247, true));
        if (grande > 0) punti = grande;
      }
      return punti > 0 ? punti : null;
    }).catch(function () { return null; });
  }

  // Riga sotto il posto della nuvola: massimo di punti e punti della nuvola scelta.
  function mostraLimiteNuvola() {
    var dove = el("limite-nuvola");
    if (!dove) return;
    var massimo = massimoPunti();
    var s = scelte.nuvola;
    var testo = "Massimo per questo computer: circa " + milioni(massimo) + " di punti (" + BYTE_PER_PUNTO +
      " byte per punto nella memoria del browser" + (navigator.deviceMemory ? "" : "; il browser non dichiara la memoria, il valore è prudente") +
      "). Entro questo limite una nuvola più fitta, per esempio a 1 cm, dà sezioni più dettagliate.";
    var troppi = false;
    if (s && s.punti) {
      troppi = s.punti > massimo;
      testo = "Questa nuvola: " + (s.punti_stimati ? "circa " : "") + milioni(s.punti) + " di punti" +
        (s.punti_stimati ? " (stima dalla dimensione del file)" : "") + ". " +
        (troppi ? "Supera il massimo: verrà diradata da sola mentre viene letta, tenendo un punto ogni " +
          Math.pow(2, Math.ceil(Math.log(s.punti / massimo) / Math.LN2)) + ". " : "") + testo;
    }
    dove.textContent = testo;
    dove.className = troppi ? "nota avviso" : "nota";
  }

  function mostraScelta(posto) {
    var s = scelte[posto.chiave];
    el("nome-" + posto.chiave).textContent = s
      ? s.nome + (s.byte ? " (" + dimensione(s.byte) + ")" : "") + (s.file ? ", dal computer" : ", dal progetto")
      : "nessun file scelto";
    el("nome-" + posto.chiave).className = s ? "scelto" : "nota";
    el("togli-" + posto.chiave).hidden = !s;
    if (posto.chiave === "nuvola") {
      if (s && !s.punti) {
        if (s.file) {
          contaPuntiLas(s.file).then(function (n) {
            if (n && scelte.nuvola === s) { s.punti = n; mostraLimiteNuvola(); }
          });
        } else if (s.byte) {             // file del progetto: in media 33 byte per punto nei LAS di RealWorks
          s.punti = Math.round(s.byte / 33);
          s.punti_stimati = true;
        }
      }
      mostraLimiteNuvola();
    }
    abilitaAzioni();
  }

  function abilitaAzioni() {
    var quante = POSTI.slice(0, 3).filter(function (p) { return !!scelte[p.chiave]; }).length;
    // Si parte con le tre slice (con o senza nuvola), oppure con la sola nuvola: le sezioni si ricavano da quella.
    var soloNuvola = quante === 0 && !!scelte.nuvola;
    var pronte = quante === 3 || soloNuvola;
    el("avvia").disabled = inCorso || !pronte;
    el("scarica").disabled = inCorso || !risultato;
    el("salva").disabled = inCorso || !risultato;
    el("senza-nuvola").hidden = quante !== 3 || !!scelte.nuvola;
    el("solo-nuvola").hidden = !soloNuvola;
  }

  function scegliDalComputer(posto, file) {
    if (!file) return;
    if (!posto.regola.test(file.name)) {
      esito(posto.titolo + ": serve un file " + posto.cosa + ". " + file.name + " non lo è.", "errore");
      return;
    }
    esito("");
    scelte[posto.chiave] = { nome: file.name, byte: file.size, file: file };
    mostraScelta(posto);
  }

  // =====================================================================
  // 4. COLLEGAMENTO A TRIMBLE CONNECT
  // =====================================================================

  var WORKSPACE_API = "https://components.connect.trimble.com/trimble-connect-workspace-api/index.js";

  // Stato del collegamento: usato solo quando la pagina gira dentro Trimble Connect.
  var connect = {
    api: null,       // Workspace API
    progetto: null,  // progetto corrente: { id, name, location }
    token: null,     // token dell'utente, dato da Connect dopo il suo consenso
    attesa: null,    // richiesta di token in corso
    avviso: null,    // funzione che mostra i messaggi sull'autorizzazione
    servizio: null   // API dei file del progetto: { base, rootId }
  };

  function caricaScript(url) {
    return new Promise(function (ok, errore) {
      var s = document.createElement("script");
      s.src = url;
      s.onload = ok;
      s.onerror = function () { errore(new Error("Script non caricato: " + url)); };
      document.head.appendChild(s);
    });
  }

  function leggiProgetto(API) {
    // getProject e' il metodo attuale; getCurrentProject quello delle versioni precedenti.
    try {
      return API.project.getProject().catch(function () { return API.project.getCurrentProject(); });
    } catch (e) {
      return API.project.getCurrentProject();
    }
  }

  function collegaTrimbleConnect() {
    // Pagina aperta da sola, fuori da Trimble Connect: niente da collegare.
    if (window.parent === window) return Promise.resolve();

    var stato = el("stato-connect");
    return caricaScript(WORKSPACE_API)
      .then(function () {
        return window.TrimbleConnectWorkspace.connect(window.parent, function (evento, dati) {
          // Connect manda il token dopo il consenso dell'utente e a ogni rinnovo.
          if (evento === "extension.accessToken") riceviToken(dati && dati.data);
        }, 30000);
      })
      .then(function (API) {
        connect.api = API;
        // Voce nel menu di navigazione del progetto
        return API.ui.setMenu({
          title: "Vettorializzazione",
          icon: new URL("icon.svg", window.location.href).href,
          command: "vettorializzazione"
        }).then(function () { return leggiProgetto(API); });
      })
      .then(function (progetto) {
        connect.progetto = progetto || {};
        stato.textContent = "Collegato a Trimble Connect" +
          (connect.progetto.name ? ", progetto " + connect.progetto.name + "." : ".");
        stato.hidden = false;
        // Da qui si possono usare i file del progetto: scelta delle slice e salvataggio del DXF.
        if (connect.progetto.id) alCollegamento();
      })
      .catch(function (errore) {
        // L'elaborazione non dipende dal collegamento.
        stato.textContent = "Collegamento a Trimble Connect non riuscito: puoi comunque usare file scelti dal computer.";
        stato.hidden = false;
        console.error(errore);
      });
  }

  // ----- Token dell'utente -----

  function riceviToken(valore) {
    if (!valore || valore === "pending") return;
    var attesa = connect.attesa;
    if (valore === "denied") {
      connect.token = null;
      if (attesa) { connect.attesa = null; attesa.rifiuta(new Error("CONSENSO_NEGATO")); }
      return;
    }
    connect.token = valore;
    if (attesa) {
      connect.attesa = null;
      avvisa("Collegamento ai file del progetto…");
      attesa.risolvi(valore);
    }
  }

  function avvisa(testo) { if (connect.avviso) connect.avviso(testo); }

  var MESSAGGIO_AUTORIZZAZIONE = "Trimble Connect deve autorizzare l'estensione ad accedere ai file del progetto. " +
    "Se si apre una finestra di accesso Trimble, completala. " +
    "Se non compare nulla, consenti i popup per web.connect.trimble.com e premi di nuovo il pulsante.";

  // Chiede a Connect il token dell'utente. La prima volta Connect apre una finestra
  // di Trimble ID per autorizzare l'estensione: il token arriva dopo la conferma,
  // come risposta alla richiesta oppure con l'evento "extension.accessToken".
  // Con nuovoTentativo la richiesta viene ripetuta anche se una e' gia' in attesa,
  // cosi' Connect puo' riaprire la finestra dopo un nuovo clic dell'utente.
  // avviso e' la funzione che mostra i messaggi sull'autorizzazione nel punto
  // della pagina da cui parte la richiesta.
  function chiediToken(nuovoTentativo, avviso) {
    if (avviso) connect.avviso = avviso;
    if (connect.token) return Promise.resolve(connect.token);

    var attesa = connect.attesa;
    var nuova = !attesa;
    if (nuova) {
      attesa = {};
      attesa.promessa = new Promise(function (ok, no) { attesa.risolvi = ok; attesa.rifiuta = no; });
      connect.attesa = attesa;
    }

    if (nuova || nuovoTentativo) {
      avvisa(MESSAGGIO_AUTORIZZAZIONE);
      connect.api.extension.requestPermission("accesstoken").then(riceviToken, function (errore) {
        if (connect.attesa === attesa) {
          connect.attesa = null;
          attesa.rifiuta(errore);
        }
      });
    }
    return attesa.promessa;
  }

  // =====================================================================
  // 5. FILE DEL PROGETTO (API di Trimble Connect)
  // =====================================================================

  // Elenco pubblico delle regioni di Trimble Connect, con gli indirizzi delle API.
  var REGIONI_URL = "https://us-east.api.trimble.com/connect/v2/regions";
  // Usato solo se l'elenco qui sopra non risponde.
  var REGIONI_NOTE = [
    { location: "northAmerica", "connect-api": "https://us-east.api.trimble.com/connect", "tc-api": "https://app.connect.trimble.com/tc/api/2.0/" },
    { location: "europe", "connect-api": "https://eu.api.trimble.com/connect", "tc-api": "https://app21.connect.trimble.com/tc/api/2.0/" },
    { location: "asia", "connect-api": "https://ap-sg.api.trimble.com/connect", "tc-api": "https://app31.connect.trimble.com/tc/api/2.0/" },
    { location: "australia", "connect-api": "https://ap-au.api.trimble.com/connect", "tc-api": "https://app32.connect.trimble.com/tc/api/2.0/" },
    { location: "unitedKingdom", "connect-api": "https://eu-gb.api.trimble.com/connect", "tc-api": "https://app22.connect.trimble.com/tc/api/2.0/" }
  ];

  function erroreApi(stato, url) {
    var e = new Error("HTTP " + stato);
    e.stato = stato;
    try { e.host = new URL(url).host; } catch (x) { e.host = ""; }
    return e;
  }

  // Chiamata alle API con il token dell'utente. Se il token e' scaduto (401)
  // ne chiede uno nuovo a Connect e riprova una volta.
  // opzioni: { metodo, json (corpo della richiesta), senzaRiprova }
  function chiamaApi(url, opzioni) {
    var o = opzioni || {};
    return chiediToken()
      .then(function (token) {
        var richiesta = { method: o.metodo || "GET", headers: { Authorization: "Bearer " + token } };
        if (o.json) {
          richiesta.headers["Content-Type"] = "application/json";
          richiesta.body = JSON.stringify(o.json);
        }
        return fetch(url, richiesta);
      })
      .then(function (risposta) {
        if (risposta.status === 401 && !o.senzaRiprova) {
          connect.token = null;
          return chiamaApi(url, { metodo: o.metodo, json: o.json, senzaRiprova: true });
        }
        if (!risposta.ok) throw erroreApi(risposta.status, url);
        return risposta.status === 204 ? null : risposta.json();
      });
  }

  function senzaBarraFinale(indirizzo) { return String(indirizzo).replace(/\/+$/, ""); }

  // Indirizzi delle API da provare, a partire dalla regione del progetto.
  // Per ogni regione: prima le API attuali (v2), poi quelle precedenti (2.0).
  function indirizziApi(regioni, regioneProgetto) {
    var cercata = String(regioneProgetto || "").toLowerCase();
    var prima = [];
    var dopo = [];
    regioni.forEach(function (r) {
      var lista = String(r.location || "").toLowerCase() === cercata ? prima : dopo;
      if (r["connect-api"]) lista.push(senzaBarraFinale(r["connect-api"]) + "/v2");
      if (r["tc-api"]) lista.push(senzaBarraFinale(r["tc-api"]));
    });
    return prima.concat(dopo);
  }

  // Trova l'indirizzo delle API che risponde per questo progetto e la sua cartella principale.
  function trovaServizio() {
    if (connect.servizio) return Promise.resolve(connect.servizio);

    return fetch(REGIONI_URL)
      .then(function (r) { return r.ok ? r.json() : REGIONI_NOTE; })
      .catch(function () { return REGIONI_NOTE; })
      .then(function (regioni) {
        if (!Array.isArray(regioni) || !regioni.length) regioni = REGIONI_NOTE;
        var indirizzi = indirizziApi(regioni, connect.progetto.location);
        var primoErrore = null;

        function prova(i) {
          if (i >= indirizzi.length) throw primoErrore || new Error("Nessun servizio disponibile");
          return chiamaApi(indirizzi[i] + "/projects/" + encodeURIComponent(connect.progetto.id), { senzaRiprova: true })
            .then(function (progetto) {
              if (!progetto || !progetto.rootId) throw new Error("Progetto senza cartella principale");
              connect.servizio = { base: indirizzi[i], rootId: progetto.rootId };
              // In fondo alla pagina: utile per capire quali API sta usando l'estensione.
              el("versione").textContent += " · API dei file: " + indirizzi[i].replace(/^https?:\/\//, "");
              return connect.servizio;
            })
            .catch(function (e) {
              if (e && e.message === "CONSENSO_NEGATO") throw e;
              if (!primoErrore) primoErrore = e;
              return prova(i + 1);
            });
        }
        return prova(0);
      });
  }

  // Contenuto di una cartella: cartelle e file, tutte le pagine.
  function elencoCartella(idCartella) {
    var base = connect.servizio.base;
    var url = base + "/folders/" + encodeURIComponent(idCartella) + "/items" +
      (/\/v2$/.test(base) ? "?pageSize=500" : "");
    var voci = [];

    function pagina(indirizzo, numero) {
      return chiamaApi(indirizzo).then(function (dati) {
        // API v2: { items: [...], links: { next: { href } } }. API 2.0: [...]
        voci = voci.concat(Array.isArray(dati) ? dati : (dati && dati.items) || []);
        var prossima = dati && dati.links && dati.links.next && dati.links.next.href;
        if (prossima && numero < 20) return pagina(new URL(prossima, indirizzo).href, numero + 1);
        return voci;
      });
    }
    return pagina(url, 1);
  }

  // Indirizzo temporaneo da cui scaricare un file del progetto (va chiamato senza token).
  function indirizzoScarico(idFile) {
    return chiamaApi(connect.servizio.base + "/files/fs/" + encodeURIComponent(idFile) + "/downloadurl")
      .then(function (d) {
        if (!d || !d.url) throw new Error("Indirizzo di download mancante");
        return d.url;
      });
  }

  // ----- Salvataggio di un file nel progetto -----

  var CONTROLLI_CARICAMENTO = 20;  // quante volte chiedere a Connect se ha salvato il file
  var PAUSA_CARICAMENTO = 1500;    // millisecondi tra un controllo e l'altro

  function pausa(ms) { return new Promise(function (ok) { setTimeout(ok, ms); }); }

  // Indirizzo a cui inviare il file. Tra i contenuti indicati da Connect,
  // quello senza formato e' il file vero e proprio.
  function indirizzoCaricamento(avvio) {
    var contenuti = (avvio && avvio.contents) || [];
    for (var i = 0; i < contenuti.length; i++) {
      if (!contenuti[i].format && contenuti[i].url) return contenuti[i].url;
    }
    return "";
  }

  // Salva un file in una cartella del progetto. Se nella cartella c'e' gia' un file
  // con lo stesso nome, Connect ne aggiunge una nuova versione.
  // Risultato: { completato, nuovaVersione } (vedi attendiCaricamento).
  function caricaFile(idCartella, nome, contenuto) {   // contenuto: Uint8Array
    var avvia = connect.servizio.base + "/files/fs/upload?parentId=" + encodeURIComponent(idCartella) +
      "&parentType=FOLDER";

    return chiamaApi(avvia, { metodo: "POST", json: { name: nome } }).then(function (avvio) {
      var indirizzo = indirizzoCaricamento(avvio);
      if (!avvio || !avvio.uploadId || !indirizzo) throw new Error("Indirizzo di caricamento mancante");
      // Indirizzo temporaneo gia' autorizzato: va chiamato senza token e senza altre intestazioni.
      return fetch(indirizzo, { method: "PUT", body: contenuto })
        .catch(function () { throw new Error("CARICAMENTO_BLOCCATO"); })
        .then(function (risposta) {
          if (!risposta.ok) throw erroreApi(risposta.status, indirizzo);
          // Per un nome gia' presente Connect indica subito il file a cui aggiunge la versione.
          return attendiCaricamento(avvio.uploadId, !!avvio.fileId);
        });
    });
  }

  // Aspetta che Connect confermi il salvataggio del file inviato.
  // completato resta false se la conferma non arriva in tempo: il file e' stato
  // inviato, ma Connect lo sta ancora elaborando.
  function attendiCaricamento(idCaricamento, esisteva) {
    var url = connect.servizio.base + "/files/fs/upload?uploadId=" + encodeURIComponent(idCaricamento);
    var nonLetti = 0;

    function controlla(numero) {
      return chiamaApi(url)
        .catch(function () { nonLetti++; return null; })
        .then(function (d) {
          var stato = String((d && d.status) || "").toUpperCase();
          if (stato === "DONE") return { completato: true, nuovaVersione: esisteva || d.revision > 1 };
          if (stato === "ERROR" || stato === "EXPIRED") {
            var e = new Error("CARICAMENTO_FALLITO");
            e.motivo = d.errorReason || "";
            throw e;
          }
          if (numero >= CONTROLLI_CARICAMENTO || nonLetti >= 3) return { completato: false, nuovaVersione: esisteva };
          return pausa(PAUSA_CARICAMENTO).then(function () { return controlla(numero + 1); });
        });
    }
    return controlla(1);
  }

  // ----- Navigatore delle cartelle -----

  // scrittura: true se l'errore riguarda il salvataggio di un file.
  function messaggioErrore(e, scrittura) {
    if (e && e.message === "CONSENSO_NEGATO") {
      return "Permesso negato. Per riattivarlo apri le impostazioni dell'estensione in Trimble Connect e consenti l'accesso.";
    }
    if (e && e.message === "DOWNLOAD_BLOCCATO") return "Il browser ha bloccato lo scaricamento del file.";
    if (e && e.message === "CARICAMENTO_BLOCCATO") return "Il browser ha bloccato l'invio del file.";
    if (e && e.message === "CARICAMENTO_FALLITO") {
      return "Trimble Connect non ha accettato il file" + (e.motivo ? " (" + e.motivo + ")" : "") + ".";
    }
    var dove = e && e.host ? " (" + e.host + ")" : "";
    if (e && e.stato === 403) {
      return (scrittura ? "Non hai i permessi per salvare in questa cartella" : "Non hai i permessi per leggere questo contenuto") + dove + ".";
    }
    if (e && e.stato === 404) return (scrittura ? "Cartella non trovata" : "Contenuto non trovato") + dove + ".";
    if (e && e.stato) return "Trimble Connect ha risposto con l'errore " + e.stato + dove + ".";
    return "Non riesco a contattare Trimble Connect. Riprova tra poco.";
  }

  function dimensione(byte) {
    if (!(byte >= 0)) return "";
    if (byte < 1024) return byte + " B";
    if (byte < 1024 * 1024) return (byte / 1024).toFixed(0) + " kB";
    return (byte / 1024 / 1024).toFixed(1) + " MB";
  }

  function eCartella(voce) { return String(voce.type || "").toUpperCase() === "FOLDER"; }

  function perNome(a, b) {
    return String(a.name || "").localeCompare(String(b.name || ""), undefined, { numeric: true, sensitivity: "base" });
  }

  function nomeProgetto() { return connect.progetto.name || "Progetto"; }

  function nomePercorso(percorso) {
    return percorso.map(function (cartella) { return cartella.nome; }).join(" / ");
  }

  /*
   * Crea un navigatore delle cartelle del progetto. La pagina ne ha due:
   * uno per scegliere il file di partenza, uno per la cartella in cui salvare il DXF.
   *
   * c:
   *   pannello, percorso, stato, elenco   elementi della pagina
   *   vuoto(voci)          messaggio quando non c'e' niente da elencare
   *   mostraFile(voce)     dice se un file va elencato; senza, si vedono solo le cartelle
   *   alFile(voce)         chiamata alla scelta di un file
   *   alPercorso(percorso) chiamata quando cambia la cartella corrente
   *
   * percorso: cartelle dalla principale a quella corrente, ognuna { id, nome }.
   */
  function creaNavigatore(c) {
    var n = { percorso: [], voci: [], richiesta: 0, apertura: null };

    n.stato = function (testo, errore) {
      c.stato.textContent = testo || "";
      c.stato.className = "nav-stato " + (errore ? "errore" : "nota");
    };

    function disegnaPercorso() {
      c.percorso.textContent = "";
      n.percorso.forEach(function (cartella, i) {
        if (i) c.percorso.appendChild(document.createTextNode(" / "));
        if (i === n.percorso.length - 1) {
          var corrente = document.createElement("strong");
          corrente.textContent = cartella.nome;
          c.percorso.appendChild(corrente);
        } else {
          var b = document.createElement("button");
          b.type = "button";
          b.className = "collegamento";
          b.textContent = cartella.nome;
          b.addEventListener("click", function () {
            n.percorso = n.percorso.slice(0, i + 1);
            n.carica();
          });
          c.percorso.appendChild(b);
        }
      });
      if (c.alPercorso) c.alPercorso(n.percorso);
    }

    n.disegna = function () {
      var cartelle = n.voci.filter(eCartella).sort(perNome);
      var file = c.mostraFile
        ? n.voci.filter(function (v) { return !eCartella(v) && c.mostraFile(v); }).sort(perNome)
        : [];

      c.elenco.textContent = "";
      cartelle.concat(file).forEach(function (voce) {
        var cartella = eCartella(voce);
        var li = document.createElement("li");
        var b = document.createElement("button");
        b.type = "button";
        b.className = "voce " + (cartella ? "cartella" : "documento");
        var nome = document.createElement("span");
        nome.className = "voce-nome";
        nome.textContent = voce.name || "(senza nome)";
        b.appendChild(nome);
        if (!cartella) {
          var info = document.createElement("span");
          info.className = "voce-info";
          info.textContent = dimensione(voce.size);
          b.appendChild(info);
        }
        b.setAttribute("aria-label", (cartella ? "Cartella " : "File ") + (voce.name || ""));
        b.addEventListener("click", function () {
          if (cartella) {
            n.percorso.push({ id: voce.id, nome: voce.name || "" });
            n.carica();
          } else {
            c.alFile(voce);
          }
        });
        li.appendChild(b);
        c.elenco.appendChild(li);
      });

      n.stato(cartelle.length || file.length ? "" : c.vuoto(n.voci));
    };

    // Carica e mostra il contenuto della cartella corrente.
    n.carica = function () {
      var corrente = n.percorso[n.percorso.length - 1];
      var richiesta = ++n.richiesta; // le risposte di richieste superate vengono ignorate
      n.voci = [];
      c.elenco.textContent = "";
      disegnaPercorso();
      n.stato("Caricamento…");

      return elencoCartella(corrente.id)
        .then(function (voci) {
          if (richiesta !== n.richiesta) return;
          n.voci = voci;
          n.disegna();
        })
        .catch(function (e) {
          if (richiesta !== n.richiesta) return;
          console.error(e);
          n.stato(messaggioErrore(e), true);
        });
    };

    // Apre il navigatore. Con percorsoIniziale parte da quella cartella (dalla
    // principale se e' vuoto); senza, riprende dalla cartella in cui era rimasto.
    n.apri = function (percorsoIniziale) {
      c.pannello.hidden = false;
      if (percorsoIniziale !== undefined) {
        n.percorso = (percorsoIniziale || []).slice();
        n.voci = [];
        c.elenco.textContent = "";
        disegnaPercorso();
      }
      n.stato("Collegamento ai file del progetto…");

      // La richiesta del token parte subito, durante il clic: cosi' il browser
      // permette a Connect di aprire la finestra di autorizzazione.
      chiediToken(true, n.stato).catch(function () {});

      // Un'apertura gia' in corso prosegue da sola quando arriva il token.
      if (n.apertura) return n.apertura;

      n.apertura = trovaServizio()
        .then(function (servizio) {
          if (!n.percorso.length) n.percorso = [{ id: servizio.rootId, nome: nomeProgetto() }];
          return n.carica();
        })
        .catch(function (e) {
          console.error(e);
          n.stato(messaggioErrore(e), true);
        })
        .then(function () { n.apertura = null; });
      return n.apertura;
    };

    n.chiudi = function () {
      n.richiesta++;
      c.pannello.hidden = true;
    };

    return n;
  }

  // =====================================================================
  // 6. SCELTA DEI FILE DAL PROGETTO E CARTELLA DI DESTINAZIONE
  // =====================================================================

  var ultimaCartella = null;   // di solito i quattro file stanno nella stessa cartella

  var origine = creaNavigatore({
    pannello: el("navigatore"),
    percorso: el("nav-percorso"),
    stato: el("nav-stato"),
    elenco: el("nav-elenco"),
    mostraFile: function (voce) {
      return el("nav-tutti").checked || (!!postoAttivo && postoAttivo.regola.test(voce.name || ""));
    },
    alFile: scegliDalProgetto,
    vuoto: function (voci) {
      return voci.length
        ? "Nessun file adatto in questa cartella. Spunta \"Mostra tutti i file\" per vedere gli altri."
        : "Questa cartella è vuota.";
    }
  });

  function titoloNavigatore() {
    el("nav-titolo").textContent = postoAttivo
      ? "Scegli il file per: " + postoAttivo.titolo + " (" + postoAttivo.cosa + ")"
      : "";
  }

  function apriNavigatore(posto) {
    postoAttivo = posto;
    titoloNavigatore();
    // Con una cartella gia' usata riparte da li'; altrimenti da dove era rimasto.
    var apertura = el("navigatore").hidden && ultimaCartella ? origine.apri(ultimaCartella) : origine.apri();
    Promise.resolve(apertura).then(function () { if (!el("navigatore").hidden) origine.disegna(); });
  }

  function scegliDalProgetto(voce) {
    var posto = postoAttivo;
    if (!posto) return;
    var nome = voce.name || "file";
    if (!posto.regola.test(nome)) {
      origine.stato(posto.titolo + ": serve un file " + posto.cosa + ". " + nome + " non lo è.", true);
      return;
    }
    var doppio = POSTI.some(function (p) { return p !== posto && scelte[p.chiave] && scelte[p.chiave].id === voce.id; });
    if (doppio) { origine.stato(nome + " è già stato scelto per un altro posto.", true); return; }

    var cartella = origine.percorso.slice();
    scelte[posto.chiave] = { nome: nome, byte: voce.size, id: voce.id, cartella: cartella };
    ultimaCartella = cartella;
    esito("");
    mostraScelta(posto);
    // Salvo altra scelta, il DXF va nella cartella delle slice.
    if (!destinazione.scelta) { destinazione.percorso = cartella; mostraDestinazione(); }

    // Passa al primo posto ancora vuoto: i quattro file si scelgono uno dopo l'altro.
    var prossimo = POSTI.filter(function (p) { return !scelte[p.chiave]; })[0];
    if (prossimo) {
      postoAttivo = prossimo;
      titoloNavigatore();
      origine.disegna();
      origine.stato("Scelto " + nome + ". Ora scegli: " + prossimo.titolo + ".");
    } else {
      postoAttivo = null;
      origine.chiudi();
    }
  }

  // Cartella in cui salvare il DXF. percorso: come nel navigatore; null indica la
  // cartella principale del progetto. scelta: true se l'ha indicata l'utente.
  var destinazione = { percorso: null, scelta: false };

  var arrivo = creaNavigatore({
    pannello: el("dest-navigatore"),
    percorso: el("dest-percorso"),
    stato: el("dest-stato"),
    elenco: el("dest-elenco"),
    vuoto: function () { return "Nessuna sottocartella."; },
    alPercorso: function (percorso) { el("dest-scegli").disabled = !percorso.length; }
  });

  function mostraDestinazione() {
    el("dest-nome").textContent = destinazione.percorso ? nomePercorso(destinazione.percorso) : nomeProgetto();
  }

  function usaCartella() {
    if (!arrivo.percorso.length) return;
    destinazione.percorso = arrivo.percorso.slice();
    destinazione.scelta = true;
    arrivo.chiudi();
    mostraDestinazione();
  }

  // Chiamata quando la pagina e' collegata a un progetto di Trimble Connect.
  function alCollegamento() {
    Array.prototype.forEach.call(document.querySelectorAll(".solo-progetto"), function (e) { e.hidden = false; });
    mostraDestinazione();
    abilitaAzioni();
  }

  // =====================================================================
  // 7. ELABORAZIONE (worker con Pyodide)
  // =====================================================================

  var lavoratore = null;
  var sorgentiInCorso = [];

  function stato(testo) { el("stato").textContent = testo || ""; }

  function barra(frazione) {
    var b = el("barra");
    if (frazione === null || frazione === undefined || !(frazione >= 0)) b.removeAttribute("value");
    else b.value = Math.min(1, frazione);
  }

  function registro(testo) {
    var r = el("registro");
    r.textContent += testo + "\n";
    r.scrollTop = r.scrollHeight;
  }

  function nomeDxf() {
    var n = (el("nome-dxf").value || "").trim().replace(/[\\/:*?"<>|]/g, "_") || "Pianta_vettorializzata";
    return /\.dxf$/i.test(n) ? n : n + ".dxf";
  }

  function fine(testo, tipo) {
    inCorso = false;
    el("avanzamento").hidden = true;
    el("ferma").hidden = true;
    abilitaAzioni();
    esito(testo, tipo);
  }

  function ferma() {
    if (lavoratore) { lavoratore.terminate(); lavoratore = null; }
    fine("Elaborazione fermata.", "errore");
  }

  function messaggioLavoratore(ev) {
    var m = ev.data || {};
    if (m.tipo === "stato") { stato(m.testo); registro(m.testo); barra(null); }
    else if (m.tipo === "avanzamento") { barra(m.frazione); }
    else if (m.tipo === "log") { registro(m.testo); }
    else if (m.tipo === "serve_url") {
      // Il worker chiede l'indirizzo temporaneo di un file del progetto poco prima di scaricarlo.
      var s = sorgentiInCorso[m.indice];
      indirizzoScarico(s.id)
        .then(function (url) { lavoratore.postMessage({ tipo: "url", indice: m.indice, url: url }); })
        .catch(function (e) {
          console.error(e);
          if (lavoratore) lavoratore.postMessage({ tipo: "url", indice: m.indice, errore: "Non riesco a leggere " + s.nome + ". " + messaggioErrore(e) });
        });
    }
    else if (m.tipo === "errore") {
      registro("ERRORE: " + (m.dettaglio || m.messaggio));
      fine(m.messaggio, "errore");
    }
    else if (m.tipo === "finito") {
      var riepilogo = {};
      try { riepilogo = JSON.parse(m.riepilogo); } catch (e) { /* resta vuoto */ }
      risultato = { nome: nomeDxf(), dxf: new Uint8Array(m.dxf), riepilogo: riepilogo };
      mostraRiepilogo(riepilogo);
      fine("Pianta creata: " + risultato.nome + " (" + dimensione(risultato.dxf.length) + ").");
      if (connect.progetto && connect.progetto.id && el("salva-auto").checked) salvaNelProgetto();
    }
  }

  function creaLavoratore() {
    var w = new Worker("worker.js?v=" + VERSIONE);
    w.onmessage = messaggioLavoratore;
    w.onerror = function (e) {
      console.error(e);
      lavoratore = null;
      fine("Il calcolo si è interrotto: " + (e.message || "errore nel worker") + ".", "errore");
    };
    return w;
  }

  function avvia() {
    if (inCorso) return;
    var parametri;
    try { parametri = leggiQuestionario(); } catch (e) { esito(e.message, "errore"); return; }
    ricordaQuestionario();

    var sorgenti = POSTI.map(function (p) { return scelte[p.chiave] || null; });
    var daProgetto = sorgenti.some(function (s) { return s && s.id; });
    var salvare = !!(connect.progetto && connect.progetto.id && el("salva-auto").checked);
    // Come nel navigatore, la richiesta del token parte durante il clic.
    if (connect.api && (daProgetto || salvare)) {
      chiediToken(true, function (t) { esito(t, "attesa"); }).catch(function () {});
    }

    inCorso = true;
    risultato = null;
    sorgentiInCorso = sorgenti;
    el("riepilogo").hidden = true;
    el("registro").textContent = "";
    el("avanzamento").hidden = false;
    el("ferma").hidden = false;
    abilitaAzioni();
    esito("");
    stato("Preparazione…");
    barra(null);

    (daProgetto ? trovaServizio() : Promise.resolve())
      .then(function () {
        if (!inCorso) return;
        if (!lavoratore) lavoratore = creaLavoratore();
        lavoratore.postMessage({
          tipo: "avvia",
          versione: VERSIONE,
          parametri: parametri,
          massimo_punti: massimoPunti(),
          // Al worker vanno i file del computer cosi' come sono; per quelli del progetto solo nome e dimensione:
          // l'indirizzo temporaneo lo chiede lui al momento di scaricare.
          sorgenti: sorgenti.map(function (s) {
            return s ? { nome: s.nome, byte: s.byte || 0, file: s.file || null } : null;
          })
        });
      })
      .catch(function (e) {
        console.error(e);
        fine("Non riesco ad avviare l'elaborazione. " + messaggioErrore(e), "errore");
      });
  }

  // ----- Riepilogo del risultato -----

  function conta(valori, unita) {
    var gruppi = {};
    valori.forEach(function (v) { var k = (v * 100).toFixed(0); gruppi[k] = (gruppi[k] || 0) + 1; });
    return Object.keys(gruppi).sort(function (a, b) { return a - b; })
      .map(function (k) { return gruppi[k] + " da " + k + " " + unita; }).join(", ") || "nessuno";
  }

  function mostraRiepilogo(r) {
    var corpo = el("riepilogo-corpo");
    corpo.textContent = "";
    function riga(nome, valore) {
      var tr = document.createElement("tr");
      var a = document.createElement("th"); a.textContent = nome; a.scope = "row";
      var b = document.createElement("td"); b.textContent = valore;
      tr.appendChild(a); tr.appendChild(b); corpo.appendChild(tr);
    }
    var l = r.layer || {};
    var ap = r.aperture || [];
    riga("Versione dell'algoritmo", r.versione || "");
    var h = r.altezze;
    function metri(v) { return Number(v).toFixed(2).replace(".", ",") + " m"; }
    if (r.dalla_nuvola && h) {
      var trovate = ["pavimento a quota " + metri(h.pavimento)];
      if (h.soffitto !== null && h.soffitto !== undefined) {
        trovate.push(h.soffitto_max - h.soffitto_min >= 0.15
          ? "soffitti fra " + metri(h.soffitto_min) + " e " + metri(h.soffitto_max) + " dal pavimento"
          : "soffitti a " + metri(h.soffitto) + " dal pavimento");
      }
      var porte = (h.architravi || []).filter(function (z) { return z >= 1.8 && z <= 2.6; });
      trovate.push(porte.length ? "architravi delle porte a " + metri(porte[0]) : "architravi delle porte non riconosciuti");
      trovate.push((h.davanzali || []).length ? "davanzali a " + metri(h.davanzali[0]) : "davanzali non riconosciuti");
      riga("Altezze trovate nella nuvola", trovate.join("; "));
      var nomi = ["bassa", "media", "alta"];
      riga("Sezioni tagliate dalla nuvola (spesse " + Math.round(h.spessore * 100) + " cm)",
        h.quote.map(function (q, i) { return nomi[i] + " a " + metri(q) + " dal pavimento: " + h.motivi[i]; }).join("; "));
    } else {
      riga("Quote delle slice", (r.quote || []).map(function (q) { return q.toFixed(2) + " m"; }).join(", "));
    }
    riga("Nuvola campionata", (r.con_volume ? "usata per togliere i falsi muri" : "non usata") +
      (r.punti_nuvola ? "; " + Number(r.punti_nuvola).toLocaleString("it-IT") + " punti" +
        (r.diradata > 1 ? " (diradata: un punto ogni " + r.diradata + ")" : "") : ""));
    riga("Modo di calcolo", r.regolare ? "edificio regolare: muri ricostruiti dagli spessori del questionario"
      : "percorso normale" + (el("q-regolare").checked ? " (per l'edificio regolare servono tre slice, la nuvola campionata e gli spessori)" : ""));
    riga("Layer MURI", (l.MURI || 0) + " polilinee; spessori: " + conta(r.spessori || [], "cm"));
    riga("Layer FINESTRE", conta(ap.filter(function (a) { return a.tipo === "finestra"; }).map(function (a) { return a.larghezza; }), "cm"));
    riga("Layer PORTE", conta(ap.filter(function (a) { return a.tipo === "porta"; }).map(function (a) { return a.larghezza; }), "cm"));
    riga("Layer RISEGHE", (l.RISEGHE || 0) + " rettangoli da controllare");
    riga("Layer MURI_SENZA_PUNTI", (l.MURI_SENZA_PUNTI || 0) + " rettangoli: muri ricreati senza punti sotto");
    riga("Layer MURI_FUORI_NUVOLA", (l.MURI_FUORI_NUVOLA || 0) + " rettangoli: muri che si discostano dalla nuvola");
    el("riepilogo").hidden = false;
  }

  // ----- Uscita: scaricare il DXF o salvarlo nel progetto -----

  function scarica() {
    if (!risultato) return;
    var url = URL.createObjectURL(new Blob([risultato.dxf], { type: "application/dxf" }));
    var a = document.createElement("a");
    a.href = url;
    a.download = risultato.nome;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  var salvataggio = null;  // salvataggio in corso

  function statoSalvataggio(testo) { esito(testo, "attesa"); }

  function salvaNelProgetto() {
    if (!risultato) return Promise.resolve();
    statoSalvataggio("Collegamento ai file del progetto…");
    chiediToken(true, statoSalvataggio).catch(function () {});
    if (salvataggio) return salvataggio;

    var nome = risultato.nome;
    var dati = risultato.dxf;
    salvataggio = trovaServizio()
      .then(function (servizio) {
        var percorso = destinazione.percorso || [{ id: servizio.rootId, nome: nomeProgetto() }];
        var dove = nomePercorso(percorso);
        statoSalvataggio("Salvataggio di " + nome + " in " + dove + "…");
        return caricaFile(percorso[percorso.length - 1].id, nome, dati).then(function (r) {
          if (!r.completato) {
            statoSalvataggio("Inviato " + nome + " in " + dove +
              ". Trimble Connect lo sta ancora elaborando: comparirà tra poco nella cartella.");
          } else if (r.nuovaVersione) {
            esito("Salvata una nuova versione di " + nome + " in " + dove + ".");
          } else {
            esito("Salvato " + nome + " in " + dove + ".");
          }
        });
      })
      .catch(function (e) {
        console.error(e);
        esito("Non riesco a salvare " + nome + ". " + messaggioErrore(e, true) + " Puoi comunque scaricarlo.", "errore");
      })
      .then(function () { salvataggio = null; });
    return salvataggio;
  }

  // =====================================================================
  // 8. AVVIO DELLA PAGINA
  // =====================================================================

  function creaQuestionario() {
    var gruppi = [
      ["Spessore dei muri (cm)", "muro", 6],
      ["Larghezza delle finestre (cm)", "finestra", 4],
      ["Larghezza delle porte, vano murario (cm)", "porta", 4]
    ];
    var dove = el("questionario");
    gruppi.forEach(function (g) {
      var campo = document.createElement("fieldset");
      var titolo = document.createElement("legend");
      titolo.textContent = g[0];
      campo.appendChild(titolo);
      var riga = document.createElement("div");
      riga.className = "riga";
      for (var i = 1; i <= g[2]; i++) {
        var etichetta = document.createElement("label");
        etichetta.appendChild(document.createTextNode(i + " "));
        var ingresso = document.createElement("input");
        ingresso.type = "text";
        ingresso.inputMode = "decimal";
        ingresso.id = "q-" + g[1] + "_" + i;
        ingresso.className = "numero";
        ingresso.autocomplete = "off";
        etichetta.appendChild(ingresso);
        riga.appendChild(etichetta);
      }
      campo.appendChild(riga);
      dove.appendChild(campo);
    });
  }

  function creaPosti() {
    var dove = el("posti");
    POSTI.forEach(function (posto) {
      var riga = document.createElement("div");
      riga.className = "posto";

      var titolo = document.createElement("strong");
      titolo.textContent = posto.titolo;
      var nome = document.createElement("span");
      nome.id = "nome-" + posto.chiave;
      nome.className = "nota";
      nome.textContent = "nessun file scelto";

      var azioni = document.createElement("span");
      azioni.className = "azioni-posto";

      var progetto = document.createElement("button");
      progetto.type = "button";
      progetto.className = "secondario solo-progetto";
      progetto.hidden = true;
      progetto.textContent = "Dal progetto";
      progetto.addEventListener("click", function () { apriNavigatore(posto); });

      var computer = document.createElement("label");
      computer.className = "finto-pulsante";
      computer.appendChild(document.createTextNode("Dal computer"));
      var ingresso = document.createElement("input");
      ingresso.type = "file";
      ingresso.accept = posto.chiave === "nuvola" ? ".las" : ".dxf";
      ingresso.hidden = true;
      ingresso.addEventListener("change", function (ev) {
        scegliDalComputer(posto, ev.target.files[0]);
        ev.target.value = "";
      });
      computer.appendChild(ingresso);

      var togli = document.createElement("button");
      togli.type = "button";
      togli.className = "collegamento";
      togli.id = "togli-" + posto.chiave;
      togli.hidden = true;
      togli.textContent = "Togli";
      togli.addEventListener("click", function () { delete scelte[posto.chiave]; mostraScelta(posto); });

      azioni.appendChild(progetto);
      azioni.appendChild(computer);
      azioni.appendChild(togli);
      riga.appendChild(titolo);
      riga.appendChild(nome);
      riga.appendChild(azioni);
      dove.appendChild(riga);
      if (posto.chiave === "nuvola") {       // accanto alla nuvola: quanti punti puo' avere al massimo
        var limite = document.createElement("p");
        limite.id = "limite-nuvola";
        limite.className = "nota";
        dove.appendChild(limite);
      }
    });
    mostraLimiteNuvola();
  }

  function avviaInterfaccia() {
    creaQuestionario();
    creaPosti();
    ripristinaQuestionario();
    el("versione").textContent = "Versione " + VERSIONE;
    el("avvia").addEventListener("click", avvia);
    el("ferma").addEventListener("click", ferma);
    el("scarica").addEventListener("click", scarica);
    el("salva").addEventListener("click", salvaNelProgetto);
    el("nav-chiudi").addEventListener("click", function () { postoAttivo = null; origine.chiudi(); });
    el("nav-tutti").addEventListener("change", origine.disegna);
    el("dest-cambia").addEventListener("click", function () { arrivo.apri(destinazione.percorso); });
    el("dest-chiudi").addEventListener("click", arrivo.chiudi);
    el("dest-scegli").addEventListener("click", usaCartella);
    abilitaAzioni();
  }

  avviaInterfaccia();
  collegaTrimbleConnect();
})();
