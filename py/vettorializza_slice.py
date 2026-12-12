#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
vettorializza_slice.py  -  versione di test 0.5

Vettorializza una o piu' slice orizzontali di nuvola di punti (esportate da Trimble
RealWorks con UCS gia' impostato, Z verticale) e produce un 2D in DXF.

Con una slice: muri, e aperture come varchi nei muri.
Con tre slice dello stesso piano (stesso UCS, quote diverse, riconosciute dalla Z):
  - la piu' alta (sopra gli architravi) da' i muri continui;
  - quella intermedia (tra davanzale e architrave) taglia porte e finestre;
  - la piu' bassa (sotto i davanzali) distingue le porte dalle finestre.
Cio' che si vede a una sola quota non e' un muro: arredi (quota bassa) ed elementi alti
(travi, cassonetti) finiscono su layer separati.

Procedura:
  1. lettura nuvola (DWG 2010 con punti, XYZ/PTS/TXT/CSV, LAS/LAZ, E57)
  2. proiezione in pianta e decimazione su griglia
  3. stima della direzione locale e individuazione delle direzioni dominanti
  4. estrazione e fit delle FACCE delle pareti (segmenti)
  5. fusione dei tratti collineari (occlusioni) e ricostruzione dei tratti mancanti
  6. accoppiamento delle facce opposte -> asse e spessore misurato
  7. aggancio dello spessore al valore nominale piu' vicino (asse fermo)
  8. ricerca delle aperture e aggancio della larghezza al nominale (centro fermo)
  9. chiusura degli angoli e unione in polilinee
 10. ALERT su tutto cio' che e' incerto
 11. scrittura DXF + elenco alert (CSV) + anteprima PNG + parametri (JSON)

Uso minimo:
    python vettorializza_slice.py slice.dwg
(i valori nominali vengono chiesti a video; Invio = non usato)

Uso senza domande, con tre slice e il volume campionato a 2 cm:
    python vettorializza_slice.py Pianta_0_7m.dxf Pianta_2_3m.dxf Pianta_2_7m.dxf \
        --volume Nuvola_campionata_2cm.las --no-prompt \
        --muro-1 0.30 --muro-2 0.10 --finestra-1 1.75 --porta-1 0.80
Questionario: fino a 4 spessori di muro, 4 larghezze di finestra, 4 larghezze di porta (vano murario).

Ortogonalita' (--ortogonale 0 per escluderla): le facce si agganciano al telaio ortogonale dell'edificio,
dato dalla direzione dei muri con piu' sviluppo: fino a 0,5 m se deviano meno di 4 gradi, fino a 5 m se
deviano meno di 0,5 gradi; oltre i 5 m seguono il loro andamento reale.
Facciate modulari (--moduli 0 per escluderle): se le aperture di un fronte si ripetono a passo costante,
il modulo vale per tutta la facciata e per quella opposta: stesse posizioni, stessa larghezza, aperture
mancanti create con alert, spigoli di lesene e pilastri allineati.

Chiusura degli spigoli (--chiusura 0 per escluderla): i doppioni della stessa faccia si tolgono, gli estremi
liberi si chiudono sulla linea vicina e i lati corti che mancano vengono creati, anche senza punti se la
chiusura e' logica (in quel caso con una nota).

Con il volume (LAS non compresso, stesso UCS): i muri nascono dalla slice piu' alta, porte e finestre
si correggono con le altre slice, e il volume toglie i falsi muri. Una faccia e' un muro se arriva a
un soffitto dal lato da cui la si vede, oppure se sale ben oltre la slice alta; altrimenti finisce
sul layer MACCHINARI con una nota. Senza volume resta la regola prudente: muro solo se confermato
da un'altra quota.

File in uscita (il primo sempre, gli altri con --completo) (accanto alla slice, oppure nel percorso dato con -o):
    <nome>_vett.dxf             disegno: layer MURI, assi per tipo di muro, spessori, aperture, alert,
                                RISEGHE (riquadri rossi: zone che il tecnico deve valutare)
    <nome>_vett_alert.csv       elenco degli alert con coordinate
    <nome>_vett_anteprima.png   nuvola + linee + alert
    <nome>_vett_pianta.png      disegno pulito: muri, aperture e spessori
    <nome>_vett_parametri.json  parametri usati (riutilizzabili con --config)

Per leggere le slice in DWG serve leggi_dwg.py; per le slice in DXF e per il LAS serve leggi_punti.py;
per il volume serve volume.py. Tutti nella stessa cartella.
Dipendenze: numpy, scipy. Facoltative: pandas, matplotlib, laspy, pye57.
Unita': metri.
"""
import argparse
import csv
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

VERSIONE = "0.8"

NOMINALI_MURI = [  # (chiave, etichetta, nome interno)
    ("muro_1", "Spessore muro 1", "MURO_1"),
    ("muro_2", "Spessore muro 2", "MURO_2"),
    ("muro_3", "Spessore muro 3", "MURO_3"),
    ("muro_4", "Spessore muro 4", "MURO_4"),
    ("muro_5", "Spessore muro 5", "MURO_5"),
    ("muro_6", "Spessore muro 6", "MURO_6"),
    ("muro_perimetrale", "Spessore muri perimetrali (voce delle versioni precedenti)", "PERIMETRALE"),
]
NOMINALI_APERTURE = [   # il nome interno comincia con il genere: PORTA oppure FINESTRA
    ("finestra_1", "Larghezza finestra 1", "FINESTRA_1"),
    ("finestra_2", "Larghezza finestra 2", "FINESTRA_2"),
    ("finestra_3", "Larghezza finestra 3", "FINESTRA_3"),
    ("finestra_4", "Larghezza finestra 4", "FINESTRA_4"),
    ("porta_1", "Larghezza porta 1 (vano murario)", "PORTA_1"),
    ("porta_2", "Larghezza porta 2 (vano murario)", "PORTA_2"),
    ("porta_3", "Larghezza porta 3 (vano murario)", "PORTA_3"),
    ("porta_4", "Larghezza porta 4 (vano murario)", "PORTA_4"),
    ("porta_esterna", "Larghezza porte esterne (voce delle versioni precedenti)", "PORTA_ESTERNA"),
]
VOCI_VECCHIE = {"muro_perimetrale", "porta_esterna"}
LAYER = {  # nome: colore ACI
    "MURI": 7,
    "RISEGHE": 1,
    "PORTE": 4,
    "FINESTRE": 150,
    "ARREDI": 8,
    "MACCHINARI": 32,
    "ELEMENTI_ALTI": 34,
    "ELEMENTI_INTERNI": 9,
    "LINEE_INCERTE": 40,
    "ELEMENTI_CIRCOLARI": 140,
    "APERTURE": 4,
    "ASSI_PERIMETRALI": 174,
    "ASSI_MURI_1": 5,
    "ASSI_MURI_2": 3,
    "ASSI_MURI_3": 210,
    "ASSI_MURI_4": 4,
    "ASSI_FUORI_STANDARD": 30,
    "SPESSORI": 8,
    "ALERT": 6,
    "ALERT_TESTI": 6,
    "NOTE": 2,
    "NOTE_TESTI": 2,
}
LAYER_ASSE = {"PERIMETRALE": "ASSI_PERIMETRALI", "MURO_1": "ASSI_MURI_1", "MURO_2": "ASSI_MURI_2",
              "MURO_3": "ASSI_MURI_3", "MURO_4": "ASSI_MURI_4", "NC": "ASSI_FUORI_STANDARD"}


# --------------------------------------------------------------------------
# Lettura nuvola
# --------------------------------------------------------------------------
def _e_numero(tok):
    try:
        float(tok.replace(",", "."))
        return True
    except ValueError:
        return False


def leggi_testo(path):
    """Legge file di testo con X Y Z nelle prime tre colonne."""
    with open(path, "r", errors="replace") as f:
        righe = [f.readline() for _ in range(60)]
    righe = [r for r in righe if r]
    salta, sep, decimale = 0, None, "."
    for n, r in enumerate(righe):
        r = r.strip()
        if not r:
            continue
        for cand in (";", "\t", ",", None):
            tok = r.split(cand) if cand else r.split()
            tok = [t for t in tok if t != ""]
            if len(tok) >= 3 and all(_e_numero(t) for t in tok[:3]):
                sep, salta = cand, n
                if cand != "," and any("," in t for t in tok[:3]):
                    decimale = ","
                break
        else:
            continue
        break
    else:
        raise ValueError("Formato testo non riconosciuto: servono X Y Z nelle prime tre colonne")
    try:
        import pandas as pd
        df = pd.read_csv(path, sep=sep if sep else r"\s+", header=None, skiprows=salta,
                         usecols=[0, 1, 2], decimal=decimale, dtype=np.float64,
                         engine="c", on_bad_lines="skip")
        return df.to_numpy()
    except ImportError:
        conv = None
        if decimale == ",":
            conv = {i: (lambda s: float(s.replace(",", "."))) for i in range(3)}
        return np.loadtxt(path, delimiter=sep, skiprows=salta, usecols=(0, 1, 2),
                          converters=conv, ndmin=2)


def leggi_nuvola(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".dwg":
        from leggi_dwg import leggi_dwg
        r = leggi_dwg(path)
        if not len(r["punti"]):
            sys.exit("Il DWG non contiene entita' POINT")
        return r["punti"]
    if ext == ".dxf":
        from leggi_punti import leggi_dxf_punti
        P = leggi_dxf_punti(path)
        if not len(P):
            sys.exit("Il DXF non contiene entita' POINT")
        return P
    if ext in (".las", ".laz"):
        try:
            import laspy
        except ImportError:
            if ext == ".laz":
                sys.exit("Per i file LAZ serve: pip install laspy[lazrs] (oppure esportare in LAS non compresso)")
            from leggi_punti import leggi_las
            return leggi_las(path)[0]
        las = laspy.read(path)
        return np.column_stack([np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)])
    if ext == ".e57":
        try:
            import pye57
        except ImportError:
            sys.exit("Per i file E57 serve: pip install pye57")
        e = pye57.E57(path)
        parti = []
        for i in range(e.scan_count):
            d = e.read_scan(i, ignore_missing_fields=True)
            parti.append(np.column_stack([d["cartesianX"], d["cartesianY"], d["cartesianZ"]]))
        return np.vstack(parti)
    return leggi_testo(path)


# --------------------------------------------------------------------------
# Geometria di base
# --------------------------------------------------------------------------
def decima(xy, passo):
    """Un punto (baricentro) per cella di griglia."""
    k = np.floor(xy / passo).astype(np.int64)
    k -= k.min(0)
    chiave = k[:, 0] * (int(k[:, 1].max()) + 1) + k[:, 1]
    _, inv, cnt = np.unique(chiave, return_inverse=True, return_counts=True)
    inv = inv.ravel()
    cx = np.bincount(inv, xy[:, 0]) / cnt
    cy = np.bincount(inv, xy[:, 1]) / cnt
    return np.column_stack([cx, cy])


def direzioni_locali(P, k, raggio):
    """Direzione principale locale (mod 180 gradi), linearita' e numero di vicini."""
    tree = cKDTree(P)
    d, idx = tree.query(P, k=min(k, len(P)), distance_upper_bound=raggio)
    val = np.isfinite(d)
    cnt = val.sum(1)
    Q = np.vstack([P, [[0.0, 0.0]]])[idx]
    w = val[:, :, None]
    m = (Q * w).sum(1) / cnt[:, None]
    D = (Q - m[:, None, :]) * w
    sxx = (D[:, :, 0] ** 2).sum(1) / cnt
    syy = (D[:, :, 1] ** 2).sum(1) / cnt
    sxy = (D[:, :, 0] * D[:, :, 1]).sum(1) / cnt
    ang = (0.5 * np.arctan2(2 * sxy, sxx - syy)) % np.pi
    tr = sxx + syy
    disc = np.sqrt(np.maximum(tr * tr / 4 - (sxx * syy - sxy ** 2), 0))
    lin = 1 - (tr / 2 - disc) / np.maximum(tr / 2 + disc, 1e-18)
    return ang, lin, cnt, tree


def diff_ang(a, b):
    """Differenza angolare mod 180 gradi, in [0, 90]."""
    return np.abs((a - b + np.pi / 2) % np.pi - np.pi / 2)


def direzioni_dominanti(ang, passo, finestra_deg, lung_min=0.5, max_classi=12):
    nb = 360
    h = np.bincount((ang / np.pi * nb).astype(int) % nb, minlength=nb).astype(float)
    ker = np.array([1, 2, 3, 2, 1.0]) / 9
    hs = sum(ker[i] * np.roll(h, i - 2) for i in range(5))
    soglia = max(0.01 * len(ang), lung_min / passo)
    largh = int(round(finestra_deg / 180 * nb))
    thetas = []
    hs = hs.copy()
    while len(thetas) < max_classi:
        i = int(hs.argmax())
        if hs[i] < soglia:
            break
        c = (i + 0.5) / nb * np.pi
        vicini = diff_ang(ang, c) < np.radians(3)
        m = 0.5 * np.arctan2(np.sin(2 * ang[vicini]).mean(), np.cos(2 * ang[vicini]).mean())
        thetas.append(m % np.pi)
        for j in range(-largh, largh + 1):
            hs[(i + j) % nb] = 0
    return np.array(sorted(thetas))


def fit_linea(Q, e):
    """Fit ai minimi quadrati totali: baricentro, versore (concorde a e), residui."""
    c = Q.mean(0)
    D = Q - c
    _, V = np.linalg.eigh(D.T @ D / len(Q))
    d = V[:, 1]
    if d @ e < 0:
        d = -d
    res = D @ np.array([-d[1], d[0]])
    return c, d, D @ d, res


def spezza(Q, e, freccia, minpts):
    """Divide un gruppo di punti dove la freccia rispetto alla corda supera la soglia."""
    ordine = np.argsort(Q @ e)
    out, pila = [], [ordine]
    while pila:
        o = pila.pop()
        if len(o) < minpts:
            continue
        q = Q[o]
        m = max(1, min(3, len(o) // 4))
        a, b = q[:m].mean(0), q[-m:].mean(0)
        d = b - a
        L = math.hypot(d[0], d[1])
        if L < 1e-6:
            continue
        dev = np.abs((q - a) @ (np.array([-d[1], d[0]]) / L))
        k = int(dev.argmax())
        if dev[k] > freccia and minpts <= k <= len(o) - minpts:
            pila.append(o[:k])
            pila.append(o[k:])
        else:
            out.append(o)
    return out


def unione_intervalli(iv):
    """Lunghezza dell'unione di una lista di intervalli (a, b)."""
    tot, fine = 0.0, -np.inf
    for a, b in sorted(iv):
        if b <= fine:
            continue
        tot += b - max(a, fine)
        fine = b
    return tot


class Seg:
    __slots__ = ("p0", "p1", "cls", "pts", "rms", "dev", "rug", "nome", "rimosso", "s", "c",
                 "u0", "u1", "lock0", "lock1", "accoppiato", "interno", "irregolare", "ricostr", "principale",
                 "cat", "lq", "tagli", "occ", "vol")

    def __init__(self, cls, pts):
        self.cls, self.pts = cls, pts
        self.nome = None        # PERIMETRALE / MURO_1 / MURO_2 / NC / None
        self.rimosso = False
        self.lock0 = self.lock1 = False
        self.accoppiato = False
        self.interno = False    # elemento dentro un locale (non e' un muro)
        self.irregolare = False  # punti troppo dispersi per essere una faccia di muro
        self.principale = False  # piano principale del muro scelto a meta' altezza
        self.ricostr = []       # tratti ricostruiti: intervalli (u0, u1)
        self.cat = "MURO"       # MURO / CANDIDATO / ARREDO / SOLO_ALTA / FALSO (solo con piu' slice)
        self.vol = None         # profilo verticale dal volume campionato, se disponibile
        self.lq = None          # sviluppo coperto da ciascuna slice
        self.occ = None         # occupazione lungo la faccia, quota per quota (celle da 2 cm)
        self.tagli = []         # aperture ritagliate nella faccia: intervalli (u0, u1)

    @property
    def lung(self):
        return float(np.hypot(*(self.p1 - self.p0)))


# Alert di livello 2 (NOTA): il disegno e' attendibile, ma c'e' un'informazione da sapere.
# Tutti gli altri sono di livello 1 (VERIFICARE): il disegno in quel punto e' un'ipotesi.
ALERT_NOTA = {"FACCIA_SINGOLA", "ANGOLO_RICOSTRUITO", "ELEMENTO_CIRCOLARE", "ELEMENTO_INTERNO",
              "TRATTO_CONFERMATO", "SPESSORE_FUORI_STANDARD", "APERTURA_FUORI_STANDARD", "MACCHINARIO",
              "FACCIATA_MODULARE", "LARGHEZZA_UNIFORMATA", "LATO_LOGICO",
              "ELEMENTO_ALTO", "OGGETTO_ALTO"}


class Alert:
    def __init__(self):
        self.voci = []

    def add(self, tipo, xy, msg):
        self.voci.append([tipo, np.asarray(xy, float), msg])

    def compatta(self, raggio=0.12):
        """Unisce gli alert vicini in un'unica voce: (tipo, punto, messaggio, livello)."""
        out = []
        for tipo, xy, msg in self.voci:
            for v in out:
                if np.hypot(*(v[1] - xy)) < raggio:
                    if tipo not in v[0]:
                        v[0].append(tipo)
                    if msg not in v[2]:
                        v[2].append(msg)
                    break
            else:
                out.append([[tipo], xy, [msg]])
        out = [("+".join(t), xy, " | ".join(m), 2 if all(x in ALERT_NOTA for x in t) else 1)
               for t, xy, m in out]
        return sorted(out, key=lambda v: v[3])


# --------------------------------------------------------------------------
# Algoritmo
# --------------------------------------------------------------------------
def _sorgente(nuvola):
    """La nuvola puo' arrivare come matrice XYZ, come lista di matrici oppure come funzione che restituisce
    un iteratore di matrici (la nuvola letta a pezzi dal disco, senza tenerla tutta in memoria)."""
    if callable(nuvola):
        return nuvola
    if isinstance(nuvola, np.ndarray):
        return lambda: iter([nuvola])
    return lambda: iter(nuvola)


def _blocchi(sorgente, passo=1_000_000):
    for pezzo in sorgente():
        for i in range(0, len(pezzo), passo):
            yield pezzo[i:i + passo]


def prepara_dalla_nuvola(nuvola, par, log=print):
    """Senza slice: analizza la nuvola campionata e taglia da sola le tre sezioni.
    1. quote: pavimento (lo strato orizzontale piu' denso nella meta' bassa) e cima della nuvola;
    2. pianta: ingombro dei punti fra 10 cm e 3,5 m dal pavimento;
    3. volume: griglia a voxel (5 x 5 x 10 cm) allineata al pavimento;
    4. altezze: soffitti delle stanze, architravi, davanzali, fasce pulite e fasce sporche (volume.analizza_altezze);
    5. scelta delle tre altezze di taglio (volume.scegli_sezioni), salvo quelle indicate nei parametri;
    6. taglio delle tre sezioni.
    La nuvola viene letta un pezzo alla volta, piu' volte: in memoria restano solo la griglia e le sezioni.
    Restituisce (slices, volume, info)."""
    import volume as VO
    sorgente = _sorgente(nuvola)
    # 1. istogramma delle quote a passi di 2 cm
    passo = 0.02
    base, ist, n = None, np.zeros(0, np.int64), 0
    xy_lo, xy_hi = np.array([np.inf, np.inf]), np.array([-np.inf, -np.inf])
    for b in _blocchi(sorgente):
        if not len(b):
            continue
        # np.intp: in Pyodide (32 bit) np.bincount non accetta indici a 64 bit
        k = np.floor(np.clip(np.asarray(b[:, 2], np.float64), -2000.0, 2000.0) / passo).astype(np.intp)
        k0, k1 = int(k.min()), int(k.max())
        if base is None:
            base, ist = k0, np.zeros(k1 - k0 + 1, np.int64)
        if k0 < base:
            ist = np.concatenate([np.zeros(base - k0, np.int64), ist])
            base = k0
        if k1 >= base + len(ist):
            ist = np.concatenate([ist, np.zeros(k1 - base - len(ist) + 1, np.int64)])
        ist += np.bincount(k - base, minlength=len(ist))
        xy = np.asarray(b[:, :2], np.float64)
        xy_lo, xy_hi = np.minimum(xy_lo, xy.min(0)), np.maximum(xy_hi, xy.max(0))
        n += len(b)
    if n < 1000:
        raise ValueError("La nuvola campionata contiene meno di 1000 punti")
    cum = np.cumsum(ist) / n
    i_lo, i_hi = int(np.searchsorted(cum, 0.005)), int(np.searchsorted(cum, 0.995))
    h3 = np.convolve(ist.astype(float), np.ones(3), mode="same")
    meta = (i_lo + i_hi) // 2
    if meta <= i_lo or h3[i_lo:meta + 1].max() <= 0:
        raise ValueError("Nella nuvola campionata non si riconosce il pavimento")
    j = i_lo + int(h3[i_lo:meta + 1].argmax())
    jj = np.arange(max(j - 1, 0), min(j + 2, len(ist)))
    zp = float(((jj + base + 0.5) * passo * ist[jj]).sum() / max(ist[jj].sum(), 1))
    z_cima = float((int(np.searchsorted(cum, 0.999)) + base + 1) * passo)
    z_cima = min(z_cima, zp + 30.0)
    if z_cima < zp + 2.2:
        raise ValueError("La nuvola campionata e' alta meno di 2,2 m sopra il pavimento: non si riconoscono le stanze")
    # 2. ingombro in pianta: celle di 1 m con almeno 20 punti nella fascia dei muri (i punti isolati non contano)
    xy_lo = np.maximum(xy_lo, xy_lo.clip(-5000, 5000))
    span = np.minimum(xy_hi - xy_lo, 4000.0)
    nc = np.maximum(1, np.ceil(span).astype(int) + 1)
    celle = np.zeros(int(nc[0]) * int(nc[1]), np.int64)
    for b in _blocchi(sorgente):
        z = np.asarray(b[:, 2], np.float64)
        m = (z >= zp + 0.10) & (z <= min(z_cima, zp + 3.5))
        if not m.any():
            continue
        c = np.floor(np.asarray(b[m, :2], np.float64) - xy_lo).astype(np.intp)
        ok = (c >= 0).all(1) & (c < nc).all(1)
        celle += np.bincount(c[ok, 0] * int(nc[1]) + c[ok, 1], minlength=len(celle))
    piene = np.nonzero(celle.reshape(int(nc[0]), int(nc[1])) >= 20)
    if not len(piene[0]):
        raise ValueError("Nella nuvola campionata non si riconoscono i muri")
    lo = xy_lo + np.array([piene[0].min(), piene[1].min()], float)
    hi = xy_lo + np.array([piene[0].max() + 1, piene[1].max() + 1], float)
    dz = 0.10
    z_min = zp - dz / 2 - 10 * dz                         # il pavimento sta al centro di una fascia
    z_max = z_cima + 0.5
    colonne = float(np.prod(np.ceil((hi - lo + 2.0) / 0.05)))
    if colonne * (z_max - z_min) / dz > 6e8:
        raise ValueError(f"La nuvola campionata copre un'area troppo grande ({hi[0] - lo[0]:.0f} x {hi[1] - lo[1]:.0f} m): "
                         "ritaglia la nuvola attorno al piano da disegnare")
    # 3. volume
    vol = VO.Volume(_blocchi(sorgente), lo, hi, dz=dz, z_min=z_min, z_max=z_max)
    log(f"nuvola campionata: {n:,} punti letti, {vol.punti:,} usati; pianta di {hi[0] - lo[0]:.0f} x {hi[1] - lo[1]:.0f} m")
    # 4. altezze dell'edificio
    an = VO.analizza_altezze(vol, zp=zp)

    def m2(v):
        return f"{v:.2f}"
    righe = [f"pavimento a quota {zp:.2f} m"]
    if an["soffitto"] is not None:
        if an["soffitto_max"] - an["soffitto_min"] >= 0.15:
            righe.append(f"soffitti fra {m2(an['soffitto_min'])} e {m2(an['soffitto_max'])} m dal pavimento "
                         f"(meta' della superficie sotto {m2(an['soffitto'])} m)")
        else:
            righe.append(f"soffitti a {m2(an['soffitto'])} m dal pavimento")
    else:
        righe.append("soffitti non riconosciuti")
    porte = [z for z, _ in an["architravi"] if 1.8 <= z <= 2.6]
    altri = [z for z, _ in an["architravi"] if not porte or z >= porte[0] + 0.4]
    righe.append(f"architravi delle porte a {m2(porte[0])} m" if porte else "architravi delle porte non riconosciuti")
    if altri:
        righe.append("altri architravi o travi a " + ", ".join(m2(z) for z in altri[:3]) + " m")
    if an["davanzali"]:
        righe.append("davanzali a " + ", ".join(m2(z) for z, _ in sorted(an["davanzali"], key=lambda x: -x[1])[:2]) + " m")
    else:
        righe.append("davanzali non riconosciuti")
    log("analisi delle altezze: " + "; ".join(righe))
    # 5. altezze di taglio
    richieste = tuple(par.get(k) for k in ("sezione_bassa", "sezione_media", "sezione_alta"))
    quote, motivi = VO.scegli_sezioni(an, richieste)
    if not (0 < quote[0] < quote[1] < quote[2]):
        raise ValueError("Le altezze delle tre sezioni devono essere crescenti: bassa, media, alta "
                         f"(sono {quote[0]:.2f}, {quote[1]:.2f} e {quote[2]:.2f} m)")
    sp = float(par["sezione_spessore"])
    log("sezioni tagliate dalla nuvola, spesse %.0f cm: " % (sp * 100)
        + "; ".join(f"{nome} a {q:.2f} m dal pavimento, {mot}"
                    for nome, q, mot in zip(("bassa", "media", "alta"), quote, motivi)))
    # 6. taglio
    parti = [[], [], []]
    for b in _blocchi(sorgente):
        z = np.asarray(b[:, 2], np.float64)
        for i, q in enumerate(quote):
            m = np.abs(z - (zp + q)) <= sp / 2
            if m.any():
                parti[i].append(np.asarray(b[m], np.float64))
    out = []
    for q, pp in zip(quote, parti):
        P = np.concatenate(pp) if pp else np.zeros((0, 3))
        if len(P) < 1000:
            raise ValueError(f"La sezione a {q:.2f} m dal pavimento ha solo {len(P)} punti: controlla le altezze")
        P[:, 2] = zp + q
        out.append(P)
    log("punti nelle sezioni: " + ", ".join(f"{len(P):,}" for P in out))
    def cm(v):
        return None if v is None else round(float(v), 2)
    info = dict(pavimento=round(zp, 3), quote=quote, motivi=motivi, spessore=sp, punti=n,
                punti_sezioni=[len(P) for P in out],
                soffitto_min=cm(an["soffitto_min"]), soffitto=cm(an["soffitto"]), soffitto_max=cm(an["soffitto_max"]),
                architravi=[round(z, 2) for z, _ in an["architravi"]],
                davanzali=[round(z, 2) for z, _ in an["davanzali"]], automatiche=[r is None for r in richieste])
    return out, vol, info


def slice_dalla_nuvola(xyz, par, log=print):
    """Tre sezioni orizzontali tagliate dalla nuvola campionata (vedi prepara_dalla_nuvola).
    Restituisce (lista di tre matrici XYZ, quota del pavimento)."""
    out, _vol, info = prepara_dalla_nuvola(xyz, par, log)
    return out, info["pavimento"]


def elabora(slices, par, log=print, volume=None):
    """Vettorializza una o piu' slice dello stesso piano (stesso UCS).

    slices: array XYZ oppure lista di array XYZ. Con piu' slice le quote si ricavano dalla Z:
      - la piu' ALTA (sopra gli architravi) da' i muri continui;
      - quella INTERMEDIA (tra davanzale e architrave) taglia porte e finestre;
      - la piu' BASSA (sotto i davanzali) distingue le porte dalle finestre.
    """
    al = Alert()
    nom_muri = {n: par[k] for k, _, n in NOMINALI_MURI if par.get(k)}
    nom_ap = {n: par[k] for k, _, n in NOMINALI_APERTURE if par.get(k)}
    passo = par["passo"]
    freccia = par["freccia_max"]

    if isinstance(slices, np.ndarray):
        slices = [slices]
    slices = [a if a.shape[1] > 2 else np.column_stack([a, np.zeros(len(a))]) for a in slices]
    slices = sorted(slices, key=lambda a: float(np.median(a[:, 2])))
    nq = len(slices)
    multi = nq >= 2
    # edificio regolare (muri allineati e ortogonali, ricostruiti per spessore): servono tre slice, la nuvola
    # campionata e almeno uno spessore nel questionario; altrimenti si segue il percorso normale
    modo_regolare = bool(par.get("muri_allineati")) and bool(nom_muri) and nq >= 3 and volume is not None
    if par.get("muri_allineati") and not modo_regolare:
        log("  edificio regolare non applicabile (servono tre slice, la nuvola campionata e gli spessori dei muri): "
            "si segue il percorso normale")
    quote = [float(np.median(a[:, 2])) for a in slices]
    Q_ALTA = nq - 1
    Q_MEDIA = nq // 2 if nq >= 3 else 0
    Q_BASSA = 0 if nq >= 3 else None
    tutti = np.vstack([a[:, :2] for a in slices])
    origine = np.round((tutti.min(0) + tutti.max(0)) / 2)
    del tutti
    Pl = []
    for k, a in enumerate(slices):
        dz = float(np.ptp(a[:, 2]))
        Pl.append(decima(a[:, :2] - origine, passo))
        ruolo = ""
        if multi:
            ruolo = {Q_ALTA: " (alta: muri)", Q_MEDIA: " (intermedia: aperture)",
                     Q_BASSA: " (bassa: porte/finestre)"}.get(k, "")
        log(f"  slice a quota {quote[k]:.2f}{ruolo}: {len(a):,} punti -> {len(Pl[-1]):,} "
            f"dopo decimazione a {passo * 1000:.0f} mm")
        if dz > 0.10:
            log("  ATTENZIONE: spessore in Z oltre 10 cm, verificare UCS e slice")
    inizio = np.cumsum([0] + [len(p) for p in Pl])
    P = np.vstack(Pl)
    Qi = np.concatenate([np.full(len(p), k) for k, p in enumerate(Pl)])

    def prova_cerchio(q):
        """Fit di un cerchio: ritorna (centro, raggio) se i punti lo descrivono bene."""
        Am = np.column_stack([2 * q, np.ones(len(q))])
        sol = np.linalg.lstsq(Am, (q ** 2).sum(1), rcond=None)[0]
        cc = sol[:2]
        rr2 = sol[2] + cc @ cc
        if rr2 <= 0:
            return None
        rr = math.sqrt(rr2)
        if not 0.02 <= rr <= 1.0:
            return None
        rad = np.hypot(*(q - cc).T)
        arco = len(np.unique(np.floor(np.arctan2(q[:, 1] - cc[1], q[:, 0] - cc[0]) / (np.pi / 6))))
        if np.sqrt(((rad - rr) ** 2).mean()) < max(0.003, 0.08 * rr) and arco >= 8:
            return cc, rr
        return None

    # direzioni locali ed elementi circolari isolati, slice per slice
    ang = np.zeros(len(P))
    buoni = np.zeros(len(P), bool)
    in_cerchio = np.zeros(len(P), bool)
    trees = []
    cerchi_q = []                       # (centro, raggio, slice)
    for k, Pk in enumerate(Pl):
        a_k, lin_k, nv_k, tree_k = direzioni_locali(Pk, par["k_vicini"], par["raggio_vicini"])
        trees.append(tree_k)
        sl_k = slice(inizio[k], inizio[k + 1])
        ang[sl_k] = a_k
        buoni[sl_k] = (lin_k > par["linearita_min"]) & (nv_k >= 5)
        cp = tree_k.query_pairs(0.03, output_type="ndarray")
        g = coo_matrix((np.ones(len(cp)), (cp[:, 0], cp[:, 1])), shape=(len(Pk), len(Pk)))
        _, lab = connected_components(g, directed=False)
        ordine = np.argsort(lab, kind="stable")
        for gruppo in np.split(ordine, np.flatnonzero(np.diff(lab[ordine])) + 1):
            if len(gruppo) < 12:
                continue
            q = Pk[gruppo]
            if not 0.05 <= float(np.hypot(*np.ptp(q, axis=0))) <= 2.9:
                continue
            esito = prova_cerchio(q)
            if esito:
                cerchi_q.append((esito[0], esito[1], k))
                in_cerchio[gruppo + inizio[k]] = True
    # lo stesso cerchio visto a piu' quote e' un elemento verticale (pilastro, tubo); a una sola
    # quota e' un oggetto (lampada, tavolo...)
    cerchi, cerchi_oggetti = [], []
    usati = [False] * len(cerchi_q)
    for i, (cc, rr, k) in enumerate(cerchi_q):
        if usati[i]:
            continue
        stessi = [j for j, (c2, r2, k2) in enumerate(cerchi_q)
                  if not usati[j] and np.hypot(*(c2 - cc)) < max(0.05, 0.5 * rr) and abs(r2 - rr) < max(0.03, 0.3 * rr)]
        for j in stessi:
            usati[j] = True
        nquote = len({cerchi_q[j][2] for j in stessi})
        cm = np.mean([cerchi_q[j][0] for j in stessi], axis=0)
        rm = float(np.mean([cerchi_q[j][1] for j in stessi]))
        if not multi or nquote >= 2:
            cerchi.append((cm, rm))
            al.add("ELEMENTO_CIRCOLARE", cm, f"Elemento circolare di diametro {2 * rm * 100:.0f} cm "
                                             f"(pilastro tondo, tubo o pluviale?)")
        else:
            cerchi_oggetti.append((cm, rm, cerchi_q[stessi[0]][2]))
    buoni &= ~in_cerchio
    thetas = direzioni_dominanti(ang[buoni], passo, par["finestra_ang"])
    if len(thetas) == 0:
        sys.exit("Nessuna direzione dominante trovata: la slice contiene pareti rettilinee?")
    log("  direzioni dominanti [gradi]: " + ", ".join(f"{math.degrees(t):.2f}" for t in thetas))

    dd = diff_ang(ang[:, None], thetas[None, :])
    cls_p = dd.argmin(1)
    cls_p[(dd.min(1) > math.radians(par["finestra_ang"])) | ~buoni] = -1
    del dd

    E = np.column_stack([np.cos(thetas), np.sin(thetas)])       # versori lungo
    N = np.column_stack([-np.sin(thetas), np.cos(thetas)])      # versori normali

    def rifit(s, estremi=None):
        """Aggiorna retta, estremi e qualita' del segmento dai suoi punti."""
        cen, d, t, res = fit_linea(P[s.pts], E[s.cls])
        t0, t1 = t.min(), t.max()
        if estremi is not None:
            te = [(p - cen) @ d for p in estremi]
            t0, t1 = min(t0, min(te)), max(t1, max(te))
        s.p0, s.p1 = cen + t0 * d, cen + t1 * d
        s.rms = float(np.sqrt((res ** 2).mean()))
        s.dev = float(np.percentile(np.abs(res), 98))
        # rugosita': dispersione locale dei punti (tolta l'ondulazione lenta della parete),
        # calcolata quota per quota perche' una parete puo' non essere perfettamente a piombo
        sq, nn = 0.0, 0
        qq = Qi[s.pts]
        for k in (np.unique(qq) if multi else (0,)):
            mk = qq == k if multi else slice(None)
            tk, rk = t[mk], res[mk]
            cella = np.floor((tk - tk.min()) / 0.08).astype(int)
            ordine = np.argsort(cella, kind="stable")
            for gr in np.split(ordine, np.flatnonzero(np.diff(cella[ordine])) + 1):
                if len(gr) >= 3:
                    r = rk[gr]
                    sq += float(((r - np.median(r)) ** 2).sum())
                    nn += len(gr)
        s.rug = math.sqrt(sq / nn) if nn else s.rms

    def telaio(s):
        """Coordinate nel riferimento della classe: v = s*u + c."""
        e, n = E[s.cls], N[s.cls]
        s.u0, s.u1 = float(s.p0 @ e), float(s.p1 @ e)
        v0, v1 = float(s.p0 @ n), float(s.p1 @ n)
        s.s = (v1 - v0) / max(s.u1 - s.u0, 1e-9)
        s.c = v0 - s.s * s.u0

    def pt(s, u, sl=None, cc=None):
        sl = s.s if sl is None else sl
        cc = s.c if cc is None else cc
        return u * E[s.cls] + (sl * u + cc) * N[s.cls]

    # ---- 4. estrazione segmenti (slice per slice) ---------------------------
    segs = []
    owner = np.full(len(P), -1)
    owner[in_cerchio] = -2
    minpts = par["min_punti"]
    for k in range(nq):
        for c in range(len(thetas)):
            ids = np.flatnonzero((cls_p == c) & (Qi == k))
            if len(ids) < minpts:
                continue
            Q = P[ids]
            S = np.column_stack([(Q @ E[c]) / par["salto_max"], (Q @ N[c]) / par["tol_trasv"]])
            cp = cKDTree(S).query_pairs(1.0, output_type="ndarray")
            m = len(ids)
            g = coo_matrix((np.ones(len(cp)), (cp[:, 0], cp[:, 1])), shape=(m, m))
            _, lab = connected_components(g, directed=False)
            ordine = np.argsort(lab, kind="stable")
            tagli = np.flatnonzero(np.diff(lab[ordine])) + 1
            for gruppo in np.split(ordine, tagli):
                if len(gruppo) < minpts:
                    continue
                for o in spezza(Q[gruppo], E[c], freccia, minpts):
                    s = Seg(c, ids[gruppo[o]])
                    rifit(s)
                    if s.lung < par["lung_min"]:
                        continue
                    owner[s.pts] = len(segs)
                    segs.append(s)
    log(f"  segmenti grezzi: {len(segs)}")

    # estensione degli estremi fino allo spigolo reale (punti non assegnati della stessa slice)
    salto = max(0.02, 3 * passo)
    for s in segs:
        d = (s.p1 - s.p0) / s.lung
        n = np.array([-d[1], d[0]])
        k = int(Qi[s.pts[0]])
        for fine in (0, 1):
            Ept = s.p1 if fine else s.p0
            sg = 1.0 if fine else -1.0
            v = [i + inizio[k] for i in trees[k].query_ball_point(Ept, 0.10) if owner[i + inizio[k]] == -1]
            if not v:
                continue
            R = P[v] - Ept
            t = (R @ d) * sg
            t = np.sort(t[(np.abs(R @ n) <= 0.005) & (t > 0)])
            est = 0.0
            for x in t:
                if x - est <= salto:
                    est = x
                else:
                    break
            if est > 0:
                if fine:
                    s.p1 = s.p1 + est * d
                else:
                    s.p0 = s.p0 - est * d
        telaio(s)

    # ---- 5. fusione dei tratti collineari (tutte le slice insieme) ---------
    smin, smax = par["spessore_min"], par["spessore_max"]
    if nom_muri:
        # nessun muro puo' essere piu' sottile del nominale minore meno la tolleranza
        smin = max(smin, min(nom_muri.values()) - par["tol_spessore"])

    def testimone(escl, U0, U1, Sl, Cc, ua, ub, sl, cc, vivo=None):
        """Guarda le facce parallele vicine all'interruzione [ua, ub] della retta v = sl*u + cc.
        Ritorna 'continua' (la faccia opposta copre l'interruzione), 'apertura' (anche la
        faccia opposta e' interrotta) oppure 'nessuna' (non ci sono facce opposte)."""
        ok = np.ones(len(U0), bool) if vivo is None else vivo.copy()
        ok[list(escl)] = False
        ok &= (U1 > ua - 0.5) & (U0 < ub + 0.5)
        kk = np.flatnonzero(ok)
        if not len(kk):
            return "nessuna"
        um = (np.maximum(U0[kk], ua - 0.5) + np.minimum(U1[kk], ub + 0.5)) / 2
        dist = (Sl[kk] * um + Cc[kk]) - (sl * um + cc)
        esito = "nessuna"
        for lato in (1, -1):
            k2 = kk[(lato * dist >= smin) & (lato * dist <= smax)]

            def cop(a, b):
                x0, x1 = np.maximum(U0[k2], a), np.minimum(U1[k2], b)
                m = x1 > x0
                return unione_intervalli(list(zip(x0[m], x1[m])))

            if cop(ua, ub) >= 0.6 * (ub - ua):
                return "continua"
            if cop(ua - 0.5, ua) >= 0.25 and cop(ub, ub + 0.5) >= 0.25:
                esito = "apertura"
        return esito

    for c in range(len(thetas)):
        e, n = E[c], N[c]
        ids = [i for i, s in enumerate(segs) if s.cls == c and not s.rimosso]
        if len(ids) < 2:
            continue
        altri = np.array([p for s in segs if not s.rimosso and s.cls != c
                          for p in (s.p0, s.p1)]).reshape(-1, 2)
        U0 = np.array([segs[i].u0 for i in ids])
        U1 = np.array([segs[i].u1 for i in ids])
        Sl = np.array([segs[i].s for i in ids])
        Cc = np.array([segs[i].c for i in ids])
        vivo = np.ones(len(ids), bool)
        ver = np.zeros(len(ids), int)
        falliti = set()
        cambiato = True
        while cambiato:
            cambiato = False
            for ia in np.argsort(U0):
                riprova = vivo[ia]
                while riprova:
                    riprova = False
                    sa = segs[ids[ia]]
                    v1a = Sl[ia] * U1[ia] + Cc[ia]
                    gap = U0 - U1[ia]
                    cand = vivo & (gap > -0.02) & (gap < par["ricostruzione_max"]) & \
                        (np.abs(Sl * U0 + Cc - v1a) < 0.05)
                    # doppioni: stessa faccia vista come due tracce quasi coincidenti (o a due quote)
                    ovl = np.minimum(U1, U1[ia]) - np.maximum(U0, U0[ia])
                    umo = (np.minimum(U1, U1[ia]) + np.maximum(U0, U0[ia])) / 2
                    doppi = vivo & (ovl > 0.02) & \
                        (np.abs((Sl * umo + Cc) - (Sl[ia] * umo + Cc[ia])) <= par["tol_doppia"])
                    cand |= doppi
                    cand[ia] = False
                    for ib in np.flatnonzero(cand)[np.argsort(np.where(doppi, -1.0, gap)[cand])]:
                        chiave = (ia, ib, ver[ia], ver[ib])
                        if chiave in falliti:
                            continue
                        falliti.add(chiave)
                        sb = segs[ids[ib]]
                        gp = 0.0 if doppi[ib] else float(gap[ib])
                        if gp < par["apertura_min"] and not doppi[ib] and \
                                abs(Sl[ib] * U0[ib] + Cc[ib] - v1a) > freccia:
                            continue
                        # innesto a T o spalla: un segmento di altra direzione arriva nell'interruzione
                        # oppure la attraversa (muro trasversale)
                        if gp > 0.01 and len(altri):
                            ab = sb.p0 - sa.p1
                            t = np.clip(((altri - sa.p1) @ ab) / max(ab @ ab, 1e-12), 0, 1)
                            dist = np.hypot(*(altri - (sa.p1 + t[:, None] * ab)).T)
                            if (dist < 0.05).any():
                                continue
                            q0, qd = altri[0::2], altri[1::2] - altri[0::2]
                            den = ab[0] * qd[:, 1] - ab[1] * qd[:, 0]
                            w = q0 - sa.p1
                            with np.errstate(divide="ignore", invalid="ignore"):
                                tt = (w[:, 0] * qd[:, 1] - w[:, 1] * qd[:, 0]) / den
                                uu = (w[:, 0] * ab[1] - w[:, 1] * ab[0]) / den
                            if ((np.abs(den) > 1e-12) & (tt > 0) & (tt < 1) & (uu > 0) & (uu < 1)).any():
                                continue
                        pid = np.concatenate([sa.pts, sb.pts])
                        cen, d, t, res = fit_linea(P[pid], e)
                        if np.percentile(np.abs(res), 98) > freccia:
                            continue
                        if gp >= par["apertura_min"]:
                            vm = cen @ n
                            um = cen @ e
                            sl = (d @ n) / (d @ e)
                            esito = testimone((ia, ib), U0, U1, Sl, Cc, U1[ia], U0[ib], sl, vm - sl * um, vivo)
                            if esito == "apertura" or \
                                    (esito == "nessuna" and gp > par["ricostruzione_max_senza_conferma"]):
                                falliti.discard(chiave)     # dipende dalle altre facce: si riprova dopo
                                continue
                        estremi = [sa.p0, sa.p1, sb.p0, sb.p1]
                        sa.ricostr = sa.ricostr + sb.ricostr
                        if gp >= par["ricostruito_alert_min"]:
                            sa.ricostr.append((float(U1[ia]), float(U0[ib])))
                        sa.pts = pid
                        rifit(sa, estremi)
                        telaio(sa)
                        sb.rimosso = True
                        vivo[ib] = False
                        U0[ia], U1[ia], Sl[ia], Cc[ia] = sa.u0, sa.u1, sa.s, sa.c
                        ver[ia] += 1
                        cambiato = riprova = True
                        break
    segs = [s for s in segs if not s.rimosso]
    log(f"  segmenti dopo fusione: {len(segs)}")

    for s in segs:
        s.irregolare = s.rug > par["rugosita_max"]
        # una "faccia" fatta per piu' di meta' di tratti ricostruiti e' una fila di elementi separati
        # (pilastrini, montanti di un pergolato), non un muro
        if sum(ub - ua for ua, ub in s.ricostr) > 0.5 * (s.u1 - s.u0):
            s.irregolare = True
            s.ricostr = []

    # ---- quote: a quali altezze si vede ogni faccia --------------------------
    # MURO: vista alla quota alta e ad almeno un'altra quota (persistente in verticale)
    # SOLO_ALTA: vista solo alla quota alta (trave, cassonetto, controsoffitto...)
    # CANDIDATO: vista alla quota intermedia ma non a quella alta (muro in zona senza quota alta,
    #            oppure armadio, anta, infisso: si decide dopo l'accoppiamento)
    # ARREDO: vista solo alla quota bassa
    for s in segs:
        s.cat = "MURO"
        if not multi:
            continue
        u = P[s.pts] @ E[s.cls]
        nb = int((s.u1 - s.u0) / 0.02) + 3
        b = np.clip(((u - s.u0) / 0.02).astype(int) + 1, 0, nb - 1)
        occ = np.zeros((nq, nb), bool)
        occ[Qi[s.pts], b] = True
        od = occ.copy()
        od[:, 1:] |= occ[:, :-1]
        od[:, :-1] |= occ[:, 1:]
        s.occ = od
        s.lq = od.sum(1) * 0.02
        l2 = float((od.sum(0) >= 2).sum()) * 0.02
        L = max(s.u1 - s.u0, 0.02)
        ha_alta = s.lq[Q_ALTA] >= max(0.10, 0.2 * L)
        if ha_alta and l2 >= min(max(0.15, 0.10 * L), 0.40):
            s.cat = "MURO"
        elif ha_alta:
            s.cat = "SOLO_ALTA"
        else:
            medie = sum(s.lq[k] for k in range(nq) if k != Q_ALTA and k != Q_BASSA)
            s.cat = "CANDIDATO" if medie >= max(0.10, 0.2 * L) else "ARREDO"

    # ---- volume campionato: i muri nascono dalla slice alta, il volume toglie quelli falsi -----
    # Un muro sale fino a un soffitto, oppure continua ben oltre la slice alta. Un macchinario, un
    # armadio o un pannello si fermano prima e sopra di loro, dal lato da cui si vedono, non c'e' soffitto.
    if volume is not None and multi:
        from volume import giudica
        z_alta, z_pav = float(quote[Q_ALTA]), par.get("quota_pavimento")
        if z_pav is None:                       # il piano puo' non essere a quota zero: lo si legge dalla nuvola
            z_pav = volume.pavimento(float(min(quote)))
            log(f"  pavimento a quota {z_pav:.2f} m, la nuvola finisce a quota {volume.cima():.2f} m")
        n_falsi = n_promossi = n_piani = 0

        def _estremi(s):
            e, nn = E[s.cls], N[s.cls]
            return (origine + s.u0 * e + (s.s * s.u0 + s.c) * nn, origine + s.u1 * e + (s.s * s.u1 + s.c) * nn)

        def _sovr(s, t):
            return max(0.0, min(s.u1, t.u1) - max(s.u0, t.u0))

        # Piano principale del muro. Una faccia vista a meta' altezza ma non in alto, che ha sopra di se'
        # (entro 15 cm) una faccia vista in alto, e' lo stesso muro: in alto c'e' una trave, un cassonetto
        # o una fascia che sporge. Comanda il piano che occupa la maggior parte dell'altezza.
        regolare = modo_regolare                        # regole nate sull'edificio regolare: solo in quel modo
        for s in segs:
            if not regolare or s.rimosso or s.cat != "CANDIDATO" or s.u1 - s.u0 < 0.30:
                continue
            um = (s.u0 + s.u1) / 2
            vm = s.s * um + s.c
            sopra = [t for t in segs if t is not s and not t.rimosso and t.cls == s.cls
                     and t.cat in ("MURO", "SOLO_ALTA") and abs(t.s * um + t.c - vm) <= 0.15 and _sovr(s, t) > 0]
            if sum(_sovr(s, t) for t in sopra) < 0.5 * (s.u1 - s.u0):
                continue
            a, b = _estremi(s)
            v = volume.faccia(a, b, float(quote[Q_MEDIA]), z_pav)
            if v["h_su"] - z_pav >= 0.6 * (z_alta - z_pav) and v["cop_giu"] >= 0.5:
                s.cat, s.vol, s.irregolare = "MURO", v, False
                s.principale = True
                n_piani += 1
                for t in sopra:
                    if _sovr(s, t) >= 0.5 * (t.u1 - t.u0):
                        t.rimosso = True

        for s in segs:
            if s.rimosso or s.u1 - s.u0 < 0.30 or getattr(s, "principale", False):
                continue
            if s.irregolare and s.cat not in ("MURO", "SOLO_ALTA"):
                continue
            a, b = _estremi(s)
            if s.cat in ("MURO", "SOLO_ALTA"):
                v = s.vol = volume.faccia(a, b, z_alta, z_pav)
                vero, h_sof = giudica(v, z_alta, par["soffitto_tol"], par["muro_sopra_min"],
                                      sopra_certo=par["muro_sopra_certo"])
                if s.irregolare:
                    # faccia poco regolare (infissi, canaline, mobili addossati): se sale fino al soffitto
                    # ed e' piena sotto la slice alta e' comunque un muro
                    if regolare and vero and (v["cop_giu"] >= 0.40 or v["cop_1m"] >= 0.60):
                        s.irregolare = False
                        s.cat = "MURO"
                        n_promossi += 1
                    continue
                if s.cat == "SOLO_ALTA":
                    if vero and (v["cop_giu"] >= 0.40 or v["cop_1m"] >= 0.60):
                        s.cat = "MURO"                      # vista solo in alto ma continua fino a terra
                        n_promossi += 1
                    continue
            elif s.cat == "CANDIDATO":
                # non si vede alla slice alta: e' un muro solo se li' il soffitto e' piu' basso della slice
                v = s.vol = volume.faccia(a, b, float(quote[Q_MEDIA]), z_pav)
                vero, h_sof = giudica(v, float(quote[Q_MEDIA]), par["soffitto_tol"], 1e9)
                vero = vero and h_sof <= z_alta + 0.05 and v["cop_giu"] >= 0.5
                # oppure la slice alta non la vede (occlusione) ma nel volume sale ben oltre
                vero = vero or v["h_su"] - z_alta >= par["muro_sopra_certo"]
                if vero:
                    s.cat = "MURO"
                    n_promossi += 1
                    continue
            else:
                continue
            if not vero:
                if s.cat == "CANDIDATO":
                    # la stessa parete vista a un'altra quota (zoccolo, rivestimento, fuori piombo):
                    # comanda la slice alta, il doppione si scarta
                    um = (s.u0 + s.u1) / 2
                    vm = s.s * um + s.c
                    sovr = sum(max(0.0, min(s.u1, t.u1) - max(s.u0, t.u0)) for t in segs
                               if t is not s and t.cls == s.cls and t.cat == "MURO" and not t.rimosso
                               and abs(t.s * um + t.c - vm) <= 0.08)
                    if sovr >= 0.5 * (s.u1 - s.u0):
                        s.rimosso = True
                        continue
                s.cat = "FALSO"
                n_falsi += 1
                if s.u1 - s.u0 >= 1.0:
                    sof = f"il soffitto e' a {h_sof:.1f} m" if np.isfinite(h_sof) else "sopra non c'e' soffitto"
                    al.add("MACCHINARIO", (a + b) / 2 - origine,
                           f"Faccia di {s.u1 - s.u0:.2f} m che arriva a quota {v['h_su']:.1f} m ({sof}): "
                           f"macchinario, armadio o parete bassa? Tolta dai muri")
        # Seconda possibilita': una faccia scartata che sta a uno spessore nominale da una faccia di muro
        # e sale fino al soffitto e' l'altra faccia di quel muro.
        nomi_sp = sorted(set(nom_muri.values()))
        n_coppie = 0
        if nomi_sp:
            muri_ok = [m for m in segs if not m.rimosso and m.cat == "MURO" and not m.irregolare]
            for t in segs:
                if t.rimosso or (t.cat == "MURO" and not t.irregolare) or t.u1 - t.u0 < 0.50:
                    continue
                um = (t.u0 + t.u1) / 2
                vt = t.s * um + t.c
                tot = 0.0
                for m in muri_ok:
                    if m.cls != t.cls or m is t:
                        continue
                    d = abs(m.s * um + m.c - vt)
                    if min(abs(d - x) for x in nomi_sp) <= par["tol_spessore"]:
                        tot += _sovr(t, m)
                if tot < 0.5 * (t.u1 - t.u0):
                    continue
                a, b = _estremi(t)
                in_alto = t.lq[Q_ALTA] >= 0.2 * (t.u1 - t.u0)
                zq = z_alta if in_alto else float(quote[Q_MEDIA])
                v = volume.faccia(a, b, zq, z_pav)
                vero, _h = giudica(v, zq, par["soffitto_tol"], par["muro_sopra_min"], sopra_certo=par["muro_sopra_certo"])
                if vero and (in_alto or v["h_su"] - z_pav >= 0.6 * (z_alta - z_pav)):
                    t.cat, t.irregolare, t.vol = "MURO", False, v
                    n_coppie += 1
        log(f"  volume: {n_falsi} facce tolte dai muri, {n_promossi} confermate come muro, "
            f"{n_piani} piani principali scelti a meta' altezza, {n_coppie} seconde facce ritrovate con lo spessore")

    # ---- ortogonalita': i muri sono quasi sempre a 90 gradi tra loro --------------------------
    # telaio ortogonale dell'edificio; una faccia corta vi si aggancia con tolleranza larga, una media
    # con tolleranza stretta, una lunga segue il suo andamento reale
    ang_c = [math.atan2(E[c][1], E[c][0]) for c in range(len(E))]
    svil_c = [sum(s.u1 - s.u0 for s in segs if not s.rimosso and s.cls == c and s.cat == "MURO" and not s.irregolare)
              for c in range(len(E))]
    th0 = ang_c[int(np.argmax(svil_c))]         # comanda la direzione con piu' sviluppo di muri
    scarti = [((a - th0 + math.pi / 4) % (math.pi / 2)) - math.pi / 4 for a in ang_c]
    in_telaio = [abs(r) <= math.radians(5.0) for r in scarti]
    ang_t = [th0 + round((a - th0) / (math.pi / 2)) * (math.pi / 2) if f else a for a, f in zip(ang_c, in_telaio)]
    pend_t = [math.tan(t - a) for t, a in zip(ang_t, ang_c)]

    def orto(c, sl, L):
        if not par["ortogonale"]:
            return sl
        dev = abs(math.degrees(math.atan(sl) - math.atan(pend_t[c])))
        tol = par["orto_tol_corto"] if L <= par["orto_corto"] else \
            par["orto_tol_lungo"] if L <= par["orto_lungo"] else -1.0
        return pend_t[c] if dev <= tol else sl

    for s in segs:
        if s.rimosso:
            continue
        sn = orto(s.cls, s.s, s.u1 - s.u0)
        if sn != s.s:
            um = (s.u0 + s.u1) / 2
            s.c += (s.s - sn) * um          # ruota attorno al punto medio
            s.s = sn

    # fotografia delle facce prima dell'accoppiamento: la ricostruzione per spessori (edificio regolare)
    # riparte da qui, non dalle facce gia' tagliate dalle aperture e spostate dagli spessori
    class _Foto:
        __slots__ = ("cls", "u0", "u1", "s", "c", "cat", "irregolare", "rimosso", "lq", "vol")

    foto = []
    if modo_regolare and par.get("foto_facce", 1):
        for s_ in segs:
            f_ = _Foto()
            for k_ in _Foto.__slots__:
                setattr(f_, k_, getattr(s_, k_, None))
            f_.lq = None if f_.lq is None else list(f_.lq)
            foto.append(f_)

    def e_muro_seg(s):
        return s.cat in ("MURO", "CANDIDATO") and not s.irregolare

    # tratti ricostruiti: a fusione conclusa si verifica se la faccia opposta li conferma
    ricostruiti = []
    for c in range(len(thetas)):
        ids = [i for i, s in enumerate(segs) if s.cls == c and e_muro_seg(s)]
        U0 = np.array([segs[i].u0 for i in ids])
        U1 = np.array([segs[i].u1 for i in ids])
        Sl = np.array([segs[i].s for i in ids])
        Cc = np.array([segs[i].c for i in ids])
        for k, i in enumerate(ids):
            for ua, ub in segs[i].ricostr:
                esito = testimone((k,), U0, U1, Sl, Cc, ua, ub, segs[i].s, segs[i].c)
                ricostruiti.append((segs[i], ua, ub, esito))

    # ---- 6-7. accoppiamento facce e aggancio spessori ---------------------
    tol_s = par["tol_spessore"]

    def aggancia(t):
        """Valore nominale piu' vicino: (nome, valore, agganciato, alternativa ambigua)."""
        if not nom_muri:
            return "NC", t, False, None
        ordn = sorted(nom_muri.items(), key=lambda kv: abs(kv[1] - t))
        nome, val = ordn[0]
        if abs(val - t) > tol_s:
            return "NC", t, False, None
        amb = None
        if len(ordn) > 1 and abs(ordn[1][1] - t) <= tol_s and ordn[1][1] != val \
                and abs(abs(ordn[1][1] - t) - abs(val - t)) < 0.005:
            amb = ordn[1][1]
        return nome, val, True, amb

    coppie = []
    for c in range(len(thetas)):
        ids = [i for i, s in enumerate(segs) if s.cls == c and e_muro_seg(s)]
        if len(ids) < 2:
            continue
        U0 = np.array([segs[i].u0 for i in ids])
        U1 = np.array([segs[i].u1 for i in ids])
        Sl = np.array([segs[i].s for i in ids])
        Cc = np.array([segs[i].c for i in ids])
        Ln = U1 - U0
        # con piu' slice solo un muro certo puo' "stare in mezzo" e impedire un accoppiamento
        # (un telaio di finestra dentro lo spessore non deve nascondere il muro che lo contiene)
        certo = np.array([segs[i].cat == "MURO" for i in ids])
        for a in range(len(ids)):
            A = np.maximum(U0[a], U0)
            B = np.minimum(U1[a], U1)
            ov = B - A
            um = (A + B) / 2
            d = ((Sl * um + Cc) - (Sl[a] * um + Cc[a])) / np.sqrt(1 + ((Sl + Sl[a]) / 2) ** 2)
            ok = (ov >= np.maximum(0.04, 0.3 * np.minimum(Ln[a], Ln))) & \
                 (np.abs(d) >= smin) & (np.abs(d) <= smax)
            ok[: a + 1] = False
            for b in np.flatnonzero(ok):
                # un'altra faccia in mezzo? allora non sono facce opposte dello stesso muro
                ovk = np.minimum(B[b], U1) - np.maximum(A[b], U0)
                vk = Sl * um[b] + Cc
                va, vb = Sl[a] * um[b] + Cc[a], Sl[b] * um[b] + Cc[b]
                lo, hi = min(va, vb), max(va, vb)
                mezzo = (ovk > 0.5 * ov[b]) & (vk > lo + 0.005) & (vk < hi - 0.005) & certo
                mezzo[[a, b]] = False
                if mezzo.any():
                    continue
                # tratto comune molto piu' corto della distanza: sono due spalle di
                # un'apertura, non le facce di un muro (salvo spessore vicino a un nominale)
                tt = abs(d[b])
                if ov[b] < 0.5 * tt and (multi or not any(abs(tt - x) <= tol_s for x in nom_muri.values())):
                    continue
                if multi and ov[b] < 0.20:
                    continue
                w = dict(cls=c, i=ids[a], j=ids[b], a=float(A[b]), b=float(B[b]),
                         um=float(um[b]), t=float(tt), sg=float(np.sign(d[b])))
                w["agganciato"] = aggancia(w["t"])[2]
                coppie.append(w)

    if multi:
        # Prova di occlusione: una faccia senza quota alta (CANDIDATO) accoppiata a un muro certo.
        # Se, dove la si vede, il muro alle stesse quote NON si vede, allora gli sta davanti e lo
        # nasconde: e' un armadio, un'anta, un infisso. Se invece si vedono entrambi alla stessa
        # quota, sono le due facce opposte dello stesso muro.
        def occupazione(sg, a, b):
            nb = max(1, int((b - a) / 0.02))
            idx = np.clip(((a + (np.arange(nb) + 0.5) * 0.02 - sg.u0) / 0.02).astype(int) + 1,
                          0, sg.occ.shape[1] - 1)
            return sg.occ[:, idx]

        buone, scartate = [], []
        for w in coppie:
            si, sj = segs[w["i"]], segs[w["j"]]
            if {si.cat, sj.cat} == {"MURO", "CANDIDATO"}:
                ic = w["i"] if si.cat == "CANDIDATO" else w["j"]
                sc = segs[ic]
                if nq >= 3 and sum(1 for k in range(nq)
                                   if sc.lq[k] >= max(0.10, 0.2 * (sc.u1 - sc.u0))) < 2:
                    # vista a una sola quota accanto a un muro certo: non e' la sua faccia opposta
                    # (la si vedrebbe anche alle altre quote), e' un oggetto vicino al muro
                    scartate.append(ic)
                    continue
                oc = occupazione(sc, w["a"], w["b"])
                om = occupazione(segs[w["j"] if ic == w["i"] else w["i"]], w["a"], w["b"])
                basse = [k for k in range(nq) if k != Q_ALTA]
                visto = oc[basse].any(0)
                nasconde = (oc[basse] & ~om[basse]).any(0) & ~(oc[basse] & om[basse]).any(0)
                if visto.sum() and nasconde.sum() >= 0.7 * visto.sum():
                    scartate.append(ic)
                    continue
            buone.append(w)
        coppie = buone
        con_coppia = {w["i"] for w in coppie} | {w["j"] for w in coppie}
        for ic in scartate:
            if ic not in con_coppia:
                segs[ic].cat = "ARREDO"
        coppie = [w for w in coppie if segs[w["i"]].cat != "ARREDO" and segs[w["j"]].cat != "ARREDO"]
        # fianchi dei mobili: tratti corti senza quota alta che partono dallo spigolo di un arredo
        cambiato = True
        while cambiato:
            cambiato = False
            spigoli = np.array([p_ for sg in segs if sg.cat == "ARREDO" for p_ in (sg.p0, sg.p1)]).reshape(-1, 2)
            if not len(spigoli):
                break
            alb = cKDTree(spigoli)
            for k, sg in enumerate(segs):
                if sg.cat == "CANDIDATO" and sg.u1 - sg.u0 <= 1.0 and \
                        not any(k in (w["i"], w["j"]) for w in coppie) and \
                        (alb.query(sg.p0)[0] <= 0.08 or alb.query(sg.p1)[0] <= 0.08):
                    sg.cat = "ARREDO"
                    cambiato = True
        # direzioni secondarie senza alcun muro certo: ante aperte, mobili ruotati
        for c in range(len(thetas)):
            if sum(sg.u1 - sg.u0 for sg in segs if sg.cls == c and sg.cat == "MURO") < 1.0:
                for sg in segs:
                    if sg.cls == c and sg.cat == "CANDIDATO":
                        sg.cat = "ARREDO"
        coppie = [w for w in coppie if segs[w["i"]].cat != "ARREDO" and segs[w["j"]].cat != "ARREDO"]

    # Una faccia che cade dentro lo spessore di un muro certo (tra le sue due facce) non puo'
    # essere una faccia di muro: e' un telaio, un vetro, un'anta chiusa.
    dentro_muro = set()
    for w in sorted(coppie, key=lambda x: -x["t"]):
        si, sj = segs[w["i"]], segs[w["j"]]
        if w["i"] in dentro_muro or w["j"] in dentro_muro:
            continue
        if not (w["agganciato"] or (si.cat == "MURO" and sj.cat == "MURO")):
            continue
        lo_v = min(si.s * w["um"] + si.c, sj.s * w["um"] + sj.c)
        hi_v = max(si.s * w["um"] + si.c, sj.s * w["um"] + sj.c)
        for k, sk in enumerate(segs):
            if sk.cls != w["cls"] or k in (w["i"], w["j"]) or not e_muro_seg(sk):
                continue
            ovk = min(sk.u1, w["b"]) - max(sk.u0, w["a"])
            if ovk < 0.5 * (sk.u1 - sk.u0):
                continue
            vk = sk.s * ((sk.u0 + sk.u1) / 2) + sk.c
            if lo_v + 0.015 < vk < hi_v - 0.015:
                dentro_muro.add(k)
    for k in dentro_muro:
        segs[k].cat = "ARREDO"
    coppie = [w for w in coppie if w["i"] not in dentro_muro and w["j"] not in dentro_muro]

    # Una faccia ha il pieno da una sola parte: se da un lato forma un muro di spessore
    # nominale, cio' che le sta davanti dall'altro lato e' un elemento interno al locale.
    falsi = set()
    per_seg = {}
    for k, w in enumerate(coppie):
        per_seg.setdefault(w["i"], []).append((k, int(w["sg"])))
        per_seg.setdefault(w["j"], []).append((k, int(-w["sg"])))
    for i, voci in per_seg.items():
        lati = {1: [k for k, l in voci if l == 1], -1: [k for k, l in voci if l == -1]}
        if not lati[1] or not lati[-1]:
            continue
        agg = {l: [k for k in lati[l] if coppie[k]["agganciato"]] for l in (1, -1)}
        if agg[1] and not agg[-1]:
            falsi.update(lati[-1])
        elif agg[-1] and not agg[1]:
            falsi.update(lati[1])
        elif agg[1] and agg[-1]:
            peso = {l: sum(coppie[k]["b"] - coppie[k]["a"] for k in agg[l]) for l in (1, -1)}
            perde = -1 if peso[1] >= peso[-1] else 1
            falsi.update(lati[perde])
            um = (segs[i].u0 + segs[i].u1) / 2
            al.add("FACCIA_AMBIGUA", pt(segs[i], um),
                   "Faccia con spessore nominale su entrambi i lati: tenuto il lato con piu' sviluppo")
    for k in sorted(falsi):
        w = coppie[k]
        for q in (w["i"], w["j"]):
            if all(kk in falsi for kk, _ in per_seg[q]):
                segs[q].interno = True
    coppie = [w for k, w in enumerate(coppie) if k not in falsi]

    # Gruppi di muro: coppie che condividono una faccia e hanno spessore simile formano
    # un solo muro, con un unico asse e uno spessore unico.
    gid = list(range(len(coppie)))

    def radice(x):
        while gid[x] != x:
            gid[x] = gid[gid[x]]
            x = gid[x]
        return x

    def asse_coppia(w):
        si, sj = segs[w["i"]], segs[w["j"]]
        li, lj = si.u1 - si.u0, sj.u1 - sj.u0
        sl = (li * si.s + lj * sj.s) / (li + lj)
        vm = ((si.s * w["um"] + si.c) + (sj.s * w["um"] + sj.c)) / 2
        return sl, vm - sl * w["um"]

    for a in range(len(coppie)):
        for b in range(a + 1, len(coppie)):
            wa, wb = coppie[a], coppie[b]
            if wa["cls"] != wb["cls"] or abs(wa["t"] - wb["t"]) > 0.015:
                continue
            if {wa["i"], wa["j"]} & {wb["i"], wb["j"]}:
                gid[radice(a)] = radice(b)
                continue
            # tratti dello stesso muro separati da un'apertura: assi allineati. Il varco si misura tra
            # le facce (non tra i tratti accoppiati): accanto a un'apertura una delle due puo' mancare
            ea = (min(segs[wa["i"]].u0, segs[wa["j"]].u0), max(segs[wa["i"]].u1, segs[wa["j"]].u1))
            eb = (min(segs[wb["i"]].u0, segs[wb["j"]].u0), max(segs[wb["i"]].u1, segs[wb["j"]].u1))
            varco = max(ea[0], eb[0]) - min(ea[1], eb[1])
            if (multi and varco <= par["apertura_max"]) or \
                    0 < max(wa["a"], wb["a"]) - min(wa["b"], wb["b"]) <= par["apertura_max"]:
                ug = (max(wa["a"], wb["a"]) + min(wa["b"], wb["b"])) / 2
                (s1, c1), (s2, c2) = asse_coppia(wa), asse_coppia(wb)
                if abs((s1 * ug + c1) - (s2 * ug + c2)) <= 0.015:
                    gid[radice(a)] = radice(b)
    gruppi = {}
    for k in range(len(coppie)):
        gruppi.setdefault(radice(k), []).append(k)

    obiettivi = {i: [] for i in range(len(segs))}
    muri = []
    for ks in gruppi.values():
        c = coppie[ks[0]]["cls"]
        e, n = E[c], N[c]
        lo, hi = set(), set()
        for k in ks:
            w = coppie[k]
            (lo if w["sg"] > 0 else hi).add(w["i"])
            (hi if w["sg"] > 0 else lo).add(w["j"])
        if lo & hi:
            lo -= hi
        ulo = np.concatenate([P[segs[i].pts] @ e for i in lo])
        vlo = np.concatenate([P[segs[i].pts] @ n for i in lo])
        uhi = np.concatenate([P[segs[i].pts] @ e for i in hi])
        vhi = np.concatenate([P[segs[i].pts] @ n for i in hi])
        # due rette parallele: v = s*u + c_lo e v = s*u + c_hi
        Am = np.zeros((len(ulo) + len(uhi), 3))
        Am[:len(ulo), 0], Am[:len(ulo), 1] = ulo, 1
        Am[len(ulo):, 0], Am[len(ulo):, 2] = uhi, 1
        sl, c_lo, c_hi = np.linalg.lstsq(Am, np.concatenate([vlo, vhi]), rcond=None)[0]
        kk = math.sqrt(1 + sl * sl)
        t = (c_hi - c_lo) / kk
        nome, tn, agganc, amb = aggancia(t)
        if not agganc and par["arrotonda_fuori_standard"] > 0:
            tn = round(round(t / par["arrotonda_fuori_standard"]) * par["arrotonda_fuori_standard"], 4)
        c_ax = (c_lo + c_hi) / 2
        ua = min(coppie[k]["a"] for k in ks)
        ub = max(coppie[k]["b"] for k in ks)
        svil = sum(coppie[k]["b"] - coppie[k]["a"] for k in ks)
        um = (ua + ub) / 2
        sn = orto(c, sl, ub - ua)
        if sn != sl:
            dc = (sl - sn) * um
            c_ax, c_lo, c_hi, sl = c_ax + dc, c_lo + dc, c_hi + dc, sn
        centro = um * e + (sl * um + c_ax) * n
        m = dict(cls=c, nome=nome, tn=tn, t=t, agganciato=agganc, s_ax=sl, c_ax=c_ax, a=ua, b=ub,
                 centro=centro, coppie=ks, lo=sorted(lo), hi=sorted(hi), c_lo=c_lo, c_hi=c_hi, kk=kk)
        muri.append(m)
        for k in ks:
            coppie[k].update(nome=nome, tn=tn, s_ax=sl, c_ax=c_ax, agganciato=agganc)
        if amb:
            al.add("SPESSORE_AMBIGUO", centro,
                   f"Spessore misurato {t * 100:.1f} cm a meta' tra {tn * 100:.0f} e "
                   f"{amb * 100:.0f} cm: usato {tn * 100:.0f}")
        if not agganc:
            if nom_muri:
                al.add("SPESSORE_FUORI_STANDARD", centro,
                       f"Spessore misurato {t * 100:.1f} cm: nessun valore nominale entro "
                       f"{tol_s * 100:.1f} cm, disegnato {tn * 100:.0f} cm come misura fuori standard")
            else:
                al.add("SPESSORE_FUORI_STANDARD", centro,
                       f"Spessore misurato {t * 100:.1f} cm: nessun valore nominale impostato")
        peggio = 0.0
        for i in lo | hi:
            peggio = max(peggio, abs(segs[i].s - sl) * (segs[i].u1 - segs[i].u0))
        if peggio > par["parallelismo_alert"]:
            al.add("FACCE_NON_PARALLELE", centro,
                   f"Le facce del muro non sono parallele: una diverge di {peggio * 1000:.0f} mm "
                   f"rispetto all'asse comune")
        for i in lo:
            obiettivi[i].append((svil, sl, c_ax - kk * tn / 2, agganc, nome))
        for i in hi:
            obiettivi[i].append((svil, sl, c_ax + kk * tn / 2, agganc, nome))

    for i, s in enumerate(segs):
        ob = obiettivi[i]
        if not ob:
            continue
        s.accoppiato = True
        agg = [o for o in ob if o[3]]
        usa = agg if agg else ob
        s.nome = max(usa, key=lambda o: o[0])[4]
        W = sum(o[0] for o in usa)
        s_n = sum(o[0] * o[1] for o in usa) / W
        c_n = sum(o[0] * o[2] for o in usa) / W
        um = (s.u0 + s.u1) / 2
        vv = [o[1] * um + o[2] for o in usa]
        if max(vv) - min(vv) > par["coerenza_alert"]:
            al.add("SPESSORI_INCOERENTI", pt(s, um),
                   f"La faccia appartiene a muri che chiedono posizioni diverse "
                   f"({(max(vv) - min(vv)) * 1000:.0f} mm): usata la media")
        s.s, s.c = s_n, c_n
    log(f"  muri: {len(muri)}")
    if muri:
        log("  spessori misurati [cm]: " + ", ".join(
            f"{m['t'] * 100:.1f}" + (f"->{m['tn'] * 100:.0f}" if m["agganciato"] else " (non agganciato)")
            for m in sorted(muri, key=lambda m: m["t"])))

    # ---- 8. aperture ------------------------------------------------------
    aperture, spalle_nuove = [], []
    tol_a = par["tol_apertura"]

    def asse(w, u):
        return w["s_ax"] * u + w["c_ax"]

    def aggancia_apertura(g, genere, centro, note):
        """Larghezza nominale piu' vicina tra quelle del genere (PORTA, FINESTRA o None = tutte).
        Fuori tolleranza: misura reale arrotondata, segnalata come fuori standard."""
        cand = {n: v for n, v in nom_ap.items() if genere is None or n.startswith(genere)}
        base = genere or "APERTURA"
        if cand:
            ordn = sorted(cand.items(), key=lambda kv: abs(kv[1] - g))
            if abs(ordn[0][1] - g) <= tol_a:
                if len(ordn) > 1 and ordn[1][1] != ordn[0][1] and abs(ordn[1][1] - g) <= tol_a \
                        and abs(abs(ordn[1][1] - g) - abs(ordn[0][1] - g)) < 0.01:
                    note.append(f"larghezza {g * 100:.1f} cm a meta' tra due nominali")
                return ordn[0][0], ordn[0][1], True
        r = par["arrotonda_fuori_standard"]
        largh = round(round(g / r) * r, 4) if r > 0 else g
        al.add("APERTURA_FUORI_STANDARD", centro,
               f"{base.capitalize()} misurata {g * 100:.1f} cm: nessun nominale entro {tol_a * 100:.0f} cm, "
               f"disegnata {largh * 100:.0f} cm come misura fuori standard")
        return base + "_FUORI_STANDARD", largh, False

    if not multi:
        # una sola slice: l'apertura e' il varco tra due tratti allineati dello stesso muro
        for c in range(len(thetas)):
            muri_c = [w for w in coppie if w["cls"] == c]
            altri = [k for k, s in enumerate(segs)
                     if s.cls != c and diff_ang(thetas[s.cls], thetas[c]) > math.radians(30)]
            if altri:
                Mu = np.array([((segs[k].p0 + segs[k].p1) / 2) @ E[c] for k in altri])
                Mv = np.array([((segs[k].p0 + segs[k].p1) / 2) @ N[c] for k in altri])
                Ml = np.array([segs[k].lung for k in altri])
                EU = np.array([[segs[k].p0 @ E[c], segs[k].p1 @ E[c]] for k in altri])
                EV = np.array([[segs[k].p0 @ N[c], segs[k].p1 @ N[c]] for k in altri])
                Mok = np.array([not segs[k].irregolare for k in altri])

            def innesto(ua, ub, vlo, vhi, t):
                """Nel varco arrivano almeno due facce di muri trasversali: e' un incrocio di muri."""
                if not altri:
                    return False
                dentro = (EU >= ua - 0.06) & (EU <= ub + 0.06) & (EV >= vlo - 0.06) & (EV <= vhi + 0.06)
                return int((dentro.any(1) & (Ml > t + 0.10) & Mok).sum()) >= 2

            def spalla(u, vlo, vhi, t):
                if not altri:
                    return None
                ok = (np.abs(Mu - u) <= 0.08) & (Mv > vlo - 0.03) & (Mv < vhi + 0.03) & (Ml <= t + 0.10)
                ok &= np.array([not segs[k].rimosso for k in altri])
                if not ok.any():
                    return None
                j = np.flatnonzero(ok)[np.abs(Mu[ok] - u).argmin()]
                return altri[j], float(Mu[j])

            for w1 in muri_c:
                w2 = None
                for w in muri_c:
                    if w is w1 or w["a"] < w1["b"] - 0.02:
                        continue
                    ug = (w1["b"] + w["a"]) / 2
                    if abs(asse(w1, ug) - asse(w, ug)) > 0.02 or abs(w1["tn"] - w["tn"]) > 0.02:
                        continue
                    if w2 is None or w["a"] < w2["a"]:
                        w2 = w
                if w2 is None or {w1["i"], w1["j"]} & {w2["i"], w2["j"]}:
                    continue

                def lohi(w):
                    a, b = segs[w["i"]], segs[w["j"]]
                    return (a, b) if a.s * w["um"] + a.c < b.s * w["um"] + b.c else (b, a)

                lo1, hi1 = lohi(w1)
                lo2, hi2 = lohi(w2)
                uL0 = (lo1.u1 + hi1.u1) / 2
                uR0 = (lo2.u0 + hi2.u0) / 2
                vlo = lo1.s * uL0 + lo1.c
                vhi = hi1.s * uL0 + hi1.c
                spL = spalla(uL0, vlo, vhi, w1["tn"])
                spR = spalla(uR0, vlo, vhi, w1["tn"])
                uL = spL[1] if spL else uL0
                uR = spR[1] if spR else uR0
                g = uR - uL
                uc = (uL + uR) / 2
                centro = uc * E[c] + asse(w1, uc) * N[c]
                if g < 0.05 or g > par["apertura_max"]:
                    continue
                if innesto(min(lo1.u1, hi1.u1), max(lo2.u0, hi2.u0), vlo, vhi, w1["tn"]):
                    continue
                if g < par["apertura_min"]:
                    al.add("INTERRUZIONE", centro,
                           f"Interruzione del muro di {g * 100:.0f} cm, inferiore all'apertura minima: verificare")
                    continue
                note = []
                if spL is None or spR is None:
                    note.append("spalla non rilevata")
                if abs((lo2.u0 - lo1.u1) - (hi2.u0 - hi1.u1)) > 0.03:
                    note.append(f"larghezza diversa sulle due facce "
                                f"({(lo2.u0 - lo1.u1) * 100:.0f}/{(hi2.u0 - hi1.u1) * 100:.0f} cm, strombatura?)")
                tipo, largh, agg = aggancia_apertura(g, None, centro, note)
                if note:
                    al.add("APERTURA_INCERTA", centro, "Apertura: " + "; ".join(note))
                a, b = uc - largh / 2, uc + largh / 2
                lo1.u1 = hi1.u1 = a
                lo2.u0 = hi2.u0 = b
                lo1.lock1 = hi1.lock1 = lo2.lock0 = hi2.lock0 = True
                for sp in (spL, spR):
                    if sp:
                        segs[sp[0]].rimosso = True
                spalle_nuove.append((pt(lo1, a), pt(hi1, a)))
                spalle_nuove.append((pt(lo2, b), pt(hi2, b)))
                aperture.append(dict(tipo=tipo, largh=largh, misura=g, agganciata=agg, centro=centro,
                                     soglie=[(pt(lo1, a), pt(lo2, b)), (pt(hi1, a), pt(hi2, b))]))
    else:
        # piu' slice: le facce (continue grazie alla quota alta) vengono ritagliate dove la quota
        # intermedia non le vede e dentro lo spessore del muro compaiono le spalle
        def dilata(o, r):
            out = o.copy()
            for d in range(1, r + 1):
                out[d:] |= o[:-d]
                out[:-d] |= o[d:]
            return out

        for c in range(len(thetas)):
            mc = [m for m in muri if m["cls"] == c]
            if not mc:
                continue
            Uc, Vc = P @ E[c], P @ N[c]
            ordv = np.argsort(Vc)
            Vs = Vc[ordv]
            ua_, ub_ = np.array([sg.p0 @ E[c] for sg in segs]), np.array([sg.p1 @ E[c] for sg in segs])
            va_, vb_ = np.array([sg.p0 @ N[c] for sg in segs]), np.array([sg.p1 @ N[c] for sg in segs])
            scambia = ua_ > ub_
            U0s, U1s = np.where(scambia, ub_, ua_), np.where(scambia, ua_, ub_)
            V0s, V1s = np.where(scambia, vb_, va_), np.where(scambia, va_, vb_)
            gia_trovate = []
            muro_ok = np.array([e_muro_seg(sg) and not sg.rimosso and sg.cls != c for sg in segs])
            muro_par = np.array([e_muro_seg(sg) and not sg.rimosso and sg.cls == c for sg in segs])
            for m in sorted(mc, key=lambda x: -(x["b"] - x["a"])):
                sl, c_lo, c_hi, kk = m["s_ax"], m["c_lo"], m["c_hi"], m["kk"]
                lo_s = [segs[i] for i in m["lo"]]
                hi_s = [segs[i] for i in m["hi"]]
                # si cerca dove le due facce si fronteggiano e, lungo la faccia che prosegue, fino a
                # un'apertura oltre (porta o finestra accanto a un angolo, con una faccia assente)
                a = max(m["a"] - par["apertura_max"], min(sg.u0 for sg in lo_s + hi_s))
                b = min(m["b"] + par["apertura_max"], max(sg.u1 for sg in lo_s + hi_s))
                vv = [sl * a + c_lo, sl * b + c_lo, sl * a + c_hi, sl * b + c_hi]
                idx = ordv[np.searchsorted(Vs, min(vv) - 0.25):np.searchsorted(Vs, max(vv) + 0.25)]
                idx = idx[(Uc[idx] >= a - 0.2) & (Uc[idx] <= b + 0.2)]
                if not len(idx):
                    continue
                u = Uc[idx]
                dv = Vc[idx] - sl * u
                q = Qi[idx]
                u00 = a - 0.2
                nb = int((b - a + 0.4) / 0.01) + 2
                bi = np.clip(((u - u00) / 0.01).astype(int), 0, nb - 1)
                su = {"lo": np.abs(dv - c_lo) <= 0.015, "hi": np.abs(dv - c_hi) <= 0.015}
                dentro = (dv > c_lo + 0.02) & (dv < c_hi - 0.02)

                def occ(mask, k):
                    o = np.zeros(nb, bool)
                    o[bi[mask & (q == k)]] = True
                    return o

                def linee_forti(k):
                    """Linee che attraversano lo spessore del muro alla quota k: molti punti alla stessa
                    ascissa, distribuiti su almeno un quarto dello spessore. Dentro un muro pieno non ce
                    ne possono essere: sono spalle, oppure ante e telai all'interno di un vano."""
                    mk = dentro & (q == k)
                    uk, vk = u[mk], dv[mk]
                    if len(uk) < 5:
                        return []
                    jb = np.clip(((uk - u00) / 0.005).astype(int), 0, 2 * nb - 1)
                    h_ = np.bincount(jb, minlength=2 * nb)
                    vmin = np.full(2 * nb, np.inf)
                    vmax = np.full(2 * nb, -np.inf)
                    np.minimum.at(vmin, jb, vk)
                    np.maximum.at(vmax, jb, vk)
                    hs_ = h_ + np.roll(h_, 1) + np.roll(h_, -1)
                    est_ = np.maximum(np.maximum(vmax, np.roll(vmax, 1)), np.roll(vmax, -1)) - \
                        np.minimum(np.minimum(vmin, np.roll(vmin, 1)), np.roll(vmin, -1))
                    est_[~np.isfinite(est_)] = 0.0
                    j_ = np.flatnonzero((hs_ >= 5) & (est_ >= max(0.04, 0.25 * (c_hi - c_lo))))
                    out = []
                    if not len(j_):
                        return out
                    for grp in np.split(j_, np.flatnonzero(np.diff(j_) > 1) + 1):
                        cc_ = u00 + (grp[h_[grp].argmax()] + 0.5) * 0.005
                        sel = np.abs(uk - cc_) <= 0.01
                        if not sel.any():
                            continue
                        out.append(float(uk[sel].mean()))
                    return out

                sp_med = linee_forti(Q_MEDIA)
                sp_bas = linee_forti(Q_BASSA) if Q_BASSA is not None else []
                # anche la faccia di un muro trasversale che arriva sullo spessore puo' fare da spalla
                # (porta o finestra accanto a un angolo)
                vlo_s = np.minimum(V0s - sl * U0s, V1s - sl * U1s)
                vhi_s = np.maximum(V0s - sl * U0s, V1s - sl * U1s)
                tr = np.flatnonzero(muro_ok & (np.abs(U1s - U0s) < 0.05) & (vhi_s - vlo_s >= 0.15) &
                                    (vlo_s <= c_hi + 0.08) & (vhi_s >= c_lo - 0.08) &
                                    (U0s > a - 0.3) & (U1s < b + 0.3))
                sp_muri = [float((U0s[k_] + U1s[k_]) / 2) for k_ in tr]
                sp_punti = np.array(sorted(sp_med + sp_bas))     # spalle viste nei punti
                sp_muri = np.array(sorted(sp_muri))              # facce di muri trasversali

                def senza_tratti_corti(o, n_min):
                    """Toglie i tratti 'visti' piu' corti di n_min celle (un'anta o una tenda che
                    attraversa la linea della faccia non e' muro)."""
                    out = o.copy()
                    d_ = np.diff(np.concatenate([[0], o.astype(int), [0]]))
                    for s_, e_ in zip(np.flatnonzero(d_ == 1), np.flatnonzero(d_ == -1)):
                        if e_ - s_ < n_min:
                            out[s_:e_] = False
                    return out

                copre, visto, ha_dati = {}, {}, {}
                for lato, facce in (("lo", lo_s), ("hi", hi_s)):
                    # la faccia "dovrebbe esserci" lungo tutto il suo sviluppo, vuoti compresi
                    cv = np.zeros(nb, bool)
                    cv[max(0, int((min(sg.u0 for sg in facce) - u00) / 0.01)):
                       min(nb, int((max(sg.u1 for sg in facce) - u00) / 0.01) + 1)] = True
                    copre[lato] = cv
                    visto[lato] = senza_tratti_corti(dilata(occ(su[lato], Q_MEDIA), 3), 18)
                    ha_dati[lato] = bool(cv.any()) and float(visto[lato][cv].mean()) >= 0.10
                if not any(ha_dati.values()) or len(sp_punti) + len(sp_muri) < 2:
                    continue

                def spalla_vicina(g, g_da, g_a, verso):
                    """Spalla attorno al bordo del vuoto. Nell'ordine: linea vista nei punti (fino a 25 cm
                    verso il muro e 12 cm verso il vano; tra piu' linee la piu' esterna); faccia di un
                    muro trasversale (stessa finestra, la piu' vicina al bordo); prima linea che si
                    incontra entrando nel vuoto. Ritorna (ascissa, origine) con origine 'punti' o 'muro'."""
                    fuori, dentro_ = (0.25, 0.12) if verso < 0 else (0.12, 0.25)
                    ok_ = sp_punti[(sp_punti >= g - fuori) & (sp_punti <= g + dentro_)]
                    if len(ok_):
                        return float(ok_[0] if verso < 0 else ok_[-1]), "punti"
                    ok_ = sp_muri[(sp_muri >= g - (0.25 if verso < 0 else 0.08)) &
                                  (sp_muri <= g + (0.08 if verso < 0 else 0.25))]
                    if len(ok_):
                        return float(ok_[np.abs(ok_ - g).argmin()]), "muro"
                    ok_ = sp_punti[(sp_punti > g_da) & (sp_punti < g_a)]
                    if len(ok_):
                        return float(ok_[0] if verso < 0 else ok_[-1]), "punti"
                    return None

                def tratti(maschera):
                    m_ = maschera.copy()
                    m_[:20] = False
                    m_[nb - 20:] = False
                    d_ = np.diff(np.concatenate([[0], m_.astype(int), [0]]))
                    return [(u00 + st * 0.01 - 0.03, u00 + en * 0.01 + 0.03)
                            for st, en in zip(np.flatnonzero(d_ == 1), np.flatnonzero(d_ == -1))
                            if (en - st) * 0.01 + 0.06 >= par["apertura_min"] - 0.10]

                # Vuoti alla quota intermedia. Principali: nessuna delle facce presenti si vede (apertura
                # passante). Secondari: manca una sola faccia mentre l'altra si vede (infisso a filo di
                # una faccia). In entrambi i casi servono le spalle: un mobile che nasconde non ne ha.
                si_vede = np.zeros(nb, bool)
                coperto = np.zeros(nb, bool)
                for lato in ("lo", "hi"):
                    if ha_dati[lato]:
                        si_vede |= copre[lato] & visto[lato]
                        coperto |= copre[lato]
                candidati = [(g0, g1, True) for g0, g1 in tratti(coperto & ~si_vede)]
                for lato in ("lo", "hi"):
                    if ha_dati[lato]:
                        for g0, g1 in tratti(copre[lato] & ~visto[lato]):
                            if not any(min(g1, x1) - max(g0, x0) > 0.2 for x0, x1, _ in candidati):
                                candidati.append((g0, g1, False))
                trovate = []
                for g0, g1, passante in candidati:
                    sL = spalla_vicina(g0, g0, g1, -1)
                    sR = spalla_vicina(g1, g0, g1, 1)
                    if sL is None or sR is None or sR[0] - sL[0] < par["apertura_min"]:
                        continue
                    if sL[1] == "muro" and sR[1] == "muro":
                        continue        # tra due facce di muri trasversali: e' un innesto, non un'apertura
                    if not passante and (sL[1] == "muro" or sR[1] == "muro"):
                        continue
                    if sR[0] - sL[0] > par["apertura_max"]:
                        continue
                    uc_ = (sL[0] + sR[0]) / 2
                    pc_ = uc_ * E[c] + asse(m, uc_) * N[c]
                    sm_ = np.array(sp_med)
                    if not (len(sm_) and min(np.abs(sm_ - sL[0]).min(), np.abs(sm_ - sR[0]).min()) <= 0.03):
                        # spalle solo alla quota bassa: non arriva alla quota intermedia
                        al.add("APERTURA_INCERTA", pc_,
                               f"Vuoto di {sR[0] - sL[0]:.2f} m nel muro visibile solo alla quota bassa "
                               f"(camino, nicchia, passaggio basso?): non disegnato come apertura")
                        continue
                    if sL[0] < m["a"] - 0.05 or sR[0] > m["b"] + 0.05:
                        # fuori dal tratto in cui le due facce si fronteggiano la fascia del muro e' solo
                        # ipotizzata: se dentro c'e' la faccia di un altro muro, li' questo muro non c'e'
                        dentro_fascia = muro_par & (np.minimum(U1s, sR[0]) - np.maximum(U0s, sL[0]) > 0.3 * (sR[0] - sL[0])) & \
                            ((V0s + V1s) / 2 - sl * (U0s + U1s) / 2 > c_lo + 0.03) & \
                            ((V0s + V1s) / 2 - sl * (U0s + U1s) / 2 < c_hi - 0.03)
                        if dentro_fascia.any():
                            continue
                    trovate.append((sL[0], sR[0], sL[1] == "punti" and sR[1] == "punti"))
                unite = []
                for t_ in sorted(trovate):
                    if not any(min(o_[1], t_[1]) - max(o_[0], t_[0]) > 0.5 * min(o_[1] - o_[0], t_[1] - t_[0])
                               for o_ in unite):
                        unite.append(t_)
                for uL, uR, due_spalle in unite:
                    g = uR - uL
                    uc = (uL + uR) / 2
                    vm_ = asse(m, uc)
                    # la stessa apertura puo' essere vista da due tratti di muro contigui
                    if any(min(uR, x1) - max(uL, x0) > 0.5 * min(g, x1 - x0) and abs(vm_ - xv) < 0.35
                           for x0, x1, xv in gia_trovate):
                        continue
                    gia_trovate.append((uL, uR, vm_))
                    centro = uc * E[c] + vm_ * N[c]
                    note = []
                    b0 = max(0, int((uL + 0.05 - u00) / 0.01))
                    b1 = min(nb, int((uR - 0.05 - u00) / 0.01))
                    genere = None
                    if Q_BASSA is not None and b1 > b0:
                        # sotto il davanzale il muro c'e' (finestra) oppure no (porta)
                        pieno_basso = max(float(occ(su[l_], Q_BASSA)[b0:b1].mean()) for l_ in ("lo", "hi"))
                        sp_m = np.array(sp_med)
                        telaio_ = np.zeros(nb, bool)
                        telaio_[bi[dentro & (q == Q_MEDIA)]] = True
                        if pieno_basso >= 0.5 and (float(telaio_[b0:b1].mean()) < 0.4 or not (
                                len(sp_m) and np.abs(sp_m - uL).min() <= 0.03 and np.abs(sp_m - uR).min() <= 0.03)):
                            # sotto c'e' il muro e alla quota intermedia non ci sono due vere spalle con
                            # un telaio in mezzo: il muro e' solo nascosto (mobile alto, specchio)
                            gia_trovate.pop()
                            continue
                        spalle_basse = any(abs(x - uL) <= 0.06 or abs(x - uR) <= 0.06 for x in sp_bas)
                        if pieno_basso >= 0.5:
                            genere = "FINESTRA"
                            if spalle_basse:
                                note.append("alla quota bassa il muro c'e' ma compaiono anche le spalle: "
                                            "finestra o porta chiusa?")
                        elif spalle_basse:
                            genere = "PORTA"
                        else:
                            note.append("tipo non determinabile (alla quota bassa la zona non si vede)")
                    if genere == "FINESTRA" and m["tn"] <= 0.15:
                        note.append("finestra in un tramezzo sottile: nicchia, passavivande o porta chiusa?")
                    tipo, largh, agg = aggancia_apertura(g, genere, centro, note)
                    if note:
                        al.add("APERTURA_INCERTA", centro, f"{tipo} {largh:.2f}: " + "; ".join(note))
                    A, B = uc - largh / 2, uc + largh / 2
                    for facce in (lo_s, hi_s):
                        for sg in facce:
                            if sg.rimosso or sg.u1 <= A - 0.15 or sg.u0 >= B + 0.15:
                                continue
                            if sg.u0 < A - 0.02 and sg.u1 > B + 0.02:
                                sg.tagli.append((A, B))
                            elif sg.u0 < A - 0.02:
                                sg.u1, sg.lock1 = A, True
                            elif sg.u1 > B + 0.02:
                                sg.u0, sg.lock0 = B, True
                            else:
                                sg.rimosso = True
                    # cio' che sta nel vano (spalle, telai, vetri, ante chiuse) non e' muro
                    propri = set(m["lo"]) | set(m["hi"])
                    for k_ in np.flatnonzero((U0s > uL - 0.08) & (U1s < uR + 0.08) &
                                             (V0s - sl * U0s > c_lo - 0.05) & (V0s - sl * U0s < c_hi + 0.05) &
                                             (V1s - sl * U1s > c_lo - 0.05) & (V1s - sl * U1s < c_hi + 0.05)):
                        if k_ not in propri:
                            segs[k_].rimosso = True
                    vl = lambda x: x * E[c] + (sl * x + m["c_ax"] - kk * m["tn"] / 2) * N[c]
                    vh = lambda x: x * E[c] + (sl * x + m["c_ax"] + kk * m["tn"] / 2) * N[c]
                    spalle_nuove.append((vl(A), vh(A)))
                    spalle_nuove.append((vl(B), vh(B)))
                    aperture.append(dict(tipo=tipo, largh=largh, misura=g, agganciata=agg, centro=centro,
                                         soglie=[(vl(A), vl(B)), (vh(A), vh(B))]))
    log(f"  aperture: {len(aperture)}"
        + ("" if not aperture else " (" + ", ".join(
            f"{sum(1 for x in aperture if x['tipo'].startswith(g_))} {n_}"
            for g_, n_ in (("PORTA", "porte"), ("FINESTRA", "finestre"), ("APERTURA", "di tipo incerto"))) + ")"))

    # ---- linee finali -----------------------------------------------------
    linee = []   # [a, b, layer, lock0, lock1, seg|None]
    for s in segs:
        if s.rimosso:
            continue
        if s.cat == "ARREDO":
            layer = "ARREDI"
        elif s.cat == "FALSO":
            layer = "MACCHINARI"
        elif s.cat == "SOLO_ALTA":
            layer = "ELEMENTI_ALTI"
        elif s.irregolare:
            layer = "LINEE_INCERTE"
        elif s.interno and not s.accoppiato:
            layer = "ELEMENTI_INTERNI"
        else:
            layer = "MURI"
        pezzi = [(s.u0, s.u1)]
        for A, B in sorted(s.tagli):
            nuovi = []
            for x0, x1 in pezzi:
                if B <= x0 or A >= x1:
                    nuovi.append((x0, x1))
                    continue
                if A - x0 > 0.01:
                    nuovi.append((x0, A))
                if x1 - B > 0.01:
                    nuovi.append((B, x1))
            pezzi = nuovi
        for x0, x1 in pezzi:
            linee.append([pt(s, x0), pt(s, x1), layer,
                          s.lock0 if x0 == s.u0 else True, s.lock1 if x1 == s.u1 else True, s])
    for pa, pb in spalle_nuove:
        linee.append([pa, pb, "MURI", True, True, None])

    # ---- geometria non vettorializzata: linee incerte, cerchi, gruppi ------
    def residui(lista):
        camp = []
        for l in lista:
            L = float(np.hypot(*(l[1] - l[0])))
            k = max(2, int(L / 0.01) + 1)
            camp.append(l[0] + np.linspace(0, 1, k)[:, None] * (l[1] - l[0]))
        if not camp:
            return np.arange(len(P))
        dist, _ = cKDTree(np.vstack(camp)).query(P)
        ok = (dist > 0.03) & ~in_cerchio
        if multi:
            ok &= Qi == Q_ALTA      # cio' che resta alle quote basse e' arredo: non si segnala
        return np.flatnonzero(ok)

    resto = residui(linee)
    lim_linea = 1.0 if multi else par["linea_incerta_min"]
    lim_gruppo = 0.50 if multi else 0.25
    if len(resto) >= 2:
        R = P[resto]
        cp = cKDTree(R).query_pairs(0.04, output_type="ndarray")
        g = coo_matrix((np.ones(len(cp)), (cp[:, 0], cp[:, 1])), shape=(len(R), len(R)))
        _, lab = connected_components(g, directed=False)
        ordine = np.argsort(lab, kind="stable")
        for gruppo in np.split(ordine, np.flatnonzero(np.diff(lab[ordine])) + 1):
            if len(gruppo) < 12:
                continue
            q = R[gruppo]
            diag = float(np.hypot(*np.ptp(q, axis=0)))
            if diag < 0.08:
                continue
            esito = None if multi else prova_cerchio(q)
            if esito:
                cerchi.append(esito)
                al.add("ELEMENTO_CIRCOLARE", esito[0], f"Elemento circolare di diametro {2 * esito[1] * 100:.0f} cm "
                                                       f"(pilastro tondo, tubo o pluviale?)")
                continue
            # linea incerta: gruppo allungato ma troppo irregolare per essere una faccia
            cen, d, t, res = fit_linea(q, np.array([1.0, 0.0]))
            L = float(t.max() - t.min())
            spess = float(np.percentile(np.abs(res), 95))
            if L >= lim_linea and spess <= 0.06 and L >= 10 * spess:
                linee.append([cen + t.min() * d, cen + t.max() * d, "LINEE_INCERTE", False, False, None])
            elif diag >= lim_gruppo:
                if multi:
                    al.add("OGGETTO_ALTO", q.mean(0),
                           f"Gruppo di punti non vettorializzato alla quota {quote[Q_ALTA]:.2f} "
                           f"(ingombro {diag:.2f} m): lampada, tenda, soffitto ribassato?")
                else:
                    al.add("NON_VETTORIALIZZATO", q.mean(0),
                           f"Gruppo di punti non vettorializzato (ingombro {diag:.2f} m): "
                           f"curva, arredo o infisso?")

    # unione dei tratti incerti allineati (compresi i piccoli segmenti isolati che ne fanno parte)
    def e_candidato(l):
        if l[2] == "LINEE_INCERTE":
            return True
        sg = l[5]
        return l[2] == "MURI" and sg is not None and not sg.accoppiato and np.hypot(*(l[1] - l[0])) < 1.0

    cand = [i for i, l in enumerate(linee) if e_candidato(l)]
    capo = {i: i for i in cand}
    WA = np.array([l[0] for l in linee if l[2] == "MURI"]).reshape(-1, 2)
    WD = np.array([l[1] - l[0] for l in linee if l[2] == "MURI"]).reshape(-1, 2)

    def attraversa_muro(p, q):
        r = q - p
        den = r[0] * WD[:, 1] - r[1] * WD[:, 0]
        w = WA - p
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (w[:, 0] * WD[:, 1] - w[:, 1] * WD[:, 0]) / den
            u = (w[:, 0] * r[1] - w[:, 1] * r[0]) / den
        return bool(((np.abs(den) > 1e-12) & (t > 0) & (t < 1) & (u > 0) & (u < 1)).any())

    def rad(x):
        while capo[x] != x:
            capo[x] = capo[capo[x]]
            x = capo[x]
        return x

    for ia, a in enumerate(cand):
        la = linee[a]
        da = la[1] - la[0]
        La = max(np.hypot(*da), 1e-9)
        for b in cand[ia + 1:]:
            lb = linee[b]
            if la[2] != "LINEE_INCERTE" and lb[2] != "LINEE_INCERTE":
                continue
            db = lb[1] - lb[0]
            Lb = max(np.hypot(*db), 1e-9)
            if abs(da[0] * db[1] - da[1] * db[0]) / (La * Lb) > 0.10:
                continue
            lunga, corta = (la, lb) if La >= Lb else (lb, la)
            dl = (lunga[1] - lunga[0]) / max(La, Lb)
            nl = np.array([-dl[1], dl[0]])
            if max(abs((corta[0] - lunga[0]) @ nl), abs((corta[1] - lunga[0]) @ nl)) > 0.08:
                continue
            dmin, pa, pb = min(((np.hypot(*(x - y)), x, y) for x in la[:2] for y in lb[:2]),
                               key=lambda v: v[0])
            if attraversa_muro(pa, pb):
                continue
            ta = sorted([(la[0] - lunga[0]) @ dl, (la[1] - lunga[0]) @ dl])
            tb = sorted([(lb[0] - lunga[0]) @ dl, (lb[1] - lunga[0]) @ dl])
            if dmin < 0.5 or min(ta[1], tb[1]) > max(ta[0], tb[0]):
                capo[rad(a)] = rad(b)
    fam = {}
    for i in cand:
        fam.setdefault(rad(i), []).append(i)
    via = set()
    for membri in fam.values():
        if len(membri) < 2:
            continue
        camp = []
        for i in membri:
            l = linee[i]
            k = max(2, int(np.hypot(*(l[1] - l[0])) / 0.02) + 1)
            camp.append(l[0] + np.linspace(0, 1, k)[:, None] * (l[1] - l[0]))
        q = np.vstack(camp)
        cen, d, t, res = fit_linea(q, linee[membri[0]][1] - linee[membri[0]][0])
        via.update(membri)
        linee.append([cen + t.min() * d, cen + t.max() * d, "LINEE_INCERTE", False, False, None])
    linee = [l for i, l in enumerate(linee) if i not in via]

    # ---- 9. chiusura angoli ----------------------------------------------
    n = len(linee)
    A = np.array([l[0] for l in linee]).reshape(-1, 2)
    B = np.array([l[1] for l in linee]).reshape(-1, 2)
    Dq = B - A
    Lq = np.maximum(np.hypot(Dq[:, 0], Dq[:, 1]), 1e-9)
    est = par["estensione_max"]
    est2 = par["estensione_angolo_max"]
    est3 = par["lato_ricostruito_max"]
    nuovo = [[None, None] for _ in range(n)]
    conn = np.zeros((n, 2), bool)
    e_muro = np.array([l[2] == "MURI" for l in linee], bool)
    fermo = np.array([l[2] in ("ARREDI", "ELEMENTI_ALTI", "MACCHINARI") for l in linee], bool)
    conn[fermo] = True

    def incroci(i, fine):
        d = Dq[i] / Lq[i]
        Ept = B[i] if fine else A[i]
        do = d if fine else -d
        den = do[0] * Dq[:, 1] - do[1] * Dq[:, 0]
        valido = np.abs(den) > 0.34 * Lq
        valido[i] = False
        valido &= e_muro if e_muro[i] else ~fermo
        R = A - Ept
        with np.errstate(divide="ignore", invalid="ignore"):
            lam = (R[:, 0] * Dq[:, 1] - R[:, 1] * Dq[:, 0]) / den
            tau = (R[:, 0] * do[1] - R[:, 1] * do[0]) / den
        return Ept, do, lam, tau, valido

    def raggio(i, fine):
        """Estremo e direzione di prolungamento; per i segmenti corti vale la direzione dominante."""
        d = Dq[i] / Lq[i]
        sg = linee[i][5]
        if Lq[i] < 0.5 and sg is not None:
            e = E[sg.cls]
            d = e if d @ e >= 0 else -e
        return (B[i] if fine else A[i]), (d if fine else -d)

    def libero(p, q, escl):
        """Il tratto p-q non attraversa altre linee di muro."""
        r = q - p
        sx = Dq
        den = r[0] * sx[:, 1] - r[1] * sx[:, 0]
        w = A - p
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (w[:, 0] * sx[:, 1] - w[:, 1] * sx[:, 0]) / den
            u = (w[:, 0] * r[1] - w[:, 1] * r[0]) / den
        tocca = (np.abs(den) > 1e-12) & (t > 0.02) & (t < 0.98) & (u > 0.0) & (u < 1.0) & e_muro
        tocca[list(escl)] = False
        return not tocca.any()

    for i in range(n):
        for fine in (0, 1):
            if linee[i][3 + fine]:
                conn[i, fine] = True

    def accorcio(i):
        """Si puo' allungare fino a 'est', ma accorciare solo di poco (mai annullare il segmento)."""
        return min(est, 0.3 * Lq[i])

    # fase A: angoli tra due estremi di muro vicini (si muovono entrambi sull'intersezione)
    estr = [(i, f) for i in range(n) for f in (0, 1) if e_muro[i] and not conn[i, f]]
    if len(estr) > 1:
        Pe = np.array([B[i] if f else A[i] for i, f in estr])
        cand = []
        for a, b in cKDTree(Pe).query_pairs(2.5 * est):
            (i, fi), (j, fj) = estr[a], estr[b]
            if i == j:
                continue
            di = (Dq[i] / Lq[i]) * (1 if fi else -1)
            dj = (Dq[j] / Lq[j]) * (1 if fj else -1)
            den = di[0] * dj[1] - di[1] * dj[0]
            if abs(den) < 0.34:
                continue
            w = Pe[b] - Pe[a]
            li = (w[0] * dj[1] - w[1] * dj[0]) / den
            lj = (w[0] * di[1] - w[1] * di[0]) / den
            if -accorcio(i) <= li <= min(est, max(Lq[i], 0.03)) and -accorcio(j) <= lj <= min(est, max(Lq[j], 0.03)):
                cand.append((max(abs(li), abs(lj)), i, fi, j, fj, Pe[a] + li * di))
        for costo, i, fi, j, fj, X in sorted(cand, key=lambda x: x[0]):
            if conn[i, fi] or conn[j, fj]:
                continue
            nuovo[i][fi] = nuovo[j][fj] = X
            conn[i, fi] = conn[j, fj] = True
    # fase B: estremo che arriva sul corpo di un'altra linea (innesto a T);
    # prima le linee di muro, poi le altre (che possono agganciarsi anche ai muri)
    for i in sorted(range(n), key=lambda k: not e_muro[k]):
        for fine in (0, 1):
            if conn[i, fine]:
                continue
            Ept, do, lam, tau, valido = incroci(i, fine)
            fuori = (est if not e_muro[i] else 0.02) / Lq
            v = valido & (lam <= est) & (lam >= -accorcio(i)) & (tau >= -fuori) & (tau <= 1 + fuori)
            if v.any():
                j = np.flatnonzero(v)[np.abs(lam[v]).argmin()]
                X = Ept + lam[j] * do
                nuovo[i][fine] = X
                conn[i, fine] = True
                # una linea incerta che arriva oltre l'estremo libero di un muro: si chiude anche il muro
                if not e_muro[i] and e_muro[j] and not 0 <= tau[j] <= 1:
                    fj = 1 if tau[j] > 1 else 0
                    if not conn[j, fj] and not linee[j][3 + fj]:
                        nuovo[j][fj] = X
                        conn[j, fj] = True
    # angoli e lati ricostruiti: due estremi liberi che si incontrano prolungando le linee
    incerta = np.array([l[2] == "LINEE_INCERTE" for l in linee], bool)
    liberi = [(i, f) for i in range(n) for f in (0, 1) if not conn[i, f] and (e_muro[i] or incerta[i])]
    cand = []
    for a, (i, fi) in enumerate(liberi):
        Ei, di = raggio(i, fi)
        for j, fj in liberi[a + 1:]:
            if j == i or (incerta[i] and incerta[j]):
                continue
            Ej, dj = raggio(j, fj)
            den = di[0] * dj[1] - di[1] * dj[0]
            if abs(den) < 0.34:
                continue
            w = Ej - Ei
            li = (w[0] * dj[1] - w[1] * dj[0]) / den
            lj = (w[0] * di[1] - w[1] * di[0]) / den
            lim = est2 if (incerta[i] or incerta[j]) else est3
            if not (-est <= li <= lim and -est <= lj <= lim):
                continue
            # un segmento corto si prolunga oltre la propria lunghezza solo se e' gia' legato all'altro capo
            if (li > Lq[i] and not conn[i, 1 - fi]) or (lj > Lq[j] and not conn[j, 1 - fj]):
                continue
            X = Ei + li * di
            if max(li, lj) > est2 and (min(li, lj) > est2 or not libero(Ei, X, (i, j)) or not libero(Ej, X, (i, j))):
                continue
            cand.append((max(li, lj), i, fi, j, fj, X, incerta[i] or incerta[j]))
    for costo, i, fi, j, fj, X, inc in sorted(cand, key=lambda x: x[0]):
        if conn[i, fi] or conn[j, fj]:
            continue
        nuovo[i][fi] = nuovo[j][fj] = X
        conn[i, fi] = conn[j, fj] = True
        if inc:
            continue
        if costo > est2:
            al.add("LATO_RICOSTRUITO", X, f"Angolo chiuso prolungando una linea di {costo:.2f} m senza punti: "
                                          f"lato ipotizzato, da verificare")
        elif costo > est:
            al.add("ANGOLO_RICOSTRUITO", X, f"Angolo ricostruito prolungando le linee di {costo * 100:.0f} cm")
    # estremo libero che prolungato incontra il corpo di un'altra linea
    for i, fi in liberi:
        if conn[i, fi] or not e_muro[i]:
            continue
        Ept, do, lam, tau, valido = incroci(i, fi)
        lim = est2 if (conn[i, 1 - fi] or Lq[i] >= est2) else min(est2, Lq[i])
        v = valido & (lam > 0) & (lam <= lim) & (tau >= -est / Lq) & (tau <= 1 + est / Lq)
        if v.any():
            j = np.flatnonzero(v)[lam[v].argmin()]
            nuovo[i][fi] = Ept + lam[j] * do
            conn[i, fi] = True
            al.add("ANGOLO_RICOSTRUITO", nuovo[i][fi],
                   f"Linea prolungata di {lam[j] * 100:.0f} cm fino alla linea vicina")
    # estremi vicini di segmenti quasi collineari
    estremi = np.vstack([A, B]) if n else np.zeros((0, 2))
    te = cKDTree(estremi) if n else None
    for i in range(n):
        for fine in (0, 1):
            if conn[i, fine]:
                continue
            k = i + fine * n
            for j in te.query_ball_point(estremi[k], 0.03):
                if j % n != i and e_muro[j % n] == e_muro[i] and not fermo[j % n]:
                    nuovo[i][fine] = (estremi[k] + estremi[j]) / 2
                    conn[i, fine] = True
                    break
    for i in range(n):
        for fine in (0, 1):
            if nuovo[i][fine] is not None:
                linee[i][fine] = nuovo[i][fine]

    # ---- 10. alert sulle linee --------------------------------------------
    for sg, ua, ub, esito in ricostruiti:
        if sg.irregolare or (sg.interno and not sg.accoppiato) or sg.rimosso:
            continue
        nota = {"continua": ", confermata dalla faccia opposta continua",
                "apertura": ": anche la faccia opposta e' interrotta, possibile apertura",
                "nessuna": " senza faccia opposta di conferma: possibile apertura"}[esito]
        al.add("TRATTO_CONFERMATO" if esito == "continua" else "TRATTO_RICOSTRUITO", pt(sg, (ua + ub) / 2),
               f"Faccia ricostruita su {ub - ua:.2f} m senza punti{nota}")
    visti = set()
    if multi:
        # monconi corti con un capo libero e senza faccia opposta: sporgenze (termosifoni, mensole,
        # telai), non muri
        for i, l in enumerate(linee):
            s = l[5]
            if l[2] == "MURI" and s is not None and not s.accoppiato and not conn[i].all() and \
                    float(np.hypot(*(l[1] - l[0]))) < 0.30:
                l[2] = "ARREDI"
    for i, l in enumerate(linee):
        s = l[5]
        L = float(np.hypot(*(l[1] - l[0])))
        medio = (l[0] + l[1]) / 2
        if l[2] == "ARREDI":
            continue
        if l[2] == "ELEMENTI_ALTI":
            if L >= 1.0:
                al.add("ELEMENTO_ALTO", medio,
                       f"Linea di {L:.2f} m vista solo alla quota {quote[Q_ALTA]:.2f} (trave, cassonetto, "
                       f"controsoffitto, oppure muro nascosto piu' in basso): non trattata come muro")
            continue
        if l[2] == "LINEE_INCERTE":
            if not multi or L >= 1.0:
                al.add("LINEA_INCERTA", medio,
                       f"Linea di {L:.2f} m tracciata su punti dispersi o su elementi separati "
                       f"(tenda, siepe, fila di pilastrini?): non trattata come muro, da verificare")
            continue
        if s is None:
            continue
        if s.interno and not s.accoppiato:
            if not multi or L >= 0.5:
                al.add("ELEMENTO_INTERNO", medio,
                       f"Linea di {L:.2f} m davanti a una parete (cassonetto, arredo, infisso?): non e' un muro")
            continue
        primo = id(s) not in visti
        visti.add(id(s))
        if primo and s.dev > par["dev_alert"] * (1.5 if multi else 1.0):
            al.add("NON_RETTILINEO", medio,
                   f"Faccia poco rettilinea: scarto fino a {s.dev * 1000:.0f} mm dalla retta")
        if primo and multi and s.cat == "CANDIDATO" and L >= 0.5 and \
                sum(1 for k in range(nq) if s.lq[k] >= max(0.10, 0.2 * (s.u1 - s.u0))) < 2:
            al.add("MURO_UNA_QUOTA", medio,
                   f"Faccia di {L:.2f} m vista a una sola quota: trattata come muro, da verificare")
        if not s.accoppiato:
            if L > 2 * (s.u1 - s.u0) + 0.3:
                pass    # linea in gran parte ipotizzata: e' gia' segnalata come lato ricostruito
            elif L >= par["faccia_singola_min"]:
                if primo:
                    al.add("FACCIA_SINGOLA", medio,
                           f"Faccia di {L:.2f} m senza faccia opposta: spessore non misurabile")
            elif not conn[i].any():
                al.add("ELEMENTO_ISOLATO", medio,
                       f"Segmento isolato di {L * 100:.0f} cm (arredo, infisso o rumore?)")
                continue
        for fine in (0, 1):
            if not conn[i, fine]:
                al.add("ESTREMO_LIBERO", l[fine], "Estremo non collegato ad altre linee")

    resto = residui(linee)
    assi = []
    for m in muri:
        e, nn = E[m["cls"]], N[m["cls"]]
        assi.append((m["a"] * e + asse(m, m["a"]) * nn, m["b"] * e + asse(m, m["b"]) * nn,
                     m["nome"], m["tn"], m["t"], m["agganciato"]))

    # ---- edificio regolare: i muri si ricostruiscono dagli spessori del questionario
    rc = None
    if modo_regolare:
        import ricostruisci as _rc
        _vol = None
        if volume is not None:
            from volume import giudica as _giudica
            _za = float(quote[Q_ALTA])
            _zp = par.get("quota_pavimento")
            _zp = volume.pavimento(float(min(quote))) if _zp is None else _zp

            def _sale(pa, pb):
                v = volume.faccia(origine + pa, origine + pb, _za, _zp)
                vero, _h = _giudica(v, _za, par["soffitto_tol"], par["muro_sopra_min"], sopra_certo=par["muro_sopra_certo"])
                if vero and v["cop_1m"] >= 0.5:
                    return True
                # in alto puo' esserci un cassonetto o una veletta: basta che la faccia occupi quasi tutta l'altezza
                v = volume.faccia(origine + pa, origine + pb, float(quote[Q_MEDIA]), _zp)
                return bool(v["cop_giu"] >= 0.5 and v["h_su"] - _zp >= 0.7 * (_za - _zp))
            _vol = dict(volume=volume, origine=origine, z_pav=_zp, z_alta=_za, sale=_sale)
        rc = _rc.ricostruisci(foto or segs, E, N, P, Qi, Q_ALTA, Q_MEDIA, Q_BASSA, par, nom_muri, nom_ap, log, vol=_vol)
        linee = [l for l in linee if l[2] != "MURI"] + [(a, b, "MURI", False, False, None) for a, b in rc["linee"]]
        aperture = rc["aperture"]
        chiusi_pt = []
    else:
        # ---- facciate modulari
        linee, aperture = regolarizza_moduli(linee, aperture, E, ang_t, par, al, log,
                                             q_media=Q_MEDIA if multi and nq >= 3 else None)

        # ---- chiusura finale degli spigoli
        linee, chiusi_pt = chiudi_spigoli(linee, P, par, al, q_alta=Q_ALTA if multi else None, log=log)

    # ---- riseghe: si evidenziano, non si interpretano
    pieno = {}
    for m in muri:
        for i in m["lo"]:
            pieno[id(segs[i])] = N[m["cls"]]
        for i in m["hi"]:
            pieno[id(segs[i])] = -N[m["cls"]]
    riseghe = rc["riseghe"] if rc else trova_riseghe(linee, par["risega_min"], par["risega_max"], pieno=pieno)
    for r in riseghe:
        if r["tipo"] == "SPORGENZA":
            al.add("RISEGA", r["centro"],
                   f"Tratto di {r['largh'] * 100:.0f} cm sfalsato di {r['scarto'] * 100:.0f} cm rispetto alla parete "
                   f"(pilastro, lesena, canna fumaria o nicchia?): decide il tecnico")
        else:
            al.add("RISEGA", r["centro"],
                   f"Risega di {r['scarto'] * 100:.1f} cm tra due tratti della stessa parete "
                   f"(pilastro, cambio di spessore, mazzetta?): decide il tecnico")

    if rc:      # spalle delle aperture e testate dei muri non hanno mai punti: non si segnalano, e nemmeno i ritagli
        senza_punti, fuori_nuvola = controlla_muri(
            linee, P, dict(par, controllo_min=max(par["controllo_min"], 0.20)),
            lung_min=max(nom_muri.values()) + 0.07)
    else:
        senza_punti, fuori_nuvola = controlla_muri(linee, P, par)
    log(f"  controllo sulla nuvola: {len(senza_punti)} tratti senza punti, {len(fuori_nuvola)} tratti scostati")

    return dict(origine=origine, P=P, Qi=Qi, quote=quote, resto=resto, linee=linee, aperture=aperture,
                senza_punti=senza_punti, fuori_nuvola=fuori_nuvola,
                assi=assi, cerchi=cerchi, cerchi_oggetti=cerchi_oggetti, coppie=coppie,
                alert=[a for a in al.compatta() if not (a[0] == "ESTREMO_LIBERO" and len(chiusi_pt) and float(
                    np.min(np.linalg.norm(np.array(chiusi_pt) - a[1], axis=1))) <= 0.03)],
                polilinee=unisci_polilinee(linee), muri=muri, riseghe=riseghe, ricostruzione=rc)


def regolarizza_moduli(linee, aperture, E, ang_t, par, al, log=print, q_media=None):
    """Facciate modulari: quando le aperture di un fronte si ripetono a passo costante il modulo e'
    lo stesso per tutta la facciata e per quella opposta. Le aperture vengono portate sul reticolo
    e alla stessa larghezza, quelle mancanti vengono create (con alert), e i vertici che si ripetono
    a ogni modulo (spigoli di lesene e pilastri) vengono allineati alla stessa posizione."""
    if not par.get("moduli") or len(aperture) < 3:
        return linee, aperture
    L = [[np.array(l[0], float), np.array(l[1], float)] + list(l[2:]) for l in linee]
    AP = [dict(ap) for ap in aperture]
    for ap in AP:
        ap["soglie"] = [[np.array(a, float), np.array(b, float)] for a, b in ap["soglie"]]

    def telaio(c):
        e = np.array([math.cos(ang_t[c]), math.sin(ang_t[c])])
        return e, np.array([-e[1], e[0]])

    info = []
    for ap in AP:
        if not ap["soglie"]:
            info.append(None)
            continue
        pts = np.array([p for ab in ap["soglie"] for p in ab])
        d = max((b - a for a, b in ap["soglie"]), key=lambda x: float(np.linalg.norm(x)))
        c = int(np.argmax([abs(float(d @ telaio(k)[0])) for k in range(len(ang_t))]))
        e, n = telaio(c)
        u, v = pts @ e, pts @ n
        info.append(dict(c=c, uL=float(u.min()), uR=float(u.max()), v=float((v.min() + v.max()) / 2),
                         sp=float(v.max() - v.min()), gen=ap["tipo"].split("_")[0]))

    # ---- facciate: aperture dello stesso genere sulla stessa retta, a passo costante
    facciate = []
    for c in range(len(ang_t)):
        for gen in ("FINESTRA", "PORTA"):
            ids = sorted([i for i, f in enumerate(info) if f and f["c"] == c and f["gen"] == gen],
                         key=lambda i: info[i]["v"])
            gruppi, cur = [], []
            for i in ids:
                if cur and info[i]["v"] - info[cur[-1]]["v"] > 0.30:
                    gruppi.append(cur)
                    cur = []
                cur.append(i)
            if cur:
                gruppi.append(cur)
            for g in gruppi:
                if len(g) < 3:
                    continue
                wm = float(np.median([info[i]["uR"] - info[i]["uL"] for i in g]))
                reg = sorted([i for i in g if abs(info[i]["uR"] - info[i]["uL"] - wm) <= 0.35],
                             key=lambda i: info[i]["uL"])
                if len(reg) < 3:
                    continue
                cu = np.array([(info[i]["uL"] + info[i]["uR"]) / 2 for i in reg])
                p0 = float(np.median(np.diff(cu)))
                if p0 < max(1.0, 1.2 * wm):
                    continue
                K = np.round((cu - cu[0]) / p0).astype(int)
                if len(set(K.tolist())) < len(K):
                    continue
                p, c0 = np.polyfit(K, cu, 1)
                ok = np.abs(cu - (c0 + K * p)) <= 0.30
                if ok.sum() < 3:
                    continue
                reg = [i for i, o in zip(reg, ok) if o]
                cu, K = cu[ok], K[ok]
                p, c0 = np.polyfit(K, cu, 1)
                vv = np.array([info[i]["v"] for i in reg])
                sf, cf = np.polyfit(cu, vv, 1) if np.ptp(cu) > 1.0 else (0.0, float(vv.mean()))
                facciate.append(dict(c=c, gen=gen, tutti=g, reg=reg, p=float(p), c0=float(c0), sf=float(sf),
                                     cf=float(cf), sp=float(np.median([info[i]["sp"] for i in reg]))))

    usate = set()
    for ia in range(len(facciate)):
        if ia in usate:
            continue
        fa = facciate[ia]
        fam = [ia]
        usate.add(ia)
        for ib in range(ia + 1, len(facciate)):
            fb = facciate[ib]
            if ib in usate or fb["c"] != fa["c"] or fb["gen"] != fa["gen"] or abs(fb["p"] - fa["p"]) > 0.03 * fa["p"]:
                continue
            dphi = ((fb["c0"] - fa["c0"] + fa["p"] / 2) % fa["p"]) - fa["p"] / 2
            if abs(dphi) <= 0.30:
                fam.append(ib)
                usate.add(ib)
        c = fa["c"]
        e, n = telaio(c)
        cu_all, K_all = [], []
        for f in fam:
            for i in facciate[f]["reg"]:
                u = (info[i]["uL"] + info[i]["uR"]) / 2
                cu_all.append(u)
                K_all.append(int(round((u - fa["c0"]) / fa["p"])))
        p, c0 = (float(x) for x in np.polyfit(K_all, cu_all, 1))
        Kmin, Kmax = min(K_all), max(K_all)
        nmod = Kmax - Kmin + 1
        w = round(float(np.median([AP[i]["largh"] for f in fam for i in facciate[f]["reg"]])), 2)
        create = uniformate = 0
        per_fac = []
        morti, via = set(), set()
        for f in fam:
            F = facciate[f]
            sp = F["sp"]

            def t(u, F=F):
                return F["sf"] * u + F["cf"]

            def pos(u, vr, t=t):
                return u * e + (t(u) + vr) * n

            ua, ub = c0 + (Kmin - 0.5) * p - 0.2, c0 + (Kmax + 0.5) * p + 0.2
            cand = []           # [contenitore, indice, u, v relativo, nuovo u, nuovo v]
            for l in L:
                if l[2] != "MURI":
                    continue
                for k in (0, 1):
                    u, v = float(l[k] @ e), float(l[k] @ n)
                    if ua <= u <= ub and abs(v - t(u)) <= sp / 2 + 0.9:
                        cand.append([l, k, u, v - t(u), None, None])
            for i in F["tutti"]:
                for sg in AP[i]["soglie"]:
                    for k in (0, 1):
                        u, v = float(sg[k] @ e), float(sg[k] @ n)
                        cand.append([sg, k, u, v - t(u), None, None])
            # aperture regolari: centro sul reticolo, larghezza del modulo
            presenti = set()
            vani = []
            for i in F["reg"]:
                fi = info[i]
                K = int(round(((fi["uL"] + fi["uR"]) / 2 - c0) / p))
                cl = c0 + K * p
                presenti.add(K)
                vani.append((cl - w / 2, cl + w / 2))
                for q in cand:
                    if abs(q[3]) <= sp / 2 + 0.06:
                        if abs(q[2] - fi["uL"]) <= 0.02:
                            q[4] = cl - w / 2
                        elif abs(q[2] - fi["uR"]) <= 0.02:
                            q[4] = cl + w / 2
                mis = fi["uR"] - fi["uL"]
                AP[i]["centro"] = AP[i]["centro"] + (cl - (fi["uL"] + fi["uR"]) / 2) * e
                if abs(mis - w) > 0.03:
                    uniformate += 1
                    al.add("LARGHEZZA_UNIFORMATA", AP[i]["centro"],
                           f"Apertura misurata {mis * 100:.0f} cm, disegnata {w * 100:.0f} cm come le altre del modulo")
                AP[i]["largh"] = w
                AP[i]["modulo"] = True
            # frammenti: un'apertura irregolare che cade dentro un modulo e' la stessa finestra vista male
            for i in F["tutti"]:
                if i in F["reg"]:
                    continue
                fi = info[i]
                for a_, b_ in vani:
                    if fi["uL"] < b_ and fi["uR"] > a_:
                        for q in cand:
                            if abs(q[3]) <= sp / 2 + 0.06:
                                if abs(q[2] - fi["uL"]) <= 0.02 and fi["uL"] < a_:
                                    q[4] = a_
                                elif abs(q[2] - fi["uR"]) <= 0.02 and fi["uR"] > b_:
                                    q[4] = b_
                        via.add(i)
                        break
            # moduli senza apertura: si crea, se li' il muro e' continuo
            for K in range(Kmin, Kmax + 1):
                if K in presenti:
                    continue
                cl = c0 + K * p
                a_, b_ = cl - w / 2, cl + w / 2
                if any(g and g["c"] == c and abs(g["v"] - t(cl)) <= sp / 2 + 0.3 and g["uL"] < b_ and g["uR"] > a_
                       for k_, g in enumerate(info) if k_ not in via):
                    al.add("APERTURA_FUORI_MODULO", pos(cl, 0.0),
                           "Qui il modulo della facciata prevede un'apertura, ma quella trovata ha posizione o "
                           "larghezza diverse: lasciata com'e', da verificare")
                    continue
                tagli = []
                for l in L:
                    if l[2] != "MURI" or id(l) in morti:
                        continue
                    u0, v0, u1, v1 = float(l[0] @ e), float(l[0] @ n), float(l[1] @ e), float(l[1] @ n)
                    if abs(u1 - u0) <= 5 * abs(v1 - v0):
                        continue
                    vm = (v0 + v1) / 2 - t((u0 + u1) / 2)
                    if abs(vm) <= sp / 2 + 0.04 and min(max(u0, u1), b_) - max(min(u0, u1), a_) > 0.02:
                        tagli.append((l, u0, u1, vm))
                if not any(min(max(u0, u1), b_) - max(min(u0, u1), a_) >= 0.9 * w for _, u0, u1, _ in tagli):
                    continue
                for l, u0, u1, vm in tagli:
                    P0, P1 = (l[0], l[1]) if u0 <= u1 else (l[1], l[0])
                    lo_, hi_ = min(u0, u1), max(u0, u1)

                    def su(u):
                        return P0 + (u - lo_) / (hi_ - lo_) * (P1 - P0)
                    morti.add(id(l))
                    if a_ - lo_ > 0.01:
                        L.append([P0.copy(), su(a_)] + l[2:])
                    if hi_ - b_ > 0.01:
                        L.append([su(b_), P1.copy()] + l[2:])
                liv = [vm for _, _, _, vm in tagli]
                vlo, vhi = (min(liv), max(liv)) if max(liv) - min(liv) >= 0.03 else (-sp / 2, sp / 2)
                for uu in (a_, b_):
                    L.append([pos(uu, vlo), pos(uu, vhi), "MURI", False, False, None])
                nuova = dict(AP[F["reg"][0]])
                nuova.update(centro=pos(cl, (vlo + vhi) / 2), largh=w, misura=float("nan"), modulo=True, creata=True,
                             soglie=[[pos(a_, vlo), pos(b_, vlo)], [pos(a_, vhi), pos(b_, vhi)]])
                AP.append(nuova)
                info.append(dict(c=c, uL=a_, uR=b_, v=t(cl), sp=sp, gen=F["gen"]))
                create += 1
                vani.append((a_, b_))
                al.add("APERTURA_DA_MODULO", nuova["centro"],
                       f"Apertura di {w * 100:.0f} cm creata per ripetizione del modulo della facciata "
                       f"(passo {p:.2f} m): non misurata sulla nuvola, da verificare")
            per_fac.append((F, cand, pos, vani, t))
        # ---- vertici che si ripetono a ogni modulo (lesene, pilastri): stessa posizione nel modulo
        un = {}
        for fi_, (F, cand, pos, vani, t) in enumerate(per_fac):
            for q in cand:
                if q[4] is None and len(q[0]) > 2:
                    un.setdefault((fi_, round(q[2], 3), round(q[3], 3)), []).append(q)
        fase = {k: ((k[1] - c0 + p / 2) % p) - p / 2 for k in un}
        Kdi = {k: int(math.floor((k[1] - c0 + p / 2) / p)) for k in un}
        ordine = sorted(un, key=lambda k: fase[k])
        gruppi, cur = [], []
        for k in ordine:
            if cur and fase[k] - fase[cur[-1]] > 0.04:
                gruppi.append(cur)
                cur = []
            cur.append(k)
        if cur:
            gruppi.append(cur)
        allineati = 0
        for g in gruppi:
            if fase[g[-1]] - fase[g[0]] > 0.10 or len({(k[0], Kdi[k]) for k in g}) < max(3, 0.5 * nmod):
                continue
            fc = float(np.median([fase[k] for k in g]))
            for k in g:
                for q in un[k]:
                    q[4] = c0 + Kdi[k] * p + fc
                allineati += 1
        for F, cand, pos, vani, t in per_fac:
            mossi = sorted([q for q in cand if q[4] is not None], key=lambda q: q[3])
            gruppi, cur = [], []
            for q in mossi:
                if cur and q[3] - cur[-1][3] > 0.02:
                    gruppi.append(cur)
                    cur = []
                cur.append(q)
            if cur:
                gruppi.append(cur)
            for g in gruppi:
                if len(g) >= max(4, 0.4 * nmod) and g[-1][3] - g[0][3] <= 0.05:
                    vc = float(np.median([q[3] for q in g]))
                    for q in g:
                        q[5] = vc
            for q in cand:
                if q[4] is not None or q[5] is not None:
                    q[0][q[1]] = pos(q[4] if q[4] is not None else q[2], q[5] if q[5] is not None else q[3])
            # dentro un vano non resta nessun tratto di muro (solo le due spalle)
            sp = F["sp"]
            for a_, b_ in vani:
                for l in L:
                    if l[2] != "MURI" or id(l) in morti:
                        continue
                    u0, u1 = float(l[0] @ e), float(l[1] @ e)
                    if max(abs(float(l[0] @ n) - t(u0)), abs(float(l[1] @ n) - t(u1))) > sp / 2 + 0.06:
                        continue
                    if min(u0, u1) < a_ - 0.005 or max(u0, u1) > b_ + 0.005:
                        continue
                    if (abs(u0 - a_) < 0.01 and abs(u1 - a_) < 0.01) or (abs(u0 - b_) < 0.01 and abs(u1 - b_) < 0.01):
                        continue
                    morti.add(id(l))
        # ---- modulo unico: il maschio murario tra due aperture si costruisce una volta sola, mettendo
        # insieme tutte le campate (resta cio' che si ripete in almeno il 30% di esse), e poi si copia
        # identico su tutte, specchiato sul fronte opposto
        celle = []
        for fi_, (F, cand, pos, vani, t) in enumerate(per_fac):
            vv = sorted(vani)
            for (a0, b0), (a1, b1) in zip(vv[:-1], vv[1:]):
                if abs((a1 - b0) - (p - w)) > 0.05:
                    continue
                uc = (b0 + a1) / 2
                ll = []
                for l in L:
                    if id(l) in morti:
                        continue
                    sg_ = l[5] if len(l) > 5 else None
                    spezzone = l[2] == "ARREDI" and sg_ is not None and getattr(sg_, "cat", None) == "MURO"
                    if l[2] != "MURI" and not spezzone:
                        continue
                    u0, u1 = float(l[0] @ e), float(l[1] @ e)
                    if min(u0, u1) < b0 - 0.01 or max(u0, u1) > a1 + 0.01:
                        continue
                    v0, v1 = float(l[0] @ n) - t(u0), float(l[1] @ n) - t(u1)
                    if max(abs(v0), abs(v1)) > F["sp"] / 2 + 1.0:
                        continue
                    # la sezione del modulo e' quella alla quota delle finestre (slice intermedia)
                    vota_ = True
                    if q_media is not None and sg_ is not None and getattr(sg_, "lq", None) is not None:
                        vota_ = sg_.lq[q_media] >= 0.3 * max(sg_.u1 - sg_.u0, 0.05)
                    ll.append([l, u0 - uc, v0, u1 - uc, v1, vota_])
                celle.append([fi_, uc, ll, 1.0])
        copiate = diverse = 0

        def orizz(cl_, sg=1.0):
            return [(min(x0, x1), max(x0, x1), sg * (v0 + v1) / 2) for _, x0, v0, x1, v1, vt in cl_[2]
                    if vt and abs(x1 - x0) >= abs(v1 - v0)]

        def accordo(A, B):
            """Quanta parte dei tratti B (lunghezza) cade su un tratto A alla stessa quota."""
            tot = buono = 0.0
            for a0, a1, va in B:
                tot += a1 - a0
                buono += max([min(a1, b1) - max(a0, b0) for b0, b1, vb in A if abs(vb - va) <= 0.025] + [0.0])
            return buono / tot if tot > 0 else 0.0

        # il fronte opposto puo' essere uguale o specchiato: lo decide il confronto; se non somiglia a
        # nessuno dei due ha un modulo suo
        fronti = sorted({cl_[0] for cl_ in celle}, key=lambda f: -sum(1 for c_ in celle if c_[0] == f))
        gruppi_m = []
        for f in fronti:
            miei = [cl_ for cl_ in celle if cl_[0] == f]
            messo = False
            for g in gruppi_m:
                A = [z for cl_ in g for z in orizz(cl_, cl_[3])]
                pro = {sg: accordo(A, [z for cl_ in miei for z in orizz(cl_, sg)]) for sg in (1.0, -1.0)}
                sg = max(pro, key=pro.get)
                if pro[sg] >= 0.6:
                    for cl_ in miei:
                        cl_[3] = sg
                    g += miei
                    messo = True
                    break
            if not messo:
                gruppi_m.append(miei)
        for celle in gruppi_m:
            if len(celle) < 3:
                continue
            for cl_ in celle:
                for z in cl_[2]:
                    z[2] *= cl_[3]
                    z[4] *= cl_[3]
            soglia = max(2, int(math.ceil(0.3 * len(celle))))

            def vota(voci, lo, hi):
                """voci = (campata, da, a, quota): tratti presenti in abbastanza campate, per quota."""
                voci = sorted(voci, key=lambda z: z[3])
                gruppi, cur = [], []
                for z in voci:
                    if cur and z[3] - cur[-1][3] > 0.02:
                        gruppi.append(cur)
                        cur = []
                    cur.append(z)
                if cur:
                    gruppi.append(cur)
                nb = int(round((hi - lo) / 0.01)) + 1
                out = []
                for g in gruppi:
                    q = float(np.average([z[3] for z in g], weights=[max(z[2] - z[1], 1e-3) for z in g]))
                    cnt = np.zeros((max(z[0] for z in g) + 1, nb), bool)
                    for ci, a, b, _ in g:
                        cnt[ci, max(int(round((a - lo) / 0.01)), 0):min(int(round((b - lo) / 0.01)), nb - 1) + 1] = True
                    ok = cnt.sum(0) >= soglia
                    k = 0
                    tratti = []
                    while k < nb:
                        if ok[k]:
                            j = k
                            while j + 1 < nb and ok[j + 1]:
                                j += 1
                            if tratti and k - tratti[-1][1] <= 4:
                                tratti[-1][1] = j
                            else:
                                tratti.append([k, j])
                            k = j + 1
                        else:
                            k += 1
                    out += [[q, lo + i0 * 0.01, lo + i1 * 0.01, int(cnt[:, i0:i1 + 1].sum())]
                            for i0, i1 in tratti if i1 - i0 >= 4]
                return out

            mezzo = (p - w) / 2
            alt = max(F["sp"] for F, *_ in per_fac) / 2 + 1.0
            vh = [(ci, min(x0, x1), max(x0, x1), (v0 + v1) / 2) for ci, cl_ in enumerate(celle)
                  for _, x0, v0, x1, v1, vt in cl_[2] if vt and abs(x1 - x0) >= abs(v1 - v0)]
            vv_ = [(ci, min(v0, v1), max(v0, v1), (x0 + x1) / 2) for ci, cl_ in enumerate(celle)
                   for _, x0, v0, x1, v1, vt in cl_[2] if vt and abs(x1 - x0) < abs(v1 - v0)]
            # il maschio tra due aperture uguali e' di norma simmetrico: se i dati lo confermano, la meta'
            # destra e la sinistra si aiutano a vicenda
            simm = accordo([(a, b, q) for _, a, b, q in vh], [(-b, -a, q) for _, a, b, q in vh]) >= 0.7
            if simm:
                nc = len(celle)
                vh += [(ci + nc, -b, -a, q) for ci, a, b, q in vh]
                vv_ += [(ci + nc, a, b, -q) for ci, a, b, q in vv_]
            Hm = vota(vh, -mezzo - 0.02, mezzo + 0.02)
            Vm = vota(vv_, -alt, alt)

            def senza_doppi(lista):
                out = []
                for z in sorted(lista, key=lambda z: -z[3]):
                    if not any(abs(z[0] - k[0]) <= 0.05 and min(z[2], k[2]) - max(z[1], k[1]) >= 0.7 * (z[2] - z[1])
                               for k in out):
                        out.append(z)
                return out

            Hm, Vm = senza_doppi(Hm), senza_doppi(Vm)
            for h in Hm:                    # gli spigoli si chiudono sulle linee perpendicolari vicine
                for k in (1, 2):
                    vic = [v[0] for v in Vm if abs(v[0] - h[k]) <= 0.03 and v[1] - 0.03 <= h[0] <= v[2] + 0.03]
                    if vic:
                        h[k] = min(vic, key=lambda x: abs(x - h[k]))
            for v in Vm:
                for k in (1, 2):
                    vic = [h[0] for h in Hm if abs(h[0] - v[k]) <= 0.03 and h[1] - 0.03 <= v[0] <= h[2] + 0.03]
                    if vic:
                        v[k] = min(vic, key=lambda x: abs(x - v[k]))

            def tocca(lista, quota, pos_):
                return any(abs(z[0] - pos_) <= 0.02 and z[1] - 0.02 <= quota <= z[2] + 0.02 for z in lista)

            # due tratti paralleli a quote diverse che finiscono quasi nello stesso punto: e' un gradino,
            # manca solo il lato corto che li unisce
            for h in list(Hm):
                for k in (1, 2):
                    if tocca(Vm, h[0], h[k]):
                        continue
                    for g in Hm:
                        kk = 3 - k
                        if g is h or not 0.03 < abs(g[0] - h[0]) <= 0.45 or abs(g[kk] - h[k]) > 0.12 \
                                or tocca(Vm, g[0], g[kk]):
                            continue
                        x_ = (g[kk] + h[k]) / 2
                        g[kk] = h[k] = x_
                        Vm.append([x_, min(g[0], h[0]), max(g[0], h[0]), 0])
                        break
            # un lato corto che parte da una faccia e finisce nel vuoto accanto a una spalla: e' la
            # mazzetta della finestra, si chiude a L
            for st in [v for v in Vm if v[2] - v[1] <= 0.30]:
                ta = tocca(Hm, st[0], st[1])
                tb = tocca(Hm, st[0], st[2])
                if ta == tb:
                    continue
                base, lib = (st[1], st[2]) if ta else (st[2], st[1])
                vicini = [j for j in Vm if j is not st and 0.05 < abs(j[0] - st[0]) <= 0.35
                          and j[1] - 0.02 <= min(base, lib) and max(base, lib) <= j[2] + 0.02]
                if not vicini:
                    continue
                j = min(vicini, key=lambda z: abs(z[0] - st[0]))
                Hm.append([lib, min(st[0], j[0]), max(st[0], j[0]), 0])
                if abs(j[1] - min(base, lib)) <= 0.03:
                    j[1] = max(base, lib)
                elif abs(j[2] - max(base, lib)) <= 0.03:
                    j[2] = min(base, lib)
                for h in Hm:
                    if abs(h[0] - base) <= 0.02 and h[1] - 0.02 <= st[0] <= h[2] + 0.02:
                        if abs(h[1] - j[0]) <= 0.03 and j[0] < st[0]:
                            h[1] = st[0]
                        elif abs(h[2] - j[0]) <= 0.03 and j[0] > st[0]:
                            h[2] = st[0]
            # un tratto che sporge oltre lo spigolo senza toccare niente si accorcia fino allo spigolo
            for lista, altre in ((Hm, Vm), (Vm, Hm)):
                for z in lista:
                    for k in (1, 2):
                        if tocca(altre, z[0], z[k]):
                            continue
                        dentro = [o_[0] for o_ in altre if o_[1] - 0.02 <= z[0] <= o_[2] + 0.02
                                  and z[1] + 0.02 < o_[0] < z[2] - 0.02 and abs(o_[0] - z[k]) <= 0.30]
                        if dentro:
                            z[k] = min(dentro, key=lambda x: abs(x - z[k]))
            Hm = [h for h in Hm if h[2] - h[1] > 0.02]
            Vm = [v for v in Vm if v[2] - v[1] > 0.02]
            if Hm and Vm:
                for fi_, uc, ll, sg in celle:
                    F, cand, pos, vani, t = per_fac[fi_]
                    tot = buono = 0.0
                    for _, x0, v0, x1, v1, vt in ll:
                        if not vt:
                            continue
                        lun = math.hypot(x1 - x0, v1 - v0)
                        xm, vm = (x0 + x1) / 2, (v0 + v1) / 2
                        if abs(x1 - x0) >= abs(v1 - v0):
                            vicino = any(abs(q - vm) <= 0.05 and a - 0.05 <= xm <= b + 0.05 for q, a, b, *_ in Hm)
                        else:
                            vicino = any(abs(q - xm) <= 0.05 and a - 0.05 <= vm <= b + 0.05 for q, a, b, *_ in Vm)
                        tot += lun
                        buono += lun if vicino else 0.0
                    if tot > 0 and buono / tot < 0.6:
                        diverse += 1
                        al.add("MODULO_DIVERSO", pos(uc, 0.0),
                               "Questa campata e' diversa dal modulo della facciata: lasciata come misurata, da verificare")
                        continue
                    for z in ll:
                        morti.add(id(z[0]))
                    for q, a, b, *_ in Hm:
                        L.append([pos(uc + a, sg * q), pos(uc + b, sg * q), "MURI", False, False, None])
                    for q, a, b, *_ in Vm:
                        L.append([pos(uc + q, sg * a), pos(uc + q, sg * b), "MURI", False, False, None])
                    copiate += 1
                # le soglie delle finestre si appoggiano alle spalle del modulo
                spalle = [v for v in Vm if abs(abs(v[0]) - mezzo) <= 0.03]
                if spalle:
                    ja, jb = min(v[1] for v in spalle), max(v[2] for v in spalle)
                    for fi_ in {cl_[0] for cl_ in celle}:
                        F, cand, pos, vani, t = per_fac[fi_]
                        sg = next(cl_[3] for cl_ in celle if cl_[0] == fi_)
                        for ap in AP:
                            if not ap.get("modulo"):
                                continue
                            cl = float(ap["centro"] @ e)
                            if abs(float(ap["centro"] @ n) - t(cl)) > F["sp"] / 2 + 0.3:
                                continue
                            ap["soglie"] = [[pos(cl - w / 2, sg * ja), pos(cl + w / 2, sg * ja)],
                                            [pos(cl - w / 2, sg * jb), pos(cl + w / 2, sg * jb)]]
                log(f"  modulo unico: {len(Hm) + len(Vm)} lati, copiato su {copiate} campate, {diverse} lasciate come misurate")
        centro = (c0 + (Kmin + Kmax) / 2 * p) * e + facciate[fam[0]]["cf"] * n
        al.add("FACCIATA_MODULARE", centro,
               f"Facciata modulare: passo {p:.2f} m, {nmod} moduli su {len(fam)} fronti, aperture da {w * 100:.0f} cm; "
               f"{uniformate} larghezze uniformate, {create} aperture create, modulo unico copiato su {copiate} campate")
        log(f"  facciata modulare: passo {p:.2f} m, {nmod} moduli, {len(fam)} fronti, aperture {w * 100:.0f} cm, "
            f"{uniformate} uniformate, {create} create, {allineati} vertici allineati")
        for l in L:                                  # i tratti tolti non devono piu' comparire
            if id(l) in morti:
                l[2] = None
        AP = [ap for k_, ap in enumerate(AP) if k_ not in via]
        info = [g for k_, g in enumerate(info) if k_ not in via]
        for f in facciate:                           # gli indici delle aperture sono cambiati
            for nome in ("tutti", "reg"):
                f[nome] = [k_ - sum(1 for x in via if x < k_) for k_ in f[nome] if k_ not in via]
    visti, fuori = set(), []
    for l in L:
        if l[2] is None or np.linalg.norm(l[1] - l[0]) <= 1e-4:
            continue
        ch = tuple(sorted([tuple(np.round(l[0], 3)), tuple(np.round(l[1], 3))])) + (l[2],)
        if ch in visti:
            continue
        visti.add(ch)
        fuori.append(tuple(l))
    return fuori, AP


def chiudi_spigoli(linee, P, par, al, q_alta=None, log=print):
    """Chiusura finale dei muri: nessuno spigolo resta aperto se c'e' un modo logico di chiuderlo.
    1. doppioni: due linee parallele a meno di uno spessore minimo sono la stessa faccia vista a due
       quote; resta quella vista alla slice alta;
    2. un estremo libero si allunga (o si accorcia di poco) fino alla linea perpendicolare vicina;
       se anche quella ha l'estremo libero i due si incontrano nello spigolo;
    3. due estremi liberi di linee parallele, testa contro testa e sfalsati, si uniscono con un lato
       corto perpendicolare: dove ci sono punti, altrimenti in testa alla linea piu' lunga.
    Restituisce le linee e i punti degli estremi che ha chiuso."""
    if not par.get("chiusura"):
        return linee, []
    L = [[np.array(l[0], float), np.array(l[1], float)] + list(l[2:]) for l in linee]
    M = [l for l in L if l[2] == "MURI" and np.linalg.norm(l[1] - l[0]) > 1e-6]

    def lung(l):
        return float(np.linalg.norm(l[1] - l[0]))

    def dire(l):
        return (l[1] - l[0]) / max(lung(l), 1e-9)

    def valore(l):
        s = l[5] if len(l) > 5 else None
        if s is None:
            return (2, lung(l))
        alta = 0
        if q_alta is not None and getattr(s, "lq", None) is not None:
            alta = 1 if s.lq[q_alta] >= 0.3 * max(s.u1 - s.u0, 0.05) else 0
        return (alta, lung(l))

    morti = set()
    punti = []
    for i in range(len(M)):
        for j in range(i + 1, len(M)):
            a, b = M[i], M[j]
            if id(a) in morti:
                break
            if id(b) in morti:
                continue
            da, db = dire(a), dire(b)
            if abs(da[0] * db[1] - da[1] * db[0]) > 0.035:
                continue
            na = np.array([-da[1], da[0]])
            if abs(float(((b[0] + b[1]) / 2 - a[0]) @ na)) > par["doppione_max"]:
                continue
            u0, u1 = sorted((float((b[0] - a[0]) @ da), float((b[1] - a[0]) @ da)))
            if min(lung(a), u1) - max(0.0, u0) < 0.6 * min(lung(a), lung(b)):
                continue
            morti.add(id(b) if valore(a) >= valore(b) else id(a))
    for l in M:
        if id(l) in morti:
            punti += [l[0].copy(), l[1].copy()]
    M = [l for l in M if id(l) not in morti]
    doppi = len(morti)

    albero = None
    if P is not None and len(P):
        from scipy.spatial import cKDTree
        albero = cKDTree(np.asarray(P)[:, :2])

    def appoggio(a, b):
        if albero is None:
            return 0
        n = max(2, int(np.linalg.norm(b - a) / 0.01) + 1)
        pts = a + np.linspace(0, 1, n)[:, None] * (b - a)
        return int(sum(len(x) > 0 for x in albero.query_ball_point(pts, 0.015)))

    def fraz(a, b):
        """Frazione del tratto a-b che ha punti della nuvola entro 1,5 cm."""
        n = max(2, int(np.linalg.norm(b - a) / 0.01) + 1)
        return appoggio(a, b) / n if np.linalg.norm(b - a) > 0.02 else 0.0

    def libero(l, k):
        p = l[k]
        for m in M:
            if m is l:
                continue
            if np.linalg.norm(m[0] - p) <= 0.002 or np.linalg.norm(m[1] - p) <= 0.002:
                return False
            d = m[1] - m[0]
            tt = float((p - m[0]) @ d) / max(float(d @ d), 1e-12)
            if 0 <= tt <= 1 and np.linalg.norm(m[0] + tt * d - p) <= 0.002:
                return False
        return True

    chiusi, creati = 0, 0
    cmax = par["chiusura_max"]
    for giro in range(3):
        liberi = [(l, k) for l in M for k in (0, 1) if libero(l, k)]
        if not liberi:
            break
        insieme = {(id(l), k) for l, k in liberi}
        mosse = []
        for l, k in liberi:
            p, La = l[k], lung(l)
            d = dire(l) * (1.0 if k == 1 else -1.0)
            best = None
            for m in M:
                if m is l:
                    continue
                dm, Lm = dire(m), lung(m)
                cr = d[0] * dm[1] - d[1] * dm[0]
                if abs(cr) > 0.5:                          # linea perpendicolare
                    r = m[0] - p
                    t = (r[0] * dm[1] - r[1] * dm[0]) / cr
                    s_ = (r[0] * d[1] - r[1] * d[0]) / cr
                    if not -min(0.06, 0.5 * La) <= t <= cmax:
                        continue
                    fuori = -s_ if s_ < 0 else s_ - Lm if s_ > Lm else 0.0
                    km = 0 if s_ < 0 else 1
                    if fuori > 0.002 and not (fuori <= cmax and (id(m), km) in insieme):
                        continue
                    # una chiusura che passa sui punti costa poco, una nel vuoto costa tutta la sua lunghezza
                    costo = (abs(t) + fuori) * (1.0 - 0.8 * fraz(p, p + t * d) if t > 0.02 else 1.0)
                    if best is None or costo < best[0]:
                        best = (costo, "A", m, km if fuori > 0.002 else None, p + t * d)
                elif abs(cr) < 0.052:                      # linea parallela
                    # un tratto corto che finisce nel vuoto accanto a una linea parallela: se tra i due
                    # ci sono punti, il lato che manca e' quello che li unisce (mazzetta, gradino)
                    if La <= 0.30:
                        tt = float((p - m[0]) @ dm)
                        x_ = m[0] + tt * dm
                        s_ = float(np.linalg.norm(p - x_))
                        if -0.02 <= tt <= Lm + 0.02 and 0.03 <= s_ <= 0.35:
                            fr = fraz(p, x_)
                            if fr >= 0.5:
                                costo = s_ * (1.0 - 0.8 * fr) + 0.01
                                if best is None or costo < best[0]:
                                    best = (costo, "C", m, None, x_)
                    nrm = np.array([-d[1], d[0]])
                    for km in (0, 1):
                        if (id(m), km) not in insieme or float(dm @ d) * (1.0 if km == 1 else -1.0) > -0.9:
                            continue
                        g, s_ = float((m[km] - p) @ d), float((m[km] - p) @ nrm)
                        if abs(g) > cmax or abs(s_) > 0.50:
                            continue
                        q = m[km]
                        fr = max(fraz(p, q + float((p - q) @ dm) * dm), fraz(p + float((q - p) @ d) * d, q))
                        costo = (abs(g) + abs(s_)) * (1.0 - 0.8 * fr) + 0.02
                        if best is None or costo < best[0]:
                            best = (costo, "B", m, km, None)
            if best:
                mosse.append((best[0], l, k, best))
        fatto = set()
        n_giro = 0

        def accorcia(m, x_):
            """Dopo un innesto, il pezzetto di m che prosegue oltre e finisce nel vuoto si toglie."""
            for kk in (0, 1):
                if (id(m), kk) in insieme and (id(m), kk) not in fatto and np.linalg.norm(m[kk] - x_) <= 0.30 \
                        and np.linalg.norm(m[1 - kk] - x_) > np.linalg.norm(m[kk] - x_) + 0.02:
                    punti.append(m[kk].copy())
                    m[kk] = x_.copy()
                    fatto.add((id(m), kk))

        for costo, l, k, (c_, tipo, m, km, dato) in sorted(mosse, key=lambda z: z[0]):
            if (id(l), k) in fatto or (km is not None and (id(m), km) in fatto):
                continue
            fatto.add((id(l), k))
            punti.append(l[k].copy())
            if tipo == "A":
                l[k] = dato.copy()
                if km is not None:
                    punti.append(m[km].copy())
                    m[km] = dato.copy()
                    fatto.add((id(m), km))
                else:
                    accorcia(m, dato)
                chiusi += 1
            elif tipo == "C":
                nuovo = [l[k].copy(), dato.copy(), "MURI", False, False, None]
                M.append(nuovo)
                L.append(nuovo)
                accorcia(m, dato)
                creati += 1
            else:
                fatto.add((id(m), km))
                punti.append(m[km].copy())
                p, q = l[k].copy(), m[km].copy()
                d = dire(l) * (1.0 if k == 1 else -1.0)
                dm = dire(m)
                if abs(float((q - p) @ np.array([-d[1], d[0]]))) < 0.012:
                    l[k] = q                               # stessa retta: le due linee si uniscono
                    chiusi += 1
                else:
                    xb = q + float((p - q) @ dm) * dm      # lato corto in testa a l
                    xa = p + float((q - p) @ d) * d        # lato corto in testa a m
                    n1, n2 = appoggio(p, xb), appoggio(xa, q)
                    if n1 > n2 or (n1 == n2 and lung(l) >= lung(m)):
                        m[km] = xb
                        nuovo = [p.copy(), xb.copy(), "MURI", False, False, None]
                    else:
                        l[k] = xa
                        nuovo = [xa.copy(), q.copy(), "MURI", False, False, None]
                    if np.linalg.norm(nuovo[1] - nuovo[0]) > 1e-4:
                        M.append(nuovo)
                        L.append(nuovo)
                        creati += 1
                        if max(n1, n2) == 0:
                            al.add("LATO_LOGICO", (nuovo[0] + nuovo[1]) / 2,
                                   f"Lato di {np.linalg.norm(nuovo[1] - nuovo[0]) * 100:.0f} cm creato per chiudere "
                                   f"lo spigolo: sulla nuvola non ci sono punti")
            n_giro += 1
        if not n_giro:
            break
    restano = sum(1 for l in M for k in (0, 1) if libero(l, k))
    log(f"  spigoli: {doppi} doppioni tolti, {chiusi} estremi chiusi, {creati} lati corti creati, "
        f"{restano} estremi ancora liberi")
    return [tuple(l) for l in L if id(l) not in morti and np.linalg.norm(l[1] - l[0]) > 1e-4], punti


def controlla_muri(linee, P, par, lung_min=0.03):
    """Confronta ogni linea di muro con i punti delle slice. Restituisce due elenchi di rettangoli
    (quattro vertici ciascuno):
      - senza punti: tratti di muro che non hanno punti vicino (ricreati per chiudere il disegno);
      - fuori nuvola: tratti che hanno punti vicino, ma a piu' di `scostamento_max` dalla linea."""
    senza, fuori = [], []
    if P is None or not len(P):
        return senza, fuori
    albero = cKDTree(np.asarray(P)[:, :2])
    tol, lim, mezza = par["scostamento_max"], par["senza_punti_dist"], par["rettangolo_mezza_larghezza"]
    passo = 0.01
    for l in linee:
        if l[2] != "MURI":
            continue
        a, b = np.asarray(l[0], float), np.asarray(l[1], float)
        L = float(np.linalg.norm(b - a))
        if L < lung_min:
            continue
        n = max(2, int(L / passo) + 1)
        t = np.linspace(0, 1, n)
        d, _ = albero.query(a + t[:, None] * (b - a), distance_upper_bound=lim)
        classe = np.where(d <= tol, 0, np.where(np.isfinite(d), 1, 2))     # 0 ok, 1 fuori, 2 senza punti
        e = (b - a) / L
        nrm = np.array([-e[1], e[0]])
        for cls, dove in ((1, fuori), (2, senza)):
            m = classe == cls
            k = 0
            tratti = []
            while k < n:
                if m[k]:
                    j = k
                    while j + 1 < n and m[j + 1]:
                        j += 1
                    if tratti and (k - tratti[-1][1]) * L / (n - 1) <= 0.03:
                        tratti[-1][1] = j
                    else:
                        tratti.append([k, j])
                    k = j + 1
                else:
                    k += 1
            for i0, i1 in tratti:
                if (i1 - i0) * L / (n - 1) < par["controllo_min"]:
                    continue
                p0 = a + t[i0] * (b - a) - 0.02 * e
                p1 = a + t[i1] * (b - a) + 0.02 * e
                dove.append(np.array([p0 - mezza * nrm, p1 - mezza * nrm, p1 + mezza * nrm, p0 + mezza * nrm]))
    return senza, fuori


LAYER_CONSEGNA = {            # i sei layer del DXF finale e il loro colore
    "MURI": 7,
    "FINESTRE": 3,
    "PORTE": 4,
    "RISEGHE": 1,
    "MURI_SENZA_PUNTI": 6,
    "MURI_FUORI_NUVOLA": 30,
}


def testo_dxf_consegna(ris, scala=1.0):
    """DXF R12 con sei layer: MURI, FINESTRE, PORTE (linee) e tre layer di rettangoli da controllare:
    RISEGHE, MURI_SENZA_PUNTI (muri ricreati senza punti sotto), MURI_FUORI_NUVOLA (muri che si
    discostano dalla nuvola). Nessun testo, nessun altro layer."""
    o = ris["origine"]
    righe = []

    def w(*coppie):
        for c, v in coppie:
            righe.append(f"{c:>3}")
            righe.append(str(v))

    def f(x):
        return f"{x / scala:.4f}"

    def polilinea(pts, layer, chiusa):
        w((0, "POLYLINE"), (8, layer), (66, 1), (10, "0.0"), (20, "0.0"), (30, "0.0"), (70, 1 if chiusa else 0))
        for q in pts:
            w((0, "VERTEX"), (8, layer), (10, f(q[0] + o[0])), (20, f(q[1] + o[1])), (30, "0.0"))
        w((0, "SEQEND"), (8, layer))

    w((0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, "AC1009"), (9, "$INSUNITS"), (70, 6), (0, "ENDSEC"))
    w((0, "SECTION"), (2, "TABLES"), (0, "TABLE"), (2, "LTYPE"), (70, 1),
      (0, "LTYPE"), (2, "CONTINUOUS"), (70, 0), (3, "Solid line"), (72, 65), (73, 0), (40, "0.0"), (0, "ENDTAB"))
    w((0, "TABLE"), (2, "LAYER"), (70, len(LAYER_CONSEGNA)))
    for nome, colore in LAYER_CONSEGNA.items():
        w((0, "LAYER"), (2, nome), (70, 0), (62, colore), (6, "CONTINUOUS"))
    w((0, "ENDTAB"), (0, "ENDSEC"), (0, "SECTION"), (2, "ENTITIES"))
    conta = dict.fromkeys(LAYER_CONSEGNA, 0)
    for lay, pts, chiusa in ris["polilinee"]:
        if lay == "MURI":
            polilinea(pts, "MURI", chiusa)
            conta["MURI"] += 1
    for ap in ris["aperture"]:
        lay = "FINESTRE" if ap["tipo"].startswith("FINESTRA") else "PORTE"
        for a, b in ap["soglie"]:
            w((0, "LINE"), (8, lay), (10, f(a[0] + o[0])), (20, f(a[1] + o[1])), (30, "0.0"),
              (11, f(b[0] + o[0])), (21, f(b[1] + o[1])), (31, "0.0"))
        conta[lay] += 1
    for r in ris.get("riseghe", []):
        a, b = r["min"], r["max"]
        polilinea([(a[0], a[1]), (b[0], a[1]), (b[0], b[1]), (a[0], b[1])], "RISEGHE", True)
        conta["RISEGHE"] += 1
    for nome, chiave in (("MURI_SENZA_PUNTI", "senza_punti"), ("MURI_FUORI_NUVOLA", "fuori_nuvola")):
        for q in ris.get(chiave, []):
            polilinea(q, nome, True)
            conta[nome] += 1
    w((0, "ENDSEC"), (0, "EOF"))
    return "\n".join(righe) + "\n", conta


def scrivi_dxf_consegna(path, ris, scala=1.0):
    testo, conta = testo_dxf_consegna(ris, scala)
    with open(path, "w", encoding="ascii", errors="replace", newline="\r\n") as fh:
        fh.write(testo)
    return conta


def trova_riseghe(linee, smin=0.015, smax=0.50, layer="MURI", pieno=None):
    """Riseghe: due tratti di parete paralleli e sfalsati di pochi centimetri che si incontrano testa a
    testa. Possono essere un pilastro, una lesena, una canna fumaria, una mazzetta o un cambio di
    spessore: l'algoritmo non decide, evidenzia la zona e lascia l'ultima parola al tecnico."""
    pieno = pieno or {}
    M, lato, vero = [], [], []
    for l in linee:
        if l[2] == layer and np.linalg.norm(l[1] - l[0]) > 1e-6:
            M.append((np.asarray(l[0], float), np.asarray(l[1], float)))
            # spalle delle aperture e lati ricostruiti non sono facce rilevate: non fanno risega
            vero.append(len(l) <= 5 or l[5] is not None)
            lato.append(pieno.get(id(l[5])) if len(l) > 5 and l[5] is not None else None)
    L = [float(np.linalg.norm(b - a)) for a, b in M]

    def collegati(pa, pb, tol=0.02):
        for a, b in M:
            if (np.linalg.norm(a - pa) < tol and np.linalg.norm(b - pb) < tol) or \
                    (np.linalg.norm(b - pa) < tol and np.linalg.norm(a - pb) < tol):
                return True
        return False

    passi = []          # (i, estremo di i, j, estremo di j, scarto con segno nel riferimento di i)
    for i in range(len(M)):
        if L[i] < 0.10:
            continue
        a0, a1 = M[i]
        da = (a1 - a0) / L[i]
        na = np.array([-da[1], da[0]])
        for j in range(i + 1, len(M)):
            if L[j] < 0.10:
                continue
            b0, b1 = M[j]
            if not (vero[i] and vero[j]):
                continue
            if abs(da @ (b1 - b0)) / L[j] < 0.9986:          # paralleli entro 3 gradi
                continue
            u0, u1 = (b0 - a0) @ da, (b1 - a0) @ da
            sovr = min(L[i], max(u0, u1)) - max(0.0, min(u0, u1))
            if sovr > 0.05:                                   # affiancati: sono le due facce di un muro
                continue
            ei = 1 if min(u0, u1) >= L[i] - 0.05 else 0       # estremo di i rivolto verso j
            pa = a1 if ei else a0
            ej = int(np.argmin([abs(u0 - (L[i] if ei else 0.0)), abs(u1 - (L[i] if ei else 0.0))]))
            pb = b1 if ej else b0
            sc = float((pb - pa) @ na)
            if not (smin <= abs(sc) <= smax):
                continue
            # due facce opposte dello stesso muro (il pieno sta in mezzo): e' una testata, non una risega
            if lato[i] is not None and lato[j] is not None and float(lato[i] @ lato[j]) < 0:
                continue
            if -sovr > 0.06 and not collegati(pa, pb):        # lontani e senza un tratto che li unisce
                continue
            passi.append((i, ei, j, ej, sc))
    # una sporgenza o una rientranza: tratto corto con una risega a ogni estremo, dalla stessa parte
    out, usati = [], set()
    for c in range(len(M)):
        if L[c] > 1.5:
            continue
        mio = [(k, (pp[1], pp[4]) if pp[0] == c else (pp[3], -pp[4])) for k, pp in enumerate(passi) if c in (pp[0], pp[2])]
        e0 = [(k, sc) for k, (e, sc) in mio if e == 0 and k not in usati]
        e1 = [(k, sc) for k, (e, sc) in mio if e == 1 and k not in usati]
        if not e0 or not e1:
            continue
        (k0, s0), (k1, s1) = e0[0], e1[0]
        # il segno va riportato al riferimento del tratto c
        def scarto_c(k):
            i, ei, j, ej, sc = passi[k]
            a0, a1 = M[c]
            nc = np.array([-(a1 - a0)[1], (a1 - a0)[0]]) / L[c]
            altro = M[j][ej] if i == c else M[i][ei]
            mio_p = M[c][ei] if i == c else M[c][ej]
            return float((altro - mio_p) @ nc)
        s0, s1 = scarto_c(k0), scarto_c(k1)
        if s0 * s1 > 0 and abs(abs(s0) - abs(s1)) <= 0.03:
            usati.update((k0, k1))
            prof = (abs(s0) + abs(s1)) / 2
            pts = np.array([M[c][0], M[c][1], M[c][0] + 0, M[c][1] + 0])
            nc = np.array([-(M[c][1] - M[c][0])[1], (M[c][1] - M[c][0])[0]]) / L[c]
            pts[2:] += nc * s0
            out.append(dict(tipo="SPORGENZA", largh=L[c], scarto=prof, pts=pts))
    for k, (i, ei, j, ej, sc) in enumerate(passi):
        if k not in usati:
            noti = lato[i] is not None and lato[j] is not None
            out.append(dict(tipo="RISEGA", largh=0.0, scarto=abs(sc), pts=np.array([M[i][ei], M[j][ej]]),
                            noti=noti))
    for r in out:
        r["min"] = r["pts"].min(0) - 0.12
        r["max"] = r["pts"].max(0) + 0.12
    # zone che si toccano: un solo riquadro
    cambiato = True
    while cambiato:
        cambiato = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                if (a["min"] <= b["max"]).all() and (b["min"] <= a["max"]).all():
                    a["min"], a["max"] = np.minimum(a["min"], b["min"]), np.maximum(a["max"], b["max"])
                    a["scarto"] = max(a["scarto"], b["scarto"])
                    a["largh"] = max(a["largh"], b["largh"])
                    if b["tipo"] == "SPORGENZA":
                        a["tipo"] = "SPORGENZA"
                    a["pts"] = np.vstack([a["pts"], b["pts"]])
                    del out[j]
                    cambiato = True
                    break
            if cambiato:
                break
    for r in out:
        r["centro"] = (r["min"] + r["max"]) / 2
    return out


def unisci_polilinee(linee, tol=1e-4):
    """Unisce le linee che condividono gli estremi in polilinee (per layer)."""
    out = []
    per_layer = {}
    for l in linee:
        if np.hypot(*(l[1] - l[0])) > 1e-4:
            per_layer.setdefault(l[2], []).append((l[0], l[1]))
    for layer, ls in per_layer.items():
        pts = np.array([p for l in ls for p in l])
        tr = cKDTree(pts)
        nodo = np.arange(len(pts))
        for a, b in tr.query_pairs(tol):
            ra, rb = nodo[a], nodo[b]
            if ra != rb:
                nodo[nodo == rb] = ra
        grado = {}
        for k in nodo:
            grado[k] = grado.get(k, 0) + 1
        adj = {}
        for i in range(len(ls)):
            for k in (nodo[2 * i], nodo[2 * i + 1]):
                adj.setdefault(k, []).append(i)
        usato = [False] * len(ls)

        def cammina(i, da):
            catena = [da]
            while True:
                usato[i] = True
                a, b = nodo[2 * i], nodo[2 * i + 1]
                verso = b if a == catena[-1] else a
                catena.append(verso)
                if grado[verso] != 2 or verso == catena[0]:
                    return catena
                nxt = [j for j in adj[verso] if not usato[j]]
                if not nxt:
                    return catena
                i = nxt[0]

        # prima le catene che partono da nodi terminali o di diramazione, poi gli anelli
        for i in range(len(ls)):
            for k in (nodo[2 * i], nodo[2 * i + 1]):
                if not usato[i] and grado[k] != 2:
                    c = cammina(i, k)
                    out.append((layer, [pts[x] for x in c], False))
        for i in range(len(ls)):
            if not usato[i]:
                c = cammina(i, nodo[2 * i])
                chiusa = c[0] == c[-1] and len(c) > 3
                out.append((layer, [pts[x] for x in (c[:-1] if chiusa else c)], chiusa))
    return out


# --------------------------------------------------------------------------
# Uscite
# --------------------------------------------------------------------------
def scrivi_dxf(path, ris, par):
    o = ris["origine"]
    out = []

    def w(*coppie):
        for cod, val in coppie:
            out.append(f"{cod}\n{val}\n")

    def f(x):
        return f"{x:.4f}"

    w((0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, "AC1009"), (0, "ENDSEC"))
    w((0, "SECTION"), (2, "TABLES"))
    w((0, "TABLE"), (2, "LTYPE"), (70, 1))
    w((0, "LTYPE"), (2, "CONTINUOUS"), (70, 64), (3, "Solid line"), (72, 65), (73, 0), (40, "0.0"))
    w((0, "ENDTAB"))
    w((0, "TABLE"), (2, "LAYER"), (70, len(LAYER)))
    for nome, col in LAYER.items():
        w((0, "LAYER"), (2, nome), (70, 0), (62, col), (6, "CONTINUOUS"))
    w((0, "ENDTAB"), (0, "ENDSEC"))
    w((0, "SECTION"), (2, "ENTITIES"))

    def linea(a, b, layer):
        a, b = a + o, b + o
        w((0, "LINE"), (8, layer), (10, f(a[0])), (20, f(a[1])), (30, "0.0"),
          (11, f(b[0])), (21, f(b[1])), (31, "0.0"))

    def testo(p, h, txt, layer):
        p = p + o
        txt = txt.encode("ascii", "replace").decode()
        w((0, "TEXT"), (8, layer), (10, f(p[0])), (20, f(p[1])), (30, "0.0"), (40, f(h)), (1, txt))

    for layer, pts, chiusa in ris["polilinee"]:
        if len(pts) == 2 and not chiusa:
            linea(pts[0], pts[1], layer)
            continue
        w((0, "POLYLINE"), (8, layer), (66, 1), (10, "0.0"), (20, "0.0"), (30, "0.0"), (70, 1 if chiusa else 0))
        for p in pts:
            p = p + o
            w((0, "VERTEX"), (8, layer), (10, f(p[0])), (20, f(p[1])), (30, "0.0"))
        w((0, "SEQEND"), (8, layer))
    for cc, rr in ris["cerchi"]:
        p = cc + o
        w((0, "CIRCLE"), (8, "ELEMENTI_CIRCOLARI"), (10, f(p[0])), (20, f(p[1])), (30, "0.0"), (40, f(rr)))
    for cc, rr, k in ris.get("cerchi_oggetti", []):
        p = cc + o
        lay = "ELEMENTI_ALTI" if k == len(ris["quote"]) - 1 else "ARREDI"
        w((0, "CIRCLE"), (8, lay), (10, f(p[0])), (20, f(p[1])), (30, "0.0"), (40, f(rr)))
    for a, b, nome, tn, t, agg in ris["assi"]:
        linea(a, b, LAYER_ASSE[nome])
        et = f"{tn:.2f}" if agg else f"{tn:.2f} fuori standard (misura {t:.3f})"
        testo((a + b) / 2 + np.array([0.02, 0.02]), 0.05, et, "SPESSORI")
    for ap in ris["aperture"]:
        lay = "PORTE" if ap["tipo"].startswith("PORTA") else \
            "FINESTRE" if ap["tipo"].startswith("FINESTRA") else "APERTURE"
        for a, b in ap["soglie"]:
            linea(a, b, lay)
        testo(ap["centro"] + np.array([0.03, 0.03]), 0.06, f"{ap['tipo']} {ap['largh']:.2f}", lay)
    for r in ris.get("riseghe", []):
        a, b = r["min"] + o, r["max"] + o
        w((0, "POLYLINE"), (8, "RISEGHE"), (66, 1), (10, "0.0"), (20, "0.0"), (30, "0.0"), (70, 1))
        for x, y in ((a[0], a[1]), (b[0], a[1]), (b[0], b[1]), (a[0], b[1])):
            w((0, "VERTEX"), (8, "RISEGHE"), (10, f(x)), (20, f(y)), (30, "0.0"))
        w((0, "SEQEND"), (8, "RISEGHE"))
        et = f"RISEGA {r['scarto'] * 100:.0f} cm" if r["tipo"] == "RISEGA" else \
            f"SPORGENZA {r['largh'] * 100:.0f}x{r['scarto'] * 100:.0f} cm"
        testo(np.array([r["min"][0], r["max"][1] + 0.02]), 0.05, et, "RISEGHE")
    for k, (tipo, xy, msg, liv) in enumerate(ris["alert"], 1):
        p = xy + o
        lay = "ALERT" if liv == 1 else "NOTE"
        w((0, "CIRCLE"), (8, lay), (10, f(p[0])), (20, f(p[1])), (30, "0.0"), (40, f(0.10 if liv == 1 else 0.06)))
        testo(xy + np.array([0.11, 0.05]), 0.08 if liv == 1 else 0.05, f"{'A' if liv == 1 else 'N'}{k:03d}", lay)
        testo(xy + np.array([0.11, -0.05]), 0.03, f"{tipo}: {msg}", lay + "_TESTI")
    w((0, "ENDSEC"), (0, "EOF"))
    with open(path, "w", encoding="ascii", errors="replace", newline="\r\n") as fh:
        fh.write("".join(out))


def scrivi_alert(path, ris):
    o = ris["origine"]
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        wr = csv.writer(fh, delimiter=";")
        wr.writerow(["id", "livello", "tipo", "x", "y", "messaggio"])
        for k, (tipo, xy, msg, liv) in enumerate(ris["alert"], 1):
            wr.writerow([f"{'A' if liv == 1 else 'N'}{k:03d}", "VERIFICARE" if liv == 1 else "NOTA", tipo,
                         f"{xy[0] + o[0]:.3f}", f"{xy[1] + o[1]:.3f}", msg])


def _disegna_riseghe(ax, ris):
    import matplotlib.pyplot as plt
    o = ris["origine"]
    for r in ris.get("riseghe", []):
        a = r["min"] + o
        d = r["max"] - r["min"]
        ax.add_patch(plt.Rectangle(a, d[0], d[1], fc=(1, 0, 0, 0.22), ec="red", lw=0.9, zorder=6))


def scrivi_anteprima(path, ris):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    col = {"MURI": "black", "ELEMENTI_INTERNI": "tab:olive", "LINEE_INCERTE": "tab:orange",
           "ARREDI": "#b8b8b8", "ELEMENTI_ALTI": "#c58cff", "MACCHINARI": "#c8691e"}
    spe = {"MURI": 1.0, "ARREDI": 0.4, "ELEMENTI_ALTI": 0.5}
    cas = {"PERIMETRALE": "red", "MURO_1": "tab:blue", "MURO_2": "tab:green", "MURO_3": "magenta",
           "MURO_4": "tab:cyan", "NC": "tab:orange"}
    P, o = ris["P"], ris["origine"]
    amp = np.ptp(P, axis=0)
    lato = 24 if len(ris["quote"]) > 1 else 18
    fig, ax = plt.subplots(figsize=(lato, max(4, lato * amp[1] / max(amp[0], 1e-6))))
    passo = max(1, len(P) // 500000)
    ax.plot(P[::passo, 0] + o[0], P[::passo, 1] + o[1], ",", color="#c9d1f2")
    if len(ris["resto"]):
        R = P[ris["resto"]] + o
        ax.plot(R[:, 0], R[:, 1], ".", ms=1.5, color="#ff9999")
    for a, b, nome, tn, t, agg in ris["assi"]:
        ax.plot([a[0] + o[0], b[0] + o[0]], [a[1] + o[1], b[1] + o[1]], "-.", lw=0.5, color=cas[nome])
    for layer, pts, chiusa in ris["polilinee"]:
        q = np.array(list(pts) + ([pts[0]] if chiusa else [])) + o
        ax.plot(q[:, 0], q[:, 1], "-", lw=spe.get(layer, 0.8), color=col.get(layer, "k"),
                zorder=3 if layer == "MURI" else 2)
    for cc, rr in ris["cerchi"]:
        ax.add_patch(plt.Circle(cc + o, rr, fill=False, color="tab:cyan", lw=0.9))
    for ap in ris["aperture"]:
        ca = "#0077cc" if ap["tipo"].startswith("PORTA") else \
            "#009944" if ap["tipo"].startswith("FINESTRA") else "tab:cyan"
        for a, b in ap["soglie"]:
            ax.plot([a[0] + o[0], b[0] + o[0]], [a[1] + o[1], b[1] + o[1]], "-", lw=1.2, color=ca, zorder=4)
        ax.annotate(f"{ap['tipo'].replace('_FUORI_STANDARD', ' f.s.')} {ap['largh']:.2f}", ap["centro"] + o,
                    fontsize=5, color=ca, zorder=5)
    for k, (tipo, xy, msg, liv) in enumerate(ris["alert"], 1):
        cl = "red" if liv == 1 else "#c09000"
        ax.plot(xy[0] + o[0], xy[1] + o[1], "o", ms=9 if liv == 1 else 6, mfc="none", mec=cl, mew=0.8)
        ax.annotate(f"{'A' if liv == 1 else 'N'}{k:03d}", xy + o, xytext=(4, 4), textcoords="offset points",
                    fontsize=5, color=cl)
    ax.set_aspect("equal")
    ax.set_title("Anteprima: nero = muri, blu = porte, verde = finestre, grigio = arredi, viola = elementi alti, "
                 "arancio = linee incerte, tratto-punto = assi, rosso = alert, giallo = note")
    _disegna_riseghe(ax, ris)
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    return True


def scrivi_pianta(path, ris):
    """Disegno pulito: solo muri, aperture e spessori, senza nuvola e senza alert."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    o = ris["origine"]
    muri = [np.array(list(p) + ([p[0]] if ch else [])) + o for lay, p, ch in ris["polilinee"] if lay == "MURI"]
    if not muri:
        return False
    tutti = np.vstack(muri)
    amp = np.ptp(tutti, axis=0)
    lato = 22
    fig, ax = plt.subplots(figsize=(lato, max(4, lato * amp[1] / max(amp[0], 1e-6))))
    for lay, p, ch in ris["polilinee"]:
        q = np.array(list(p) + ([p[0]] if ch else [])) + o
        if lay == "MURI":
            ax.plot(q[:, 0], q[:, 1], "-", color="black", lw=1.3, zorder=3)
        elif lay == "LINEE_INCERTE":
            ax.plot(q[:, 0], q[:, 1], "--", color="tab:orange", lw=0.8, zorder=2)
        elif lay == "ELEMENTI_ALTI":
            ax.plot(q[:, 0], q[:, 1], ":", color="#b090e0", lw=0.7, zorder=1)
        elif lay == "MACCHINARI":
            ax.plot(q[:, 0], q[:, 1], "-", color="#c8691e", lw=0.9, zorder=2)
    for cc, rr in ris["cerchi"]:
        ax.add_patch(plt.Circle(cc + o, rr, fill=False, color="black", lw=1.0))
    for a, b, nome, tn, t, agg in ris["assi"]:
        mm = (a + b) / 2 + o
        ax.annotate(f"{tn * 100:.0f}" + ("" if agg else "*"), mm, fontsize=6, color="#707070",
                    ha="center", va="center", zorder=4,
                    bbox=dict(boxstyle="round,pad=0.1", fc="white", ec="none", alpha=0.8))
    for ap in ris["aperture"]:
        porta = ap["tipo"].startswith("PORTA")
        ca = "#0066cc" if porta else "#009944" if ap["tipo"].startswith("FINESTRA") else "#00a0a0"
        for a, b in ap["soglie"]:
            ax.plot([a[0] + o[0], b[0] + o[0]], [a[1] + o[1], b[1] + o[1]], "-", lw=1.6, color=ca, zorder=4)
        et = ("P" if porta else "F" if ap["tipo"].startswith("FINESTRA") else "A") + \
            f" {ap['largh'] * 100:.0f}" + ("" if ap["agganciata"] else "*")
        ax.annotate(et, ap["centro"] + o, fontsize=8, color=ca, ha="center", va="center", zorder=5,
                    bbox=dict(boxstyle="round,pad=0.15", fc="white", ec=ca, lw=0.5))
    ax.set_aspect("equal")
    ax.set_title("Pianta: muri in nero con spessore in cm, P = porta, F = finestra, larghezze in cm; "
                 "* = misura fuori standard; riquadri rossi = riseghe da valutare; tratteggio arancio = linee incerte")
    _disegna_riseghe(ax, ris)
    fig.savefig(path, dpi=170, bbox_inches="tight")
    plt.close(fig)
    return True


def converti_dwg(dxf, oda):
    """Conversione DXF -> DWG con ODA File Converter (facoltativa)."""
    d_in = tempfile.mkdtemp()
    d_out = os.path.dirname(os.path.abspath(dxf))
    shutil.copy(dxf, d_in)
    try:
        subprocess.run([oda, d_in, d_out, "ACAD2018", "DWG", "0", "1", "*.DXF"], check=True, timeout=300)
        return True
    except Exception as ex:  # noqa: BLE001
        print(f"  conversione DWG non riuscita: {ex}")
        return False
    finally:
        shutil.rmtree(d_in, ignore_errors=True)


# --------------------------------------------------------------------------
# Parametri e main
# --------------------------------------------------------------------------
DEFAULT = dict(
    passo=0.005,              # griglia di decimazione [m]
    k_vicini=12,              # punti usati per la direzione locale
    raggio_vicini=0.05,       # raggio massimo dei vicini [m]
    linearita_min=0.90,
    finestra_ang=6.0,         # gradi attorno alla direzione dominante
    salto_max=0.06,           # distanza lungo la faccia che separa due segmenti [m]
    tol_trasv=0.008,          # distanza trasversale che separa due facce [m]
    tol_doppia=0.015,         # due tracce parallele piu' vicine di cosi' sono la stessa faccia [m]
    rugosita_max=0.004,       # dispersione locale oltre cui la linea non e' una faccia di muro [m]
    freccia_max=0.020,        # scostamento dalla retta oltre cui una faccia viene spezzata [m]
    dev_alert=0.012,          # scostamento dalla retta oltre cui scatta l'alert [m]
    min_punti=4,
    lung_min=0.03,            # lunghezza minima di un segmento [m]
    spessore_min=0.05,
    spessore_max=0.80,
    tol_spessore=0.03,        # tolleranza di aggancio spessori [m]
    tol_apertura=0.03,        # tolleranza di aggancio larghezze aperture [m]
    arrotonda_fuori_standard=0.01,   # le misure fuori standard si arrotondano a questo passo [m] (0 = no)
    risega_min=0.015,       # scarto minimo tra due tratti paralleli per parlare di risega [m]
    risega_max=0.10,        # scarto massimo: oltre e' la forma del muro, non una risega [m]
    tol_apertura_regolare=0.05,   # edificio regolare: tolleranza di aggancio delle aperture (telai e coprifili) [m]
    prolunga_max=6.0,       # edificio regolare: un muro nascosto dagli arredi si prolunga fino al muro che incontra [m]
    porta_min=0.65,         # edificio regolare: larghezza minima di una porta [m]
    debole_max=0.5,         # edificio regolare: una faccia vista a una sola quota (non in alto) per meno di cosi' si scarta
    altezza_davanzale=None, # edificio regolare: altezza del davanzale dal pavimento, se nota [m]
    # sezioni ricavate dalla nuvola campionata, quando le slice non vengono date (altezze dal pavimento)
    # altezze dal pavimento delle tre sezioni; None = scelte dall'analisi delle altezze dell'edificio
    sezione_bassa=None,     # sotto i davanzali [m]
    sezione_media=None,     # fra davanzale e architrave [m]
    sezione_alta=None,      # sopra porte e finestre e sotto travi e cassonetti [m]
    sezione_spessore=0.10,  # spessore di ogni sezione [m]
    muri_allineati=0,       # 1 = edificio regolare: muri allineati e ortogonali, ricostruiti dagli spessori nominali
    allinea_tol=0.02,       # facce parallele entro questa distanza vanno sulla stessa retta [m]
    incrocio_max=0.40,      # distanza entro cui la testata di un muro si appoggia al muro perpendicolare [m]
    quota_pavimento=None,   # quota del pavimento nell'UCS; None = letta dalla nuvola campionata [m]
    muro_sopra_min=1.0,     # con il volume: e' muro se continua almeno cosi' sopra la slice alta [m]
    soffitto_tol=0.40,      # con il volume: oppure se arriva al soffitto entro questa tolleranza [m]
    ortogonale=1,           # 1 = aggancia le facce al telaio ortogonale dell'edificio, 0 = no
    orto_corto=0.5,         # fino a questa lunghezza [m] ...
    orto_tol_corto=4.0,     # ... la faccia si aggancia se devia meno di cosi' [gradi]
    orto_lungo=5.0,         # fino a questa lunghezza [m] ...
    orto_tol_lungo=0.5,     # ... si aggancia se devia meno di cosi' [gradi]; oltre segue il suo andamento
    moduli=1,               # 1 = riconosce le facciate modulari e le rende uguali, 0 = no
    scostamento_max=0.03,   # un muro piu' lontano di cosi' dai punti "si discosta dalla nuvola" [m]
    senza_punti_dist=0.08,  # oltre questa distanza dai punti il tratto e' "senza punti sotto" [m]
    controllo_min=0.05,     # lunghezza minima di un tratto da segnalare [m]
    rettangolo_mezza_larghezza=0.04,   # mezza larghezza dei rettangoli di controllo [m]
    chiusura=1,             # 1 = chiusura finale degli spigoli (unisce, allunga, crea i lati corti logici)
    chiusura_max=0.40,      # distanza massima entro cui un estremo libero viene chiuso [m]
    doppione_max=0.045,     # due linee parallele piu' vicine di cosi' sono la stessa faccia [m]
    muro_sopra_certo=2.0,   # con il volume: se sale almeno cosi' sopra la slice alta e' comunque un muro [m]
    apertura_min=0.40,
    apertura_max=3.50,
    ricostruzione_max=6.0,    # interruzione massima ricostruibile se la faccia opposta e' continua [m]
    ricostruzione_max_senza_conferma=3.0,   # idem, senza faccia opposta [m]
    ricostruito_alert_min=0.20,             # tratto ricostruito oltre cui scatta l'alert [m]
    parallelismo_alert=0.015,
    coerenza_alert=0.010,
    estensione_max=0.15,      # allungamento massimo per chiudere un angolo senza alert [m]
    estensione_angolo_max=0.60,   # allungamento massimo per ricostruire un angolo (con alert) [m]
    lato_ricostruito_max=3.0,     # lato mancante massimo ricostruibile per chiudere un locale [m]
    faccia_singola_min=0.50,
    linea_incerta_min=0.50,
    scala=1.0,                # moltiplicatore per portare le coordinate in metri
)


def main():
    ap = argparse.ArgumentParser(description="Vettorializzazione di slice di nuvola di punti in DXF")
    ap.add_argument("nuvola", nargs="+",
                    help="una slice, oppure piu' slice dello stesso piano a quote diverse (stesso UCS): "
                         ".dwg (punti, formato 2010) .xyz .pts .txt .csv .las .laz .e57")
    ap.add_argument("-o", "--output", help="percorso base dei file in uscita (senza estensione)")
    ap.add_argument("--config", help="file JSON con i parametri (ad esempio quello salvato da una prova precedente)")
    ap.add_argument("--no-prompt", action="store_true", help="non chiedere a video i valori nominali mancanti")
    ap.add_argument("--oda", help="percorso di ODAFileConverter per ottenere anche il DWG")
    ap.add_argument("--completo", action="store_true",
                    help="scrive anche le uscite di lavoro: DXF con tutti i layer, alert, parametri, immagini")
    ap.add_argument("--volume", help="LAS non compresso del piano, campionato a circa 2 cm, stesso UCS delle slice: "
                                     "serve a togliere i falsi muri (macchinari, arredi alti)")
    for k, et, _ in NOMINALI_APERTURE + NOMINALI_MURI:
        ap.add_argument("--" + k.replace("_", "-"), type=float, help=et + " [m]")
    for k, v in DEFAULT.items():
        ap.add_argument("--" + k.replace("_", "-"), type=float if v is None else type(v), help=f"(default {v})")
    a = ap.parse_args()

    par = dict(DEFAULT)
    if a.config:
        with open(a.config, encoding="utf-8") as fh:
            par.update(json.load(fh))
    for k, v in vars(a).items():
        if v is not None and k not in ("nuvola", "output", "config", "no_prompt", "oda", "volume", "completo"):
            par[k] = v

    print(f"vettorializza_slice {VERSIONE}")
    if not a.no_prompt and not a.config:
        print("Valori nominali in metri (Invio = non usato):")
        for k, et, _ in NOMINALI_MURI + NOMINALI_APERTURE:
            if par.get(k) is None and k not in VOCI_VECCHIE:
                r = input(f"  {et}: ").strip().replace(",", ".")
                par[k] = float(r) if r else None

    base = a.output or os.path.splitext(a.nuvola[0])[0] + "_vett"
    slices = []
    for f in a.nuvola:
        print(f"Lettura {os.path.basename(f)}...")
        xyz = leggi_nuvola(f) * par["scala"]
        slices.append(xyz[np.isfinite(xyz).all(1)])
    vol = None
    if a.volume:
        from leggi_punti import leggi_las
        from volume import Volume
        print(f"Lettura {os.path.basename(a.volume)}...")
        pv = leggi_las(a.volume)[0] * par["scala"]
        lo = np.min([s[:, :2].min(0) for s in slices], 0)
        hi = np.max([s[:, :2].max(0) for s in slices], 0)
        vol = Volume(pv, lo, hi)
        print(f"  volume: {len(pv):,} punti, {vol.punti:,} nell'area delle slice")
        del pv
    print("Elaborazione...")
    ris = elabora(slices, par, volume=vol)

    conta = scrivi_dxf_consegna(base + ".dxf", ris, par["scala"])
    print("File scritti:")
    print("  " + base + ".dxf  (" + ", ".join(f"{k} {v}" for k, v in conta.items()) + ")")
    if a.completo:
        # uscite di lavoro: DXF con tutti i layer, elenco degli alert, parametri, immagini
        scrivi_dxf(base + "_completo.dxf", ris, par)
        scrivi_alert(base + "_alert.csv", ris)
        with open(base + "_parametri.json", "w", encoding="utf-8") as fh:
            json.dump(par, fh, indent=2)
        print("  " + base + "_completo.dxf")
        print("  " + base + "_alert.csv")
        print("  " + base + "_parametri.json")
        if scrivi_anteprima(base + "_anteprima.png", ris):
            print("  " + base + "_anteprima.png")
        if scrivi_pianta(base + "_pianta.png", ris):
            print("  " + base + "_pianta.png")
    if a.oda and converti_dwg(base + ".dxf", a.oda):
        print("  " + base + ".dwg")

    cont = {}
    for tipo, _, _, _ in ris["alert"]:
        for t in tipo.split("+"):
            cont[t] = cont.get(t, 0) + 1
    n1 = sum(1 for a in ris["alert"] if a[3] == 1)
    print(f"Muri: {len(ris['muri'])}  Aperture: {len(ris['aperture'])}  "
          f"Alert da verificare: {n1}  Note: {len(ris['alert']) - n1}")
    for ap in ris["aperture"]:
        c = ap["centro"] + ris["origine"]
        print(f"  {ap['tipo']:26s} a ({c[0]:8.2f}, {c[1]:8.2f})  misurata {ap['misura']:.3f}  disegnata {ap['largh']:.2f}")
    for t, n in sorted(cont.items()):
        print(f"  {t}: {n}")


if __name__ == "__main__":
    main()
