/*
 * Lettori a flusso per l'estensione "Vettorializzazione".
 * Leggono i file un pezzo alla volta, senza tenerli interi in memoria:
 *   - leggiDxfPunti: entita' POINT di un DXF testuale (le slice esportate da Trimble RealWorks)
 *   - leggiLas:      nuvola LAS non compressa, versioni 1.0-1.4
 * Funzionano nel browser (pagina o worker) e in Node.js, dove servono per le prove.
 */
(function (globale) {
  "use strict";

  function cresci(vettore, servono) {
    if (servono <= vettore.length) return vettore;
    var nuovo = new vettore.constructor(Math.max(servono, Math.floor(vettore.length * 1.6)));
    nuovo.set(vettore);
    return nuovo;
  }

  // Punti di un DXF: restituisce { xyz: Float64Array (x,y,z per punto), punti, byte }.
  // avanzamento(byteLetti) viene chiamata a ogni pezzo.
  async function leggiDxfPunti(flusso, avanzamento) {
    var lettore = flusso.getReader();
    var decodifica = new TextDecoder("latin1");
    // DXF recenti: ogni punto ha la sottoclasse AcDbPoint subito prima delle coordinate.
    var veloce = /AcDbPoint\s+10\s+(\S+)\s+20\s+(\S+)\s+30\s+(\S+)\s/g;
    // DXF R12: 0 / POINT / ... / 10 / x / 20 / y / 30 / z
    var generica = /\n[ \t]*0\r?\n[ \t]*POINT\r?\n(?:[ \t]*(?!10\r?\n)\d+\r?\n[^\r\n]*\r?\n){0,12}?[ \t]*10\r?\n[ \t]*(\S+)\r?\n[ \t]*20\r?\n[ \t]*(\S+)\r?\n(?:[ \t]*30\r?\n[ \t]*(\S+)\r?\n)?/g;
    var regola = null;
    var resto = "";
    var xyz = new Float64Array(3 * 262144);
    var n = 0;
    var byte = 0;
    for (;;) {
      var pezzo = await lettore.read();
      if (pezzo.value) byte += pezzo.value.length;
      var testo = resto + (pezzo.value ? decodifica.decode(pezzo.value, { stream: !pezzo.done }) : "");
      if (pezzo.done) testo += "\n";
      if (!regola && (testo.length > 2000000 || pezzo.done)) {
        regola = testo.indexOf("AcDbPoint") >= 0 ? veloce : generica;
      }
      if (!regola) { resto = testo; if (pezzo.done) break; continue; }
      regola.lastIndex = 0;
      var ultimo = 0;
      var m;
      while ((m = regola.exec(testo)) !== null) {
        xyz = cresci(xyz, 3 * n + 3);
        xyz[3 * n] = parseFloat(m[1]);
        xyz[3 * n + 1] = parseFloat(m[2]);
        xyz[3 * n + 2] = m[3] === undefined ? 0 : parseFloat(m[3]);
        n++;
        // la regola generica consuma l'a capo finale, che serve al punto successivo
        ultimo = regola === generica ? regola.lastIndex - 1 : regola.lastIndex;
        if (regola === generica) regola.lastIndex = ultimo;
      }
      resto = testo.slice(Math.max(ultimo, testo.length - 600));
      if (avanzamento) avanzamento(byte);
      if (pezzo.done) break;
    }
    return { xyz: xyz.subarray(0, 3 * n), punti: n, byte: byte };
  }

  function intestazioneLas(b) {
    var v = new DataView(b.buffer, b.byteOffset, b.byteLength);
    if (String.fromCharCode(b[0], b[1], b[2], b[3]) !== "LASF") throw new Error("Il file non e' un LAS");
    var formato = b[104];
    if (formato & 0xC0) throw new Error("LAS compresso (LAZ): esporta la nuvola in LAS non compresso");
    var h = {
      versione: b[24] + "." + b[25],
      dimensione: v.getUint16(94, true),
      inizio: v.getUint32(96, true),
      formato: formato,
      record: v.getUint16(105, true),
      punti: v.getUint32(107, true),
      scala: [v.getFloat64(131, true), v.getFloat64(139, true), v.getFloat64(147, true)],
      origine: [v.getFloat64(155, true), v.getFloat64(163, true), v.getFloat64(171, true)]
    };
    if (b[25] >= 4 && h.dimensione >= 375 && b.length >= 255) {
      var grande = Number(v.getBigUint64(247, true));
      if (grande > 0) h.punti = grande;
    }
    if (h.record < 20) throw new Error("LAS con record non valido");
    return h;
  }

  // Nuvola LAS, letta a pezzi: restituisce { pezzi: [Float32Array, ...], letti, tenuti, passo, intestazione }.
  // Ogni pezzo contiene x,y,z consecutivi di al massimo opzioni.blocco punti (2 milioni se manca): cosi' non serve
  // mai un unico vettore grande quanto tutta la nuvola.
  // limiti = { xmin, xmax, ymin, ymax } tiene solo i punti dentro il rettangolo (facoltativo).
  // opzioni.massimo = numero massimo di punti da tenere: quando viene raggiunto, i punti gia' tenuti vengono
  // dimezzati (uno si' e uno no) e da li' in poi se ne tiene uno ogni 2, poi ogni 4...: la nuvola resta diradata
  // in modo uniforme e la memoria non supera mai il limite. passo = ogni quanti punti ne e' stato tenuto uno.
  async function leggiLas(flusso, limiti, avanzamento, opzioni) {
    var opz = opzioni || {};
    var blocco = Math.max(2, 2 * Math.floor((opz.blocco || 2000000) / 2));
    var massimo = opz.massimo > 0 ? Math.max(blocco, Math.floor(opz.massimo)) : Infinity;
    var lettore = flusso.getReader();
    var testa = new Uint8Array(0);
    var h = null;
    var coda = null;        // inizio di un record spezzato tra due pezzi
    var pezzi = [];         // pezzi pieni
    var xyz = new Float32Array(3 * blocco);   // pezzo che si sta riempiendo
    var n = 0;              // punti nel pezzo che si sta riempiendo
    var tenuti = 0;
    var candidati = 0;      // punti dentro i limiti incontrati finora
    var passo = 1;
    var letti = 0;
    var byte = 0;
    var sx, sy, sz, ox, oy, oz, rec;
    var L = limiti || null;

    // Tiene un punto si' e uno no fra quelli gia' messi da parte (i pezzi pieni hanno un numero pari di punti).
    function dimezza() {
      var vecchi = pezzi.concat([xyz.subarray(0, 3 * n)]);
      var nuovi = [];
      var dest = new Float32Array(3 * blocco);
      var nd = 0;
      for (var i = 0; i < vecchi.length; i++) {
        var v = vecchi[i];
        for (var j = 0; j + 2 < v.length; j += 6) {
          dest[3 * nd] = v[j]; dest[3 * nd + 1] = v[j + 1]; dest[3 * nd + 2] = v[j + 2];
          nd++;
          if (nd === blocco) { nuovi.push(dest); dest = new Float32Array(3 * blocco); nd = 0; }
        }
        vecchi[i] = null;
        if (i < pezzi.length) pezzi[i] = null;
      }
      pezzi = nuovi;
      xyz = dest;
      n = nd;
      tenuti = pezzi.length * blocco + n;
      passo *= 2;
    }

    function tieni(v, p) {
      var x = v.getInt32(p, true) * sx + ox;
      var y = v.getInt32(p + 4, true) * sy + oy;
      if (L && (x < L.xmin || x > L.xmax || y < L.ymin || y > L.ymax)) return;
      var scelto = passo === 1 || candidati % passo === 0;
      candidati++;
      if (!scelto) return;
      xyz[3 * n] = x;
      xyz[3 * n + 1] = y;
      xyz[3 * n + 2] = v.getInt32(p + 8, true) * sz + oz;
      n++;
      tenuti++;
      if (n === blocco) { pezzi.push(xyz); xyz = new Float32Array(3 * blocco); n = 0; }
      if (tenuti >= massimo) dimezza();
    }

    for (;;) {
      var pezzo = await lettore.read();
      if (pezzo.done) break;
      var buf = pezzo.value;
      byte += buf.length;
      if (!h) {
        var unito = new Uint8Array(testa.length + buf.length);
        unito.set(testa); unito.set(buf, testa.length);
        testa = unito;
        if (testa.length < 375) continue;
        var prova = intestazioneLas(testa);
        if (testa.length < prova.inizio) continue;
        h = prova;
        sx = h.scala[0]; sy = h.scala[1]; sz = h.scala[2];
        ox = h.origine[0]; oy = h.origine[1]; oz = h.origine[2];
        rec = h.record;
        buf = testa.subarray(h.inizio);
        testa = null;
      }
      var p = 0;
      if (coda) {
        var manca = rec - coda.length;
        if (buf.length < manca) {
          var piu = new Uint8Array(coda.length + buf.length);
          piu.set(coda); piu.set(buf, coda.length);
          coda = piu;
          continue;
        }
        var intero = new Uint8Array(rec);
        intero.set(coda); intero.set(buf.subarray(0, manca), coda.length);
        if (letti < h.punti) { tieni(new DataView(intero.buffer), 0); letti++; }
        coda = null;
        p = manca;
      }
      var v = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
      while (p + rec <= buf.length && letti < h.punti) {
        tieni(v, p);
        p += rec;
        letti++;
      }
      if (letti < h.punti && p < buf.length) coda = buf.slice(p);
      if (avanzamento) avanzamento(byte);
    }
    if (!h) throw new Error("File LAS troppo corto");
    if (n > 0) pezzi.push(xyz.slice(0, 3 * n));
    xyz = null;
    return { pezzi: pezzi, letti: letti, tenuti: tenuti, passo: passo, intestazione: h };
  }

  // Ingombro in pianta di un insieme di punti (x,y,z consecutivi).
  function ingombro(xyz) {
    var xmin = Infinity, xmax = -Infinity, ymin = Infinity, ymax = -Infinity;
    for (var i = 0; i < xyz.length; i += 3) {
      var x = xyz[i], y = xyz[i + 1];
      if (x < xmin) xmin = x;
      if (x > xmax) xmax = x;
      if (y < ymin) ymin = y;
      if (y > ymax) ymax = y;
    }
    return { xmin: xmin, xmax: xmax, ymin: ymin, ymax: ymax };
  }

  var api = { leggiDxfPunti: leggiDxfPunti, leggiLas: leggiLas, intestazioneLas: intestazioneLas, ingombro: ingombro };
  globale.Lettori = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof self !== "undefined" ? self : globalThis);
