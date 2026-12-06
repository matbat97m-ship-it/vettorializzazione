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
        for i in range(0, len(xyz), 1_000_000):           # a blocchi: poca memoria in piu'
            b = np.asarray(xyz[i:i + 1_000_000], np.float64)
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
