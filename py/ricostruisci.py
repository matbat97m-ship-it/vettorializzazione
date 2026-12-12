#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ricostruzione dei muri per edifici regolari (muri allineati e ortogonali, spessori noti dal questionario).
Parte dalle facce di muro gia' riconosciute e costruisce i muri come fasce di spessore nominale:
allinea le facce, le accoppia per spessore, chiude gli incroci, cerca porte e finestre confrontando le
slice e restituisce il contorno dei muri gia' chiuso. Dipendenze: numpy."""
import numpy as np

PASSO = 0.05


def _occ(t, t0, nb):
    o = np.zeros(nb, bool)
    if len(t):
        o[np.clip(((np.asarray(t) - t0) / PASSO).astype(int), 0, nb - 1)] = True
    return o


def _contorno(R):
    """Contorno dell'unione di rettangoli (x0, x1, y0, y1) con i lati sugli assi."""
    xs = np.unique(np.round([x for r in R for x in r[:2]], 4))
    ys = np.unique(np.round([y for r in R for y in r[2:]], 4))
    G = np.zeros((len(xs) + 1, len(ys) + 1), bool)
    for x0, x1, y0, y1 in R:
        i0, i1 = np.searchsorted(xs, round(x0, 4)), np.searchsorted(xs, round(x1, 4))
        j0, j1 = np.searchsorted(ys, round(y0, 4)), np.searchsorted(ys, round(y1, 4))
        G[i0 + 1:i1 + 1, j0 + 1:j1 + 1] = True
    seg = []
    D = G[1:, :] != G[:-1, :]
    for i in range(len(xs)):
        j = 1
        while j < len(ys):
            if D[i, j]:
                k = j
                while k + 1 < len(ys) and D[i, k + 1] and G[i, k + 1] == G[i, j]:
                    k += 1
                seg.append(((xs[i], ys[j - 1]), (xs[i], ys[k])))
                j = k + 1
            else:
                j += 1
    D = G[:, 1:] != G[:, :-1]
    for j in range(len(ys)):
        i = 1
        while i < len(xs):
            if D[i, j]:
                k = i
                while k + 1 < len(xs) and D[k + 1, j] and G[k + 1, j] == G[i, j]:
                    k += 1
                seg.append(((xs[i - 1], ys[j]), (xs[k], ys[j])))
                i = k + 1
            else:
                i += 1
    return seg


def ricostruisci(segs, E, N, P, Qi, qa, qm, qb, par, nom_muri, nom_ap, log=print, vol=None):
    T = sorted(set(float(x) for x in nom_muri.values()))
    tol = par["tol_spessore"]
    tol_ap = par.get("tol_apertura_regolare", par["tol_apertura"])
    reach = par.get("incrocio_max", 0.40)
    vivi = [s for s in segs if not s.rimosso and s.cat == "MURO" and not s.irregolare and s.u1 - s.u0 >= 0.15]
    svil = {}
    for s in vivi:
        svil[s.cls] = svil.get(s.cls, 0.0) + s.u1 - s.u0
    e = np.asarray(E[max(svil, key=svil.get)], float)
    e = e / np.linalg.norm(e)
    n = np.array([-e[1], e[0]])
    UV = np.column_stack([P @ e, P @ n])

    def fuori(u, v):
        return u * e + v * n

    # ---- facce nel telaio dell'edificio -------------------------------------------------------
    facce, oblique = [], []
    n_deboli = 0
    for s in vivi:
        lq = getattr(s, "lq", None)
        if lq is not None and len(lq) > max(qa, qm, qb):
            L_ = s.u1 - s.u0
            v_ = getattr(s, "vol", None)
            sale_ = bool(v_) and v_.get("cop_giu", 0) >= 0.6 and (v_.get("tetto") or v_.get("cop_1m", 0) >= 0.6)
            if not sale_ and lq[qa] < 0.25 * L_ and sum(lq[q] >= 0.25 * L_ for q in (qm, qb)) < 2 \
                    and max(lq[qm], lq[qb]) < par.get("debole_max", 0.5) * L_:
                n_deboli += 1
                continue                               # vista a una sola quota e non in alto: arredo, pannello
        ec, nc = np.asarray(E[s.cls], float), np.asarray(N[s.cls], float)
        a = s.u0 * ec + (s.s * s.u0 + s.c) * nc
        b = s.u1 * ec + (s.s * s.u1 + s.c) * nc
        A, B = np.array([a @ e, a @ n]), np.array([b @ e, b @ n])
        d = np.abs(B - A)
        if d[1] <= 0.035 * d[0]:
            facce.append(dict(o=0, off=(A[1] + B[1]) / 2, t0=min(A[0], B[0]), t1=max(A[0], B[0]), usi=[], s=s))
        elif d[0] <= 0.035 * d[1]:
            facce.append(dict(o=1, off=(A[0] + B[0]) / 2, t0=min(A[1], B[1]), t1=max(A[1], B[1]), usi=[], s=s))
        else:
            oblique.append((a, b))

    # ---- una faccia vista solo nella sezione alta, con accanto (entro 12 cm) la stessa parete vista piu' in
    #      basso, e' una cornice, una trave o un cassonetto: il piano del muro e' quello visto piu' in basso ----
    n_cornici = 0
    def _quote(f):
        lq = getattr(f["s"], "lq", None)
        L_ = max(f["t1"] - f["t0"], 1e-6)
        return None if lq is None else (lq[qb] / L_, lq[qm] / L_, lq[qa] / L_)
    tenute = []
    for f in facce:
        qf = _quote(f)
        if qf is not None and max(qf[0], qf[1]) < 0.10 and par.get("togli_cornici", 0):
            coperto = 0.0
            for g in facce:
                qg = _quote(g)
                if g is f or g["o"] != f["o"] or qg is None or max(qg[0], qg[1]) < 0.25:
                    continue
                if 0.02 < abs(g["off"] - f["off"]) <= 0.12:
                    coperto += max(0.0, min(f["t1"], g["t1"]) - max(f["t0"], g["t0"]))
            if coperto >= 0.30 * (f["t1"] - f["t0"]):
                n_cornici += 1
                continue
        tenute.append(f)
    facce = tenute

    # ---- allineamento: facce parallele quasi sulla stessa retta vanno sulla stessa retta ------
    at = par.get("allinea_tol", 0.02)
    for o in (0, 1):
        F = sorted((f for f in facce if f["o"] == o), key=lambda f: f["off"])
        i = 0
        while i < len(F):
            j = i
            while j + 1 < len(F) and F[j + 1]["off"] - F[j]["off"] <= at and F[j + 1]["off"] - F[i]["off"] <= 2 * at:
                j += 1
            w = [f["t1"] - f["t0"] for f in F[i:j + 1]]
            m = float(np.average([f["off"] for f in F[i:j + 1]], weights=w))
            for f in F[i:j + 1]:
                f["off"] = m
            i = j + 1

    idx = {q: np.nonzero(Qi == q)[0] for q in (qa, qm, qb)}

    def pieno(o, lo, hi, t0, t1):
        """quota del tratto che ha punti dentro lo spessore, alla quota in cui ne ha meno: dentro un muro non
        c'e' nulla, ma a una quota possono esserci telai, ante chiuse, davanzali o un piano diverso della parete"""
        mg = max(0.025 if hi - lo > 0.13 else 0.02, 0.25 * (hi - lo))      # si guarda solo il nucleo
        if hi - lo - 2 * mg < 0.015 or t1 - t0 < PASSO:
            return 0.0
        nb = max(1, int((t1 - t0) / PASSO))
        out = 1.0
        for q in (qa, qm, qb):
            c, r = UV[idx[q], 1 - o], UV[idx[q], o]
            m = (c > lo + mg) & (c < hi - mg) & (r >= t0) & (r <= t1)
            out = min(out, float(_occ(r[m], t0, nb).mean()))
        return out

    def _pav(o, lo, hi, t0, t1):
        V = vol["volume"]
        nb = max(1, int((t1 - t0) / PASSO))
        tc = t0 + (np.arange(nb) + 0.5) * PASSO
        cc = (lo + hi) / 2
        xy = np.outer(tc, e) + cc * n if o == 0 else cc * e + np.outer(tc, n)
        I = V._col(vol["origine"] + xy)
        zp = vol["z_pav"]
        return I[:, V.iz(zp - 0.10):V.iz(zp + 0.10) + 1].any(1)

    def pavimento_dentro(o, lo, hi, t0, t1, sottile=False):
        """quota del tratto in cui la nuvola vede il pavimento dentro lo spessore, sulla linea d'asse
        (per l'accoppiamento solo muri da 25 cm in su: sotto, i voxel non separano il muro dal pavimento accanto)"""
        if vol is None or (hi - lo < 0.25 and not sottile) or t1 - t0 < 2 * PASSO:
            return 0.0
        return float(_pav(o, lo, hi, t0, t1).mean())

    def non_muro(o, lo, hi, t0, t1, sottile=False):
        """vero se dentro lo spessore il pavimento si vede per piu' di meta' del tratto, senza contare i varchi
        larghi come un'apertura e chiusi da muro sui due lati (quelli sono porte)"""
        if vol is None or (hi - lo < 0.25 and not sottile) or t1 - t0 < 2 * PASSO:
            return False
        pv = _pav(o, lo, hi, t0, t1)
        nb, i, conta = len(pv), 0, 0
        while i < nb:
            if not pv[i]:
                i += 1
                continue
            j = i
            while j < nb and (pv[j] or pv[j:j + 3].any()):
                j += 1
            if i == 0 or j >= nb or (j - i) * PASSO > par["apertura_max"]:
                conta += j - i
            i = j + 1
        return bool(conta > 0.5 * nb)

    def scavalcato(a, g0, g1, soglia=0.5):
        """nel varco il muro c'e' in alto (sopra porte e finestre) o in basso (sotto i davanzali)"""
        nb = max(1, int((g1 - g0) / PASSO))
        for q in (qa, qb):
            c, r = UV[idx[q], 1 - a["o"]], UV[idx[q], a["o"]]
            m = (r >= g0) & (r <= g1) & (c >= a["lo"] - 0.12) & (c <= a["hi"] + 0.12)
            if _occ(r[m], g0, nb).mean() >= soglia:
                return True
        return False

    # ---- accoppiamento per spessore: prima i nominali, poi le misure fuori standard ----------
    def spessore(d):
        t = min(T, key=lambda x: abs(x - d))
        return (t, True) if abs(t - d) <= tol else (round(d, 2), False)

    def in_alto(f):
        lq = getattr(f["s"], "lq", None)
        return lq is None or lq[qa] >= 0.25 * (f["t1"] - f["t0"])

    d_min = max(0.08, T[0] - 0.02)                     # due piani piu' vicini non sono le facce di un muro
    cand = []
    for o in (0, 1):
        F = [f for f in facce if f["o"] == o]
        for i in range(len(F)):
            for j in range(i + 1, len(F)):
                a, b = F[i], F[j]
                d = abs(a["off"] - b["off"])
                if d < d_min or d > max(T[-1] + tol, 0.65):
                    continue
                t, nominale = spessore(d)
                t0, t1 = max(a["t0"], b["t0"]), min(a["t1"], b["t1"])
                if t1 - t0 < (0.30 if nominale else 0.80):
                    continue
                if pieno(o, min(a["off"], b["off"]), max(a["off"], b["off"]), t0, t1) > 0.35:
                    continue
                if non_muro(o, min(a["off"], b["off"]), max(a["off"], b["off"]), t0, t1,
                            sottile=not (in_alto(a) and in_alto(b))):
                    continue                           # in mezzo si vede il pavimento: anta, pannello, nicchia
                if not nominale and not all(in_alto(f_) for f_ in (a, b)):
                    continue                           # spessore fuori elenco: le due facce devono salire
                cand.append((t1 - t0 - (2.0 * abs(t - d) if nominale else 0.6), len(cand), a, b, t, t0, t1))
    cand.sort(key=lambda c: -c[0])
    S = []
    for _, _, a, b, t, t0, t1 in cand:
        if any(min(t1, u1) - max(t0, u0) > 0.30 for f in (a, b) for u0, u1 in f["usi"]):
            continue
        lo_, hi_ = min(a["off"], b["off"]), max(a["off"], b["off"])
        if any(s_["o"] == a["o"] and min(s_["hi"], hi_) - max(s_["lo"], lo_) > 0.02
               and min(s_["t1"], t1) - max(s_["t0"], t0) > 0.30 for s_ in S):
            continue                                   # li' c'e' gia' un muro: e' un altro piano della stessa parete
        a["usi"].append((t0, t1))
        b["usi"].append((t0, t1))
        c = (a["off"] + b["off"]) / 2
        S.append(dict(o=a["o"], lo=c - t / 2, hi=c + t / 2, t0=t0, t1=t1, t=t, ap=[], cert=True, ff=(a, b)))
    n_coppie = len(S)

    # ---- facce rimaste sole: l'altra faccia si cerca nei punti; deve salire fino al soffitto ---
    n_sole = 0
    diario = []
    passi = np.arange(d_min, 0.625, 0.01)
    sole = []
    for f in facce:
        liberi = [(f["t0"], f["t1"])]
        for u0, u1 in sorted(f["usi"]):
            liberi = [x for a0, a1 in liberi for x in ((a0, min(a1, u0)), (max(a0, u1), a1)) if x[1] - x[0] > 0.05]
        sole += [(a1 - a0, len(sole) + k, f, a0, a1) for k, (a0, a1) in enumerate(liberi) if a1 - a0 >= 0.60]
    for _, _, f, a0, a1 in sorted(sole, key=lambda x: -x[0]):
        lq = getattr(f["s"], "lq", None)
        if lq is not None and lq[qa] < 0.5 * (f["t1"] - f["t0"]) and max(lq[qm], lq[qb]) < 0.25 * (f["t1"] - f["t0"]):
            continue                                   # vista poco e solo in alto: cornice, veletta, trave
        if lq is not None and lq[qa] < 0.10 * (f["t1"] - f["t0"]) and f["t1"] - f["t0"] <= par["apertura_max"]:
            continue                                   # corta e mai vista in alto: anta, pannello, arredo
        nb = max(1, int((a1 - a0) / PASSO))
        c, r = UV[:, 1 - f["o"]], UV[:, f["o"]]
        dentro = (r >= a0) & (r <= a1)
        prove = []
        for lato in (1, -1):
            for d in passi:
                q = f["off"] + lato * d
                mq = dentro & (np.abs(c - q) <= 0.015)
                fr = float(_occ(r[mq], a0, nb).mean())
                if fr >= 0.30:
                    frq = {q_: float(_occ(r[mq & (Qi == q_)], a0, nb).mean()) for q_ in (qa, qm, qb)}
                    if frq[qa] < 0.2 and sum(frq[q_] >= 0.2 for q_ in (qm, qb)) < 2:
                        continue                       # vista a una sola quota e non in alto
                    t, nominale = spessore(d)
                    prove.append((fr + (0.15 if nominale else 0.0) - abs(t - d), q, t, lato, frq[qm]))
        dia = dict(o=f["o"], off=round(f["off"], 3), a0=round(a0, 2), a1=round(a1, 2), prove=[])
        diario.append(dia)
        for _p, q, t, lato, _fm in sorted(prove, reverse=True)[:4]:
            lo, hi = sorted((f["off"], q))
            # tratti in cui non c'e' gia' un muro nello stesso spessore
            tratti = [(a0, a1)]
            for s in S:
                if s["o"] == f["o"] and min(s["hi"], hi) - max(s["lo"], lo) > 0.02:
                    tratti = [x for b0, b1 in tratti for x in ((b0, min(b1, s["t0"])), (max(b0, s["t1"]), b1))
                              if x[1] - x[0] >= 0.60]
            fatto = False
            for b0, b1 in tratti:
                pn = pieno(f["o"], lo, hi, b0, b1)
                if pn > 0.35:
                    dia["prove"].append((round(q - f["off"], 2), round(_p, 2), "pieno %.2f" % pn))
                    continue
                if non_muro(f["o"], lo, hi, b0, b1):
                    dia["prove"].append((round(q - f["off"], 2), round(_p, 2), "pavimento"))
                    continue
                nb2 = max(1, int((b1 - b0) / PASSO))
                m2 = (r >= b0) & (r <= b1) & (np.abs(c - q) <= 0.015)
                if float(_occ(r[m2], b0, nb2).mean()) < 0.25:
                    dia["prove"].append((round(q - f["off"], 2), round(_p, 2), "pochi punti"))
                    continue
                if vol is not None:
                    pa, pb = (fuori(b0, q), fuori(b1, q)) if f["o"] == 0 else (fuori(q, b0), fuori(q, b1))
                    if not vol["sale"](pa, pb):
                        dia["prove"].append((round(q - f["off"], 2), round(_p, 2), "non sale"))
                        continue
                dia["prove"].append((round(q - f["off"], 2), round(_p, 2), "ok"))
                cm = (lo + hi) / 2
                f["usi"].append((b0, b1))
                S.append(dict(o=f["o"], lo=cm - t / 2, hi=cm + t / 2, t0=b0, t1=b1, t=t, ap=[], cert=False, ff=(f, None),
                              meta2=_fm))
                n_sole += 1
                fatto = True
            if fatto:
                break

    # ---- muri allineati: una faccia rimasta sola, sulla stessa retta della faccia di un muro vicino, e' lo
    #      stesso muro e ne prende lo spessore (l'altra faccia e' nascosta) --------------------------------
    n_allineati = 0
    for f in facce:
        liberi = [(f["t0"], f["t1"])]
        for u0, u1 in sorted(f["usi"]):
            liberi = [x for a0, a1 in liberi for x in ((a0, min(a1, u0)), (max(a0, u1), a1)) if x[1] - x[0] > 0.05]
        for a0, a1 in liberi:
            if a1 - a0 < 0.30:
                continue
            best = None
            for a in S:
                gap_ = max(a["t0"], a0) - min(a["t1"], a1)
                if a["o"] != f["o"] or gap_ > par["apertura_max"]:
                    continue
                if min(abs(a["lo"] - f["off"]), abs(a["hi"] - f["off"])) > 0.025:
                    continue
                if gap_ > 1.0 and not scavalcato(a, min(a["t1"], a1), max(a["t0"], a0)):
                    continue
                p_ = a["t1"] - a["t0"] - 3 * max(gap_, 0.0)
                if best is None or p_ > best[0]:
                    best = (p_, a)
            if best is None:
                continue
            best = best[1]
            tratti = [(a0, min(a1, best["t0"])), (max(a0, best["t1"]), a1)]
            for c_ in S:                               # dove c'e' gia' un muro nello stesso spessore non si aggiunge
                if c_["o"] == f["o"] and min(c_["hi"], best["hi"]) - max(c_["lo"], best["lo"]) > 0.02:
                    # i pezzi sotto i 30 cm si scartano subito (piu' sotto verrebbero scartati comunque):
                    # senza questo filtro l'elenco raddoppia a ogni muro incontrato
                    tratti = [x for b0, b1 in tratti for x in ((b0, min(b1, c_["t0"])), (max(b0, c_["t1"]), b1))
                              if x[1] - x[0] >= 0.30]
            for b0, b1 in tratti:
                if b1 - b0 < 0.30:
                    continue
                if non_muro(f["o"], best["lo"], best["hi"], b0, b1, sottile=True):
                    continue
                f["usi"].append((b0, b1))
                S.append(dict(o=f["o"], lo=best["lo"], hi=best["hi"], t0=b0, t1=b1, t=best["t"], ap=[], cert=False,
                              ff=(f, None)))
                n_allineati += 1

    # ---- muri allineati: un tratto piu' grosso, sulla stessa faccia di un muro piu' lungo, e' un arredo addossato ----
    n_riportati = 0
    for b in sorted(S, key=lambda s_: s_["t1"] - s_["t0"]):
        if not par.get("riporta_allineati", 0):
            break
        if b["t1"] - b["t0"] < 0.80:
            continue                                   # corto: puo' essere un pilastro
        for a in S:
            if a is b or a["o"] != b["o"] or b["t"] - a["t"] <= par["risega_max"] + 0.02:
                continue
            if a["t1"] - a["t0"] < b["t1"] - b["t0"] or max(a["t0"], b["t0"]) - min(a["t1"], b["t1"]) > 1.0:
                continue
            if abs(a["lo"] - b["lo"]) <= 0.025:
                b.update(lo=a["lo"], hi=a["hi"], t=a["t"], cert=False)
            elif abs(a["hi"] - b["hi"]) <= 0.025:
                b.update(lo=a["lo"], hi=a["hi"], t=a["t"], cert=False)
            else:
                continue
            n_riportati += 1
            break

    # ---- muri allineati: un tratto piu' sottile che sta dentro la linea di un muro piu' grosso, con quel muro
    #      che prosegue da una parte e dall'altra, non e' un muro a se': e' un telaio, un'anta, una tenda, una
    #      veletta. Si toglie, e il muro grosso si unisce attraverso (li' di solito c'e' un'apertura) ---------
    n_assorbiti = 0
    ponti = []
    for b in sorted(S, key=lambda s_: s_["t1"] - s_["t0"]):
        if b["t1"] - b["t0"] > par["apertura_max"] + 0.6:
            continue
        lati = [None, None]
        for a in S:
            if a is b or a["o"] != b["o"] or a["t"] < b["t"] + 0.10 or a["t1"] - a["t0"] < 0.50:
                continue
            if min(a["hi"], b["hi"]) - max(a["lo"], b["lo"]) < 0.5 * b["t"]:
                continue
            if abs(a["t1"] - b["t0"]) <= 0.60 or a["t0"] < b["t0"] < a["t1"]:
                lati[0] = a
            if abs(a["t0"] - b["t1"]) <= 0.60 or a["t0"] < b["t1"] < a["t1"]:
                lati[1] = a
        if lati[0] is None or lati[1] is None or lati[0] is lati[1]:
            continue
        a1, a2 = lati
        if abs(a1["lo"] + a1["hi"] - a2["lo"] - a2["hi"]) / 2 > 0.05 or abs(a1["t"] - a2["t"]) > 0.06:
            continue
        # ... a meno che a meta' altezza (dove si disegna la pianta) si vedano tutte e due le sue facce: allora e'
        # un muro vero, piu' sottile su quel tratto (ad esempio sotto una trave piu' larga)
        def a_meta(f):
            if f is None:
                return False
            lq = getattr(f["s"], "lq", None)
            return lq is None or lq[qm] >= 0.25 * (f["t1"] - f["t0"])
        ff_ = b.get("ff", (None, None))
        seconda = a_meta(ff_[1]) if ff_[1] is not None else b.get("meta2", 0.0) >= 0.25
        if a_meta(ff_[0]) and seconda:
            continue
        S.remove(b)
        ponti.append((id(a1), id(a2)))
        n_assorbiti += 1

    # ---- fusione dei tratti dello stesso muro (anche attraverso un'apertura, se il muro la scavalca) ----
    cambiato = True
    while cambiato:
        cambiato = False
        for i in range(len(S)):
            for j in range(i + 1, len(S)):
                a, b = S[i], S[j]
                ponte = (id(a), id(b)) in ponti or (id(b), id(a)) in ponti
                if a["o"] != b["o"] or abs(a["t"] - b["t"]) > (0.06 if ponte else 0.035):
                    continue
                if abs(a["lo"] + a["hi"] - b["lo"] - b["hi"]) / 2 > (0.05 if ponte else par.get("unisci_asse", 0.03) if abs(a["t"] - b["t"]) < 1e-6 else 0.03):
                    continue
                g0, g1 = min(a["t1"], b["t1"]), max(a["t0"], b["t0"])
                if g1 - g0 > 12.0:
                    continue
                if g1 - g0 > 0.60 and not ponte and not scavalcato(a, g0, g1, 0.5 if g1 - g0 <= par["apertura_max"] + 0.2 else 0.65):
                    continue
                if g1 - g0 > 0.60 and any(c_["o"] != a["o"] and g0 < (c_["lo"] + c_["hi"]) / 2 < g1
                                          and c_["t0"] < a["lo"] and c_["t1"] > a["hi"] for c_ in S):
                    continue                           # in mezzo passa un muro perpendicolare
                if g1 - g0 > 0.60 and any(c_ is not a and c_ is not b and c_["o"] == a["o"]
                                          and min(c_["hi"], a["hi"]) - max(c_["lo"], a["lo"]) > 0.02
                                          and min(c_["t1"], g1) - max(c_["t0"], g0) > 0.30 for c_ in S):
                    continue                           # in mezzo c'e' un muro di spessore diverso
                w1, w2 = a["t1"] - a["t0"], b["t1"] - b["t0"]
                lungo = a if (w1, a["cert"]) >= (w2, b["cert"]) else b
                if abs(a["t"] - b["t"]) < 1e-6:
                    c = ((a["lo"] + a["hi"]) * w1 + (b["lo"] + b["hi"]) * w2) / (2 * (w1 + w2))
                else:
                    c = (lungo["lo"] + lungo["hi"]) / 2
                t = lungo["t"]
                a.update(lo=c - t / 2, hi=c + t / 2, t=t, t0=min(a["t0"], b["t0"]), t1=max(a["t1"], b["t1"]),
                         cert=a["cert"] or b["cert"])
                ponti = [(id(a) if x == id(b) else x, id(a) if y == id(b) else y) for x, y in ponti]
                S.pop(j)
                cambiato = True
                break
            if cambiato:
                break

    # ---- allineamento finale: tratti vicini della stessa parete con una faccia quasi sulla stessa retta
    #      (lo scarto e' sotto la tolleranza degli spessori) si portano sulla stessa retta ---------------
    n_riallineati = 0
    at2 = par.get("allinea_muri_tol", 0.0)             # spento: sposta i muri piu' di quanto li migliori
    ordine = sorted(S, key=lambda s_: (not s_["cert"], s_["t0"] - s_["t1"]))
    fermi = []
    for b in ordine:
        best = None
        for a in fermi:
            if a["o"] != b["o"] or max(a["t0"], b["t0"]) - min(a["t1"], b["t1"]) > 1.0:
                continue
            for d in (a["lo"] - b["lo"], a["hi"] - b["hi"]):
                if 1e-4 < abs(d) <= at2 and (best is None or abs(d) < abs(best)):
                    best = d
        if best is not None:
            b["lo"] += best
            b["hi"] += best
            n_riallineati += 1
        fermi.append(b)

    # ---- incroci: ogni testata va ad appoggiarsi al muro perpendicolare vicino ----------------
    # Innesto a T: il muro b prosegue oltre il muro a da tutte e due le parti, e a si ferma sulla sua faccia vicina.
    # Spigolo a L: b finisce dentro lo spessore di a (o poco oltre): a arriva alla faccia lontana di b, e b fa lo
    # stesso con a, cosi' il quadrato dello spigolo resta pieno. La regola guarda le misure di partenza ed e' la
    # stessa per i due muri: prima ognuno vedeva l'altro "passante" e tutti e due si ritiravano, lasciando lo
    # spigolo vuoto (spigoli dei muri perimetrali).
    oltre = par.get("spigolo_oltre", 0.12)
    nuovi = [[s["t0"], s["t1"]] for s in S]
    for i, a in enumerate(S):
        for k, fine in ((0, a["t0"]), (1, a["t1"])):
            best = None
            for b in S:
                if b["o"] == a["o"]:
                    continue
                gap = max(b["lo"] - fine, fine - b["hi"], 0.0)
                if gap > reach or a["hi"] < b["t0"] - reach or a["lo"] > b["t1"] + reach:
                    continue
                cb = (b["lo"] + b["hi"]) / 2
                if (k == 1 and cb < a["t0"]) or (k == 0 and cb > a["t1"]):
                    continue
                if best is None or gap < best[0]:
                    best = (gap, b)
            if best is None:
                continue
            b = best[1]
            passa = b["t0"] < a["lo"] - oltre and b["t1"] > a["hi"] + oltre
            vicino, lontano = (b["lo"], b["hi"]) if k == 1 else (b["hi"], b["lo"])
            nuovi[i][k] = vicino if passa else lontano
    for s, (t0, t1) in zip(S, nuovi):
        if t1 - t0 > 0.05:
            s["t0"], s["t1"] = t0, t1

    # ---- prolungamento logico: un muro che si ferma prima di un muro perpendicolare ci arriva, se in mezzo
    #      il pavimento non si vede (arredi che lo nascondono) o se il muro continua sopra un'apertura --------
    n_prolungati = 0
    lungo_max = par.get("prolunga_max", 6.0)
    for a in sorted(S, key=lambda s_: s_["t0"] - s_["t1"]):
        for k in (0, 1):
            fine = a["t1"] if k else a["t0"]
            # una testata che gia' poggia su un muro perpendicolare (innesto o spigolo) non e' libera: non si prolunga
            if any(b["o"] != a["o"] and b["lo"] - 0.06 <= fine <= b["hi"] + 0.06
                   and b["t0"] <= a["hi"] + 0.06 and b["t1"] >= a["lo"] - 0.06 for b in S):
                continue
            best = None
            for b in S:
                if b["o"] == a["o"] or b["t0"] > a["lo"] + 0.05 or b["t1"] < a["hi"] - 0.05:
                    continue
                gap = (b["lo"] - fine) if k else (fine - b["hi"])
                if 0.05 < gap <= lungo_max and (best is None or gap < best[0]):
                    best = (gap, b)
            if best is None:
                continue
            gap, b = best
            g0, g1 = (fine, fine + gap) if k else (fine - gap, fine)
            if any(c_ is not a and c_["o"] == a["o"] and min(c_["hi"], a["hi"]) - max(c_["lo"], a["lo"]) > -0.10
                   and min(c_["t1"], g1) - max(c_["t0"], g0) > 0.02 for c_ in S):
                continue                               # c'e' gia' un altro muro sulla stessa linea
            if vol is None:
                continue
            pv = pavimento_dentro(a["o"], a["lo"], a["hi"], g0, g1, sottile=True)
            sopra = scavalcato(a, g0, g1)
            if (pv <= 0.35 and gap <= 3.5) or pv <= 0.15 or (sopra and (pv <= 0.6 or gap <= par["apertura_max"])):
                if k:
                    a["t1"] = g1
                else:
                    a["t0"] = g0
                n_prolungati += 1

    # ---- aperture -----------------------------------------------------------------------------
    # Con la nuvola: dentro lo spessore di un muro non c'e' nulla; dove si vede il pavimento c'e' una porta,
    # dove si vedono davanzale, telaio o vetro sopra un tratto pieno c'e' una finestra.
    # Senza nuvola (o muri sottili): dove a meta' altezza mancano le due facce e in alto il muro c'e'.
    aperture = []

    def corse(m, buco, minimo):
        out, i, nb = [], 0, len(m)
        while i < nb:
            if not m[i]:
                i += 1
                continue
            j = i
            while j < nb and (m[j] or m[j:j + buco + 1].any()):
                j += 1
            if (j - i) * PASSO >= minimo:
                out.append((i, j))
            i = j + 1
        return out

    da_togliere = []
    debug = []
    ap_min = max(par["apertura_min"], 0.55)
    h_dav = par.get("altezza_davanzale")
    z_fin = (h_dav - 0.15, h_dav + 0.15) if h_dav else (0.40, 1.30)
    for s in S:
        nb = int((s["t1"] - s["t0"]) / PASSO)
        if nb < 14:
            continue
        hw = min(0.045, s["t"] / 2 - 0.01)
        occ, pts = {}, {}
        for q in (qa, qm, qb):
            c, r = UV[idx[q], 1 - s["o"]], UV[idx[q], s["o"]]
            m = (r >= s["t0"]) & (r <= s["t1"])
            pts[q] = [r[m & (np.abs(c - s["lo"]) <= hw)], r[m & (np.abs(c - s["hi"]) <= hw)]]
            occ[q] = _occ(r[m & (c >= s["lo"] - 0.05) & (c <= s["hi"] + 0.05)], s["t0"], nb)
        trovate = []                                   # (ta, tb, genere)
        if vol is not None:
            V = vol["volume"]
            zp = vol["z_pav"]
            tc = s["t0"] + (np.arange(nb) + 0.5) * PASSO
            if s["t"] >= 0.25:
                cs = np.linspace(s["lo"] + 0.08, s["hi"] - 0.08, max(1, int(round((s["t"] - 0.16) / 0.05)) + 1))
            else:
                cs = [(s["lo"] + s["hi"]) / 2]
            Pv, Dv = np.zeros((len(cs), nb), bool), np.zeros((len(cs), nb), bool)
            for k, cc in enumerate(cs):
                xy = np.outer(tc, e) + cc * n if s["o"] == 0 else cc * e + np.outer(tc, n)
                I = V._col(vol["origine"] + xy)
                Pv[k] = I[:, V.iz(zp - 0.10):V.iz(zp + 0.10) + 1].any(1)
                Dv[k] = I[:, V.iz(zp + z_fin[0]):V.iz(zp + z_fin[1]) + 1].any(1)
            if par.get("debug_ap") is not None:
                debug.append(dict(s=dict(o=s["o"], lo=s["lo"], hi=s["hi"], t0=s["t0"], t1=s["t1"], t=s["t"]),
                                  pv=Pv.mean(0), dv=Dv.mean(0), occ={q_: occ[q_].copy() for q_ in occ},
                                  f0=_occ(pts[qm][0], s["t0"], nb), f1=_occ(pts[qm][1], s["t0"], nb)))
            porta = Pv.mean(0) >= 0.6                  # il pavimento si vede attraverso lo spessore
            # ... ma non e' una porta dove a meta' altezza ci sono tutte e due le facce del muro
            porta &= ~(_occ(pts[qm][0], s["t0"], nb) & _occ(pts[qm][1], s["t0"], nb))
            if porta.mean() > 0.85:                    # dappertutto: non e' un muro
                da_togliere.append(id(s))
                continue
            for i, j in corse(porta, 2, ap_min - 0.10):
                if occ[qa][i:j].mean() >= 0.4:         # sopra una porta il muro continua
                    trovate.append((s["t0"] + i * PASSO, s["t0"] + j * PASSO, "PORTA"))
            if s["t"] >= 0.25:                         # davanzale, telaio e vetro dentro lo spessore
                for i, j in corse((Dv.mean(0) >= 0.6) & ~porta, 3, ap_min - 0.10):
                    if porta[max(0, i - 2):j + 2].mean() <= 0.3:
                        trovate.append((s["t0"] + i * PASSO, s["t0"] + j * PASSO, "FINESTRA"))
        # dalle slice: a meta' altezza mancano le facce e in alto il muro c'e'
        i = 0
        while i < nb:
            if occ[qm][i]:
                i += 1
                continue
            j = i
            while j < nb and not occ[qm][j]:
                j += 1
            if (j - i) * PASSO >= ap_min + 0.15 and i > 0 and j < nb and occ[qa][i:j].mean() >= 0.5:
                trovate.append((s["t0"] + i * PASSO, s["t0"] + j * PASSO,
                                "FINESTRA" if occ[qb][i:j].mean() >= 0.5 else "PORTA"))
            i = j
        for ta, tb, genere in trovate:
            if tb - ta > par["apertura_max"]:
                continue
            cen = (ta + tb) / 2
            if any(y0 < cen < y1 for y0, y1 in s["ap"]):
                continue
            # spalle: i varchi nelle due facce a meta' altezza (e in basso per le porte)
            varchi = []
            for q in ((qm, qb) if genere == "PORTA" else (qm,)):
                for pf in pts[q]:
                    sx, dx = pf[pf < cen], pf[pf > cen]
                    a0 = float(sx.max()) if len(sx) else s["t0"]
                    b0 = float(dx.min()) if len(dx) else s["t1"]
                    if b0 - a0 < 0.40:
                        continue
                    if genere == "PORTA":
                        if a0 >= ta - 0.25 and b0 <= tb + 0.25:
                            varchi.append((a0, b0))
                    # finestra: davanzale e telaio si vedono spesso solo su una parte della larghezza; vale il
                    # varco nella faccia che contiene quel tratto, se non e' una faccia che manca per metri
                    elif a0 <= ta + 0.15 and b0 >= tb - 0.15 and b0 - a0 <= min(par["apertura_max"], tb - ta + 1.5):
                        varchi.append((a0, b0))
            agg, nome = False, genere
            noms = [(v, kk) for kk, v in nom_ap.items() if kk.startswith(genere)]
            vicini = sorted((abs(v - (b0 - a0)), a0, b0, v, kk) for a0, b0 in varchi for v, kk in noms)
            if vicini and vicini[0][0] <= tol_ap:
                _, a0, b0, w2, nome = vicini[0]
                agg = True
            else:
                if varchi:
                    a0, b0 = (max if genere == "PORTA" else min)(varchi, key=lambda x: x[1] - x[0])
                else:
                    a0, b0 = ta, tb
                if genere == "PORTA" and b0 - a0 < tb - ta - 0.25:
                    a0, b0 = ta, tb                    # ante o arredi stringono il varco: vale il pavimento visibile
                w2 = round((b0 - a0) / par["arrotonda_fuori_standard"]) * par["arrotonda_fuori_standard"]
            w, cl = b0 - a0, (a0 + b0) / 2
            if w2 < (par.get("porta_min", 0.65) if genere == "PORTA" else ap_min - 0.05):
                continue
            if any(min(cl + w2 / 2, y1) - max(cl - w2 / 2, y0) > 0 for y0, y1 in s["ap"]):
                continue
            s["ap"].append((cl - w2 / 2, cl + w2 / 2))
            cm = (s["lo"] + s["hi"]) / 2
            pt = (lambda t_, c_: fuori(t_, c_)) if s["o"] == 0 else (lambda t_, c_: fuori(c_, t_))
            aperture.append(dict(tipo=nome, largh=float(w2), misura=float(w), agganciata=agg, centro=pt(cl, cm),
                                 soglie=[(pt(cl - w2 / 2, s["lo"]), pt(cl + w2 / 2, s["lo"])),
                                         (pt(cl - w2 / 2, s["hi"]), pt(cl + w2 / 2, s["hi"]))]))
    S = [s for s in S if id(s) not in da_togliere]

    # ---- contorno dei muri --------------------------------------------------------------------
    R = []
    for s in S:
        t = s["t0"]
        for a0, b0 in sorted(s["ap"]) + [(s["t1"], s["t1"])]:
            if a0 - t > 0.02:
                R.append((t, a0, s["lo"], s["hi"]) if s["o"] == 0 else (s["lo"], s["hi"], t, a0))
            t = max(t, b0)
    # ---- lati esterni senza punti: se appena fuori c'e' una retta parallela vista a due quote, la faccia e' li'
    #      (gradini della facciata, dove il muro esterno e' piu' grosso del tramezzo che lo prosegue) -----------
    n_esterni = 0
    esterni = []
    if R and vol is not None and par.get("lati_esterni", 1):
        def dentro_muro(u_, v_):
            return any(x0 < u_ < x1 and y0 < v_ < y1 for x0, x1, y0, y1 in R)

        aggiunte = []
        for (p0, p1) in _contorno(R):
            o = 0 if abs(p1[0] - p0[0]) > abs(p1[1] - p0[1]) else 1
            cst = p0[1 - o]
            a0, a1 = sorted((p0[o], p1[o]))
            if a1 - a0 < 0.40:
                continue
            tm = (a0 + a1) / 2
            su = dentro_muro(*((tm, cst + 0.01) if o == 0 else (cst + 0.01, tm)))
            giu = dentro_muro(*((tm, cst - 0.01) if o == 0 else (cst - 0.01, tm)))
            if su == giu:
                continue
            verso = -1.0 if su else 1.0                # fuori dal muro
            nb = max(1, int((a1 - a0) / PASSO))
            c, r = UV[:, 1 - o], UV[:, o]
            lungo = (r >= a0) & (r <= a1)
            vuoti = ~_occ(r[lungo & (np.abs(c - cst) <= 0.02)], a0, nb)
            i = 0
            while i < nb:
                if not vuoti[i]:
                    i += 1
                    continue
                j = i
                while j < nb and vuoti[j]:
                    j += 1
                b0, b1 = a0 + i * PASSO, (a1 if j >= nb else a0 + j * PASSO)
                i = j
                if b1 - b0 < 0.40:
                    continue
                q_est = cst + verso * 0.40                # fuori dall'edificio: li' il pavimento non si vede
                if _pav(o, q_est, q_est, b0, b1).mean() > 0.10:
                    continue
                nb2 = max(1, int((b1 - b0) / PASSO))
                tratto = (r >= b0) & (r <= b1)
                best = None
                for d in np.arange(0.04, 0.255, 0.01):
                    q = cst + verso * d
                    mq = tratto & (np.abs(c - q) <= 0.015)
                    fr = float(_occ(r[mq], b0, nb2).mean())
                    if fr < 0.35:
                        continue
                    quote = sum(float(_occ(r[mq & (Qi == q_)], b0, nb2).mean()) >= 0.2 for q_ in (qa, qm, qb))
                    if quote < 2:
                        continue
                    lo_, hi_ = sorted((cst + verso * 0.02, q - verso * 0.02))
                    if hi_ - lo_ > 0.01 and _occ(r[tratto & (c > lo_) & (c < hi_)], b0, nb2).mean() > 0.3:
                        continue
                    if best is None or fr > best[0] + 0.05:
                        best = (fr, q)
                if best is None:
                    continue
                lo_, hi_ = sorted((cst, best[1]))
                aggiunte.append((b0, b1, lo_, hi_) if o == 0 else (lo_, hi_, b0, b1))
                n_esterni += 1
        R += aggiunte
        esterni = [(fuori(x0, y0), fuori(x1, y1)) for x0, x1, y0, y1 in aggiunte]
    linee = [(fuori(*a), fuori(*b)) for a, b in _contorno(R)] if R else []
    # facce di muro rimaste senza spessore: restano come linee singole
    n_contorno = len(linee)
    n_singole = 0
    for f in facce:
        liberi = [(f["t0"], f["t1"])]
        for u0, u1 in sorted(f["usi"]):
            liberi = [x for a0, a1 in liberi for x in ((a0, min(a1, u0)), (max(a0, u1), a1)) if x[1] - x[0] > 0.05]
        lq = getattr(f["s"], "lq", None)
        if lq is not None and max(lq[qm], lq[qb]) < 0.4 * (f["t1"] - f["t0"]):
            continue                                   # vista solo in alto: trave, veletta, cassonetto
        for s_ in S:                                   # un altro piano dello stesso muro: via quei tratti
            if s_["o"] == f["o"] and s_["lo"] - 0.15 <= f["off"] <= s_["hi"] + 0.15:
                liberi = [x for a0, a1 in liberi for x in ((a0, min(a1, s_["t0"])), (max(a0, s_["t1"]), a1))
                          if x[1] - x[0] > 0.05]
        for a0, a1 in liberi:
            if a1 - a0 >= 0.40:
                linee.append((fuori(a0, f["off"]), fuori(a1, f["off"])) if f["o"] == 0
                             else (fuori(f["off"], a0), fuori(f["off"], a1)))
                n_singole += 1
    for a_, b_ in oblique:                          # una linea obliqua dentro la fascia di un muro (telai, tende) non si disegna
        ma, mb = np.asarray(a_, float) @ e, np.asarray(a_, float) @ n
        na, nb_ = np.asarray(b_, float) @ e, np.asarray(b_, float) @ n
        um, vm = (ma + na) / 2, (mb + nb_) / 2
        if any((s_["t0"] <= (um if s_["o"] == 0 else vm) <= s_["t1"])
               and (s_["lo"] - 0.10 <= (vm if s_["o"] == 0 else um) <= s_["hi"] + 0.10) for s_ in S):
            continue
        linee.append((a_, b_))

    # ---- riseghe: un lato corto che collega due tratti paralleli della stessa parete ----------
    riseghe = []
    if linee:
        A = np.array([l[0] for l in linee]), np.array([l[1] for l in linee])
        L = np.linalg.norm(A[1] - A[0], axis=1)
        for i in np.nonzero((L >= par["risega_min"]) & (L <= par["risega_max"]))[0]:
            dirs = []
            for p in (A[0][i], A[1][i]):
                for k in range(len(linee)):
                    if k == i or L[k] < 0.20:
                        continue
                    for a, b in ((A[0][k], A[1][k]), (A[1][k], A[0][k])):
                        if np.linalg.norm(a - p) < 2e-3:
                            dirs.append((b - a) / L[k])
            if len(dirs) == 2 and dirs[0] @ dirs[1] < -0.9:
                p, q = A[0][i], A[1][i]
                c = (p + q) / 2
                riseghe.append(dict(tipo="RISEGA", scarto=float(L[i]), largh=float(L[i]), centro=c,
                                    min=np.minimum(p, q) - 0.06, max=np.maximum(p, q) + 0.06))
    log(f"  muri per spessore: {len(facce)} facce, {n_coppie} coppie, {n_sole} seconde facce cercate nei punti, "
        f"{len(S)} muri ({n_prolungati} prolungati fino al muro che incontrano, {n_allineati} facce sole completate "
        f"con lo spessore del muro allineato, {n_esterni} lati esterni portati sulla faccia vista da fuori, {n_assorbiti} tratti sottili assorbiti dal muro "
        f"in cui stanno, "
        f"{n_deboli} facce scartate perche' viste a una sola quota, {n_cornici} cornici o travi scartate), {n_singole} facce senza spessore, {len(aperture)} aperture, {len(riseghe)} riseghe")
    return dict(linee=linee, aperture=aperture, riseghe=riseghe, muri=S, n_contorno=n_contorno,
                telaio=(e, n), diario=diario, facce=facce, debug=debug, esterni=esterni)
