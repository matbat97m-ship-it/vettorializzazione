#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Analisi del volume campionato (LAS a 2 cm): per ogni faccia trovata sulle slice dice fin dove
sale in altezza e se arriva a un soffitto. Serve a separare i muri da macchinari e arredi alti.
Dipendenze: numpy."""
import numpy as np


class Volume:
    def __init__(self, xyz, xy_min, xy_max, passo=0.05, dz=0.10, z_min=-0.5, z_max=13.0):
        self.passo, self.dz, self.z0 = passo, dz, z_min
        self.o = np.asarray(xy_min, float) - 1.0
        self.n = np.ceil((np.asarray(xy_max, float) + 1.0 - self.o) / passo).astype(int) + 1
        self.nz = int(np.ceil((z_max - z_min) / dz))
        self.vox = np.zeros((self.n[0], self.n[1], self.nz), bool)
        self.punti = 0
        # xyz: una matrice, oppure una sequenza di matrici (la nuvola letta a pezzi, senza tenerla tutta in memoria)
        pezzi = [xyz] if isinstance(xyz, np.ndarray) else xyz
        self.letti = 0
        for pezzo in pezzi:
            self.letti += len(pezzo)
            for i in range(0, len(pezzo), 1_000_000):     # a blocchi: poca memoria in piu'
                b = np.asarray(pezzo[i:i + 1_000_000], np.float64)
                ij = np.floor((b[:, :2] - self.o) / passo).astype(np.int32)
                k = np.floor((b[:, 2] - z_min) / dz).astype(np.int32)
                m = (ij >= 0).all(1) & (ij < self.n).all(1) & (k >= 0) & (k < self.nz)
                self.vox[ij[m, 0], ij[m, 1], k[m]] = True
                self.punti += int(m.sum())
        self.strati = self.vox.sum((0, 1))                # voxel occupati per fascia di quota

    def pavimento(self, z_sotto):
        """Quota del pavimento: la fascia orizzontale piu' piena sotto la quota data."""
        k = self.iz(z_sotto)
        if k < 1 or self.strati[:k].max() == 0:
            return float(z_sotto)
        j = int(np.argmax(self.strati[:k]))
        return float(self.z0 + (j + 0.5) * self.dz)

    def cima(self):
        """Quota a cui finisce la nuvola (l'ultima fascia con una quantita' di punti apprezzabile)."""
        ok = np.nonzero(self.strati >= 0.01 * max(1, self.strati.max()))[0]
        return float(self.z0 + (ok[-1] + 1) * self.dz) if len(ok) else float("nan")

    def iz(self, z):
        return int(np.clip(np.floor((z - self.z0) / self.dz), 0, self.nz - 1))

    def _col(self, xy):
        ij = np.floor((xy - self.o) / self.passo).astype(int)
        ok = (ij >= 0).all(1) & (ij < self.n).all(1)
        out = np.zeros((len(xy), self.nz), bool)
        out[ok] = self.vox[ij[ok, 0], ij[ok, 1]]
        return out

    def faccia(self, p0, p1, z_alta, z_pav=0.0, soglia=0.35):
        """Profilo verticale di una faccia (coordinate assolute). Restituisce un dizionario:
        h_su = quota fino a cui la faccia continua sopra la slice alta; cop_giu = copertura sotto;
        lato = lato dell'aria (+1/-1/0); h_sof = quota del soffitto sul lato dell'aria (nan se manca);
        pav = frazione di pavimento visibile sui due lati."""
        p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
        L = float(np.linalg.norm(p1 - p0))
        e = (p1 - p0) / max(L, 1e-9)
        nrm = np.array([-e[1], e[0]])
        nu = max(1, int(round(L / 0.10)))
        t = (np.arange(nu * 4) + 0.5) / (nu * 4) * L
        base = p0 + t[:, None] * e
        occ = np.zeros((len(t), self.nz), bool)
        for d in (-0.03, 0.0, 0.03):
            occ |= self._col(base + d * nrm)
        occ = occ.reshape(nu, 4, self.nz).any(1)
        cov = occ.mean(0)
        ia, ip = self.iz(z_alta), self.iz(z_pav + 0.3)
        k, buchi, top = ia, 0, ia
        while k < self.nz and buchi <= 3:
            if cov[k] >= soglia:
                top, buchi = k, 0
            else:
                buchi += 1
            k += 1
        h_su = self.z0 + (top + 1) * self.dz if cov[ia] >= soglia or top > ia else z_alta
        cop_giu = float(cov[ip:ia + 1].mean())
        cop_1m = float(cov[max(ip, ia - int(round(1.0 / self.dz))):ia + 1].mean())   # nel metro sotto la slice
        # lati: pavimento visibile e quota della prima cosa sopra la slice alta
        ipav = self.iz(z_pav + 0.25)
        ris = {}
        for segno in (1, -1):
            pav, zs = [], []
            for d in (0.15, 0.25, 0.35, 0.45, 0.55):
                c = self._col(base[::2] + segno * d * nrm)
                pav.append(c[:, :ipav + 1].any(1))
                sopra = c[:, ia:]          # il soffitto puo' essere appena sopra la slice alta
                primo = np.where(sopra.any(1), sopra.argmax(1), -1)
                zs.append(np.where(primo >= 0, self.z0 + (ia + primo) * self.dz, np.nan))
            pav = np.array(pav).mean()
            zs = np.array(zs)
            ris[segno] = (float(pav), float(np.nanmedian(zs)) if np.isfinite(zs).mean() > 0.3 else np.nan)
        lato = 1 if ris[1][0] > ris[-1][0] + 0.15 else -1 if ris[-1][0] > ris[1][0] + 0.15 else 0
        # soffitto: quello dei due lati piu' vicino alla quota a cui la faccia finisce
        v = [x[1] for x in ris.values() if np.isfinite(x[1])]
        h_sof = min(v, key=lambda q: abs(q - h_su)) if v else np.nan
        return dict(L=L, h_su=float(h_su), cop_giu=cop_giu, cop_1m=cop_1m, lato=lato, h_sof=h_sof,
                    tetto=bool(h_su >= self.cima() - 0.15),
                    pav=(ris[1][0], ris[-1][0]), sof=(ris[1][1], ris[-1][1]), cov=cov)


def giudica(v, z_rif, tol=0.40, sopra_min=1.0, distacco_max=2.5, sopra_certo=2.0):
    """Dal profilo di una faccia dice se e' un muro. Regola:
    - si guarda il soffitto dal lato dell'aria (dove si vede il pavimento); se il pavimento non si vede
      da nessuna parte si guardano tutti e due i lati;
    - e' un muro se finisce dove c'e' il soffitto, oppure se sale ben oltre la quota di riferimento
      senza restare molto piu' basso del soffitto (un macchinario alto sotto una copertura alta);
    - senza soffitto (esterno) conta solo quanto sale;
    - una faccia che sale molto oltre la quota di riferimento e' comunque un muro.
    Restituisce (vero, quota del soffitto usata)."""
    lati = [k for k in (0, 1) if v["pav"][k] >= 0.30] or [0, 1]
    sof = [v["sof"][k] for k in lati if np.isfinite(v["sof"][k])]
    sale = v["h_su"] - z_rif >= sopra_min
    if v["h_su"] - z_rif >= sopra_certo:        # sale molto: muro anche se sopra continua in vetro o arretra
        return True, float(min(sof, key=lambda q: abs(q - v["h_su"]))) if sof else float("nan")
    if not sof:                                 # esterno: conta quanto sale, o se arriva dove finisce la nuvola
        return bool(sale or v.get("tetto")), float("nan")
    vicino = min(sof, key=lambda q: abs(q - v["h_su"]))
    # arriva al soffitto, oppure lo supera (controsoffitto, trave, nuvola tagliata poco sopra): e' un muro;
    # un macchinario si ferma sotto e sopra ha aria
    vero = v["h_su"] >= vicino - tol or v.get("tetto") or (sale and vicino - v["h_su"] <= distacco_max)
    return bool(vero), float(vicino)


def _picchi(h, da, a, minimo=150):
    """Picchi di un istogramma (indice, peso) fra gli indici da e a: massimi locali della somma su tre livelli
    che superano il 30% del massimo e 1,6 volte la mediana della zona."""
    h = np.asarray(h, float)
    a = min(a, len(h) - 1)
    if a - da < 2:
        return []
    h3 = np.convolve(h, np.ones(3), mode="same")
    zona = h3[da:a + 1]
    if zona.max() < minimo:
        return []
    soglia = max(1.6 * float(np.median(zona)), 0.3 * float(zona.max()), minimo)
    out = []
    for k in range(da, a + 1):
        if h3[k] >= soglia and h3[k] >= h3[max(k - 3, 0):k + 4].max():
            j = np.arange(max(k - 1, 0), min(k + 2, len(h)))
            out.append((float((j * h[j]).sum() / max(h[j].sum(), 1.0)), float(h3[k])))
    return out


def analizza_altezze(V, zp=None, voxel_blocco=3_000_000):
    """Prima di tagliare le sezioni: legge dalla griglia del volume le altezze dell'edificio.
    Colonna per colonna (celle di 5 cm) guarda come sono distribuiti i punti in verticale:
    - stanza: pavimento e soffitto, vuoto in mezzo -> altezza del soffitto in quel punto;
    - sopra un'apertura: punti dal soffitto in giu' per almeno mezzo metro e poi vuoto -> architrave;
    - sotto una finestra: punti dal pavimento in su per almeno 30 cm, poi vuoto fino all'architrave -> davanzale;
    e, fascia per fascia (10 cm), quanti voxel appartengono a tratti verticali lunghi (muri) e quanti a tratti
    corti (arredi, oggetti, davanzali, architravi, travi): serve a evitare le altezze sporche.
    Le altezze restituite sono in metri dal pavimento."""
    dz = V.dz
    strati = V.strati.astype(float)
    pieni = np.nonzero(strati > 0.002 * max(1.0, strati.max()))[0]
    if len(pieni) < 10:
        raise ValueError("Nella nuvola campionata non si riconoscono pavimento e soffitto")
    k0, k1 = int(pieni[0]), int(pieni[-1])
    if zp is None:
        kf = k0 + int(np.argmax(strati[k0:(k0 + k1) // 2 + 1]))   # pavimento: la fascia piu' piena nella meta' bassa
        zp = V.z0 + (kf + 0.5) * dz
    else:
        kf = V.iz(zp)
    delta = V.z0 + (kf + 0.5) * dz - zp                    # centro della fascia k: k * dz + delta dal pavimento
    nzs = k1 - kf + 1
    m18 = int(round(1.8 / dz))
    if nzs <= m18 + 3:
        raise ValueError("La nuvola campionata e' troppo bassa per riconoscere le stanze")
    nx, ny = V.vox.shape[:2]
    blocco = max(4, int(voxel_blocco // max(1, ny * nzs)))
    muri = np.zeros(nzs)
    corti = np.zeros(nzs)
    ist_soff = np.zeros(nzs + 1)
    ist_arch = np.zeros(nzs + 1)
    ist_dav = np.zeros(nzs + 1)
    arch_fin = []
    colonne = 0
    for i in range(0, nx, blocco):
        A = V.vox[i:i + blocco, :, kf:k1 + 1]
        if not A.any():
            continue
        A = A.copy()
        A[:, :, 1:-1] |= A[:, :, :-2] & A[:, :, 2:]        # chiude i buchi di un solo voxel lungo la verticale
        colonne += int(A.any(2).sum())
        # lunghezza del tratto verticale a cui appartiene ogni voxel
        u = np.zeros(A.shape, np.int16)
        u[:, :, 0] = A[:, :, 0]
        for k in range(1, nzs):
            u[:, :, k] = (u[:, :, k - 1] + 1) * A[:, :, k]
        for k in range(nzs - 2, -1, -1):
            m = A[:, :, k] & A[:, :, k + 1]
            u[:, :, k][m] = u[:, :, k + 1][m]
        muri += (u >= 10).sum((0, 1))
        corti += ((u > 0) & (u <= 3)).sum((0, 1))
        del u
        R = A[:, :, ::-1]
        ha = A[:, :, m18:].any(2)                          # c'e' qualcosa sopra 1,8 m
        idx = R.argmax(2)                                  # dall'alto: primo voxel occupato
        t = nzs - 1 - idx                                  # fascia del soffitto (o della cima del muro)
        c = np.cumsum(~R, axis=2, dtype=np.int16)
        f0 = np.take_along_axis(c, idx[:, :, None], 2)
        corsa = (c == f0).sum(2) - (idx > 0)               # voxel occupati di fila, dal soffitto in giu'
        del c
        arch = t - corsa + 1                               # fascia piu' bassa della corsa
        b0 = A[:, :, :4].argmax(2)                         # corsa dal pavimento in su
        parte = A[:, :, :4].any(2)
        cs = np.cumsum(~A, axis=2, dtype=np.int16)
        g0 = np.take_along_axis(cs, b0[:, :, None], 2)
        su = (cs == g0).sum(2) - (b0 > 0)
        del cs
        dav = b0 + su                                      # prima fascia vuota sopra la corsa dal pavimento
        stanza = ha & A[:, :, :2].any(2) & (corsa <= 3)    # pavimento e soffitto, niente muro
        ist_soff += np.bincount(t[stanza], minlength=nzs + 1)[:nzs + 1]
        # sopra un'apertura: corsa di almeno 30 cm che si ferma sopra 1,6 m, con vuoto sotto
        cand = ha & (corsa >= 3) & (arch >= int(round(1.6 / dz)))
        if cand.any():
            ii, jj = np.nonzero(cand)
            a = arch[ii, jj]
            sotto = np.zeros(len(ii), int)
            for d in range(2, 7):
                sotto += A[ii, jj, np.clip(a - d, 0, nzs - 1)]
            ok = sotto <= 1
            ii, jj, a = ii[ok], jj[ok], a[ok]
            ist_arch += np.bincount(a, minlength=nzs + 1)[:nzs + 1]
            s = dav[ii, jj]
            fin = parte[ii, jj] & (su[ii, jj] >= 3) & (s >= int(round(0.3 / dz))) & (s <= a - 5)
            # fra davanzale e architrave quasi vuoto (telai e vetri lasciano qualche punto)
            cu = np.cumsum(A[ii, jj, :], axis=1, dtype=np.int16)
            dentro = (np.take_along_axis(cu, (a - 1)[:, None], 1)[:, 0]
                      - np.take_along_axis(cu, np.clip(s, 0, nzs - 1)[:, None], 1)[:, 0])
            fin &= dentro <= 0.4 * np.maximum(a - 1 - s, 1)
            ist_dav += np.bincount(s[fin], minlength=nzs + 1)[:nzs + 1]
            arch_fin.append(a[fin])

    def alt(k):                                            # bordo inferiore della fascia k, dal pavimento
        return float((k - 0.5) * dz + delta)
    out = dict(pavimento=float(zp), dz=float(dz), delta=float(delta), fasce=int(nzs), colonne=colonne,
               area=float(colonne * V.passo ** 2), soffitto_min=None, soffitto=None, soffitto_max=None,
               soffitti=[], architravi=[], davanzali=[], muri=muri.tolist(), corti=corti.tolist(),
               cima=float(nzs * dz + delta))
    tot = ist_soff.sum()
    if tot >= 200:
        cum = np.cumsum(ist_soff) / tot
        q = [int(np.searchsorted(cum, f)) for f in (0.05, 0.5, 0.95)]
        out.update(soffitto_min=float(q[0] * dz + delta), soffitto=float(q[1] * dz + delta),
                   soffitto_max=float(q[2] * dz + delta))
        # altezze di soffitto piu' estese: (altezza, metri quadri)
        ordine = np.argsort(ist_soff)[::-1]
        out["soffitti"] = [(float(k * dz + delta), float(ist_soff[k] * V.passo ** 2))
                           for k in ordine[:4] if ist_soff[k] >= 0.05 * tot]
    k_alto = int(round(((out["soffitto_min"] or out["cima"]) - 0.2 - delta) / dz))
    out["architravi"] = [(alt(k), n) for k, n in _picchi(ist_arch, int(round(1.6 / dz)), k_alto)]
    out["davanzali"] = [(alt(k), n) for k, n in _picchi(ist_dav, int(round(0.3 / dz)), int(round(1.6 / dz)), minimo=100)]
    out["colonne_architrave"] = int(ist_arch.sum())
    out["colonne_davanzale"] = int(ist_dav.sum())
    return out


def scegli_sezioni(an, richieste=(None, None, None)):
    """Dalle altezze trovate sceglie dove tagliare le tre sezioni (metri dal pavimento):
    - alta: sopra gli architravi delle porte, sotto travi, cassonetti e soffitti;
    - media: fra davanzali e architravi;
    - bassa: sotto i davanzali, alla prima altezza in cui i muri si vedono bene.
    Si parte dalle altezze consuete (0,20 / 1,50 / 2,70 m) e ci si sposta solo dove l'edificio lo richiede:
    fra le fasce ammesse si scartano quelle sporche (punteggio = voxel di muro meno voxel di oggetti, sotto
    l'80% della fascia migliore) e si prende la piu' vicina all'altezza consueta.
    Restituisce (quote, motivi): tre altezze e tre frasi che spiegano la scelta."""
    dz, delta = an["dz"], an["delta"]
    n = an["fasce"]
    h = np.arange(n) * dz + delta
    punti = np.asarray(an["muri"], float) - np.asarray(an["corti"], float)
    H = an.get("soffitto_min") or an["cima"]
    arch = [z for z, _ in an.get("architravi", [])]
    porte = next((z for z in arch if 1.8 <= z <= 2.6), None)
    sopra = [z for z in arch if porte is None or z >= porte + 0.4]
    dav = an.get("davanzali", [])
    S = max(dav, key=lambda x: x[1])[0] if dav else None

    def scegli(lo, hi, consueta, vietate=()):
        ok = (h >= lo - 1e-6) & (h <= hi + 1e-6)
        for z in vietate:
            ok &= np.abs(h - z) > 0.15
        k = np.nonzero(ok)[0]
        if not len(k):
            return None, False
        meglio = punti[k].max()
        buone = k[punti[k] >= meglio - 0.2 * abs(meglio)]
        j = buone[np.argmin(np.abs(h[buone] - consueta) - 1e-9 * punti[buone])]
        return float(h[j]), bool(abs(h[j] - consueta) > 0.75 * dz and ok[np.argmin(np.abs(h - consueta))]
                                 and np.argmin(np.abs(h - consueta)) not in buone)

    quote, motivi = [None, None, None], ["", "", ""]
    # alta
    lo = porte + 0.20 if porte is not None else 2.30
    hi = H - 0.25
    if richieste[2] is not None:
        quote[2], motivi[2] = float(richieste[2]), "indicata nel questionario"
    else:
        if hi < lo:                                       # soffitti bassi: poco spazio sopra le porte
            lo = max(1.9, min(lo, hi) - 0.10)
            hi = max(hi, lo)
        q, sporca = scegli(lo, hi, 2.70, sopra)
        if q is None:
            q, sporca = scegli(lo, hi, 2.70)
        if q is None:
            q = float(min(max(2.70, lo), hi))
        quote[2] = q
        motivi[2] = ("sopra gli architravi delle porte" if porte is not None else "sopra le porte")
        motivi[2] += " e sotto travi e soffitti" + (", evitando una fascia con elementi sporgenti" if sporca else "")
    # media
    if richieste[1] is not None:
        quote[1], motivi[1] = float(richieste[1]), "indicata nel questionario"
    else:
        lo = S + 0.25 if S is not None else 1.10
        hi = porte - 0.40 if porte is not None else 1.80
        hi = min(hi, quote[2] - 0.40)
        if hi < lo:
            lo = hi = max(0.6, min((lo + hi) / 2, quote[2] - 0.40))
        q, sporca = scegli(lo, hi, 1.50)
        if q is None:
            q = float(np.clip(1.50, lo, hi))
        quote[1] = q
        motivi[1] = ("fra davanzali e architravi" if S is not None and porte is not None else
                     "sopra i davanzali" if S is not None else "sotto gli architravi" if porte is not None else
                     "a meta' altezza") + (", evitando una fascia ingombra di oggetti" if sporca else "")
    # bassa
    if richieste[0] is not None:
        quote[0], motivi[0] = float(richieste[0]), "indicata nel questionario"
    else:
        hi = min(S - 0.30, 1.0) if S is not None and S >= 0.75 else 1.0
        hi = min(hi, quote[1] - 0.40)
        q, sporca = scegli(0.15, max(hi, 0.15), 0.20)
        if q is None:
            q = 0.20
        quote[0] = q
        sotto = S is not None and S >= 0.75
        if sporca:
            motivi[0] = ("sotto i davanzali, " if sotto else "") + "alla prima altezza in cui i muri non sono coperti da oggetti o battiscopa"
        else:
            motivi[0] = "sotto i davanzali" if sotto else "vicino al pavimento"
    return [round(float(q), 2) for q in quote], motivi
