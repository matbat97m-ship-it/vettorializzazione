#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lettori in Python puro per nuvole di punti:
  - DXF testuale con entita' POINT (le slice esportate da Trimble RealWorks)
  - LAS non compresso, versioni 1.0-1.4, formati punto 0-10 (non LAZ)
Dipendenze: numpy."""
import os
import re
import struct

import numpy as np


def leggi_dxf_punti(path):
    """Coordinate XYZ di tutte le entita' POINT di un DXF testuale."""
    dati = open(path, "rb").read()
    i = dati.find(b"ENTITIES")
    corpo = dati[i:] if i > 0 else dati
    m = re.findall(rb"AcDbPoint\s+10\s+(\S+)\s+20\s+(\S+)\s+30\s+(\S+)", corpo)
    if m:
        return np.array(m, dtype="S32").astype(np.float64)
    # DXF R12 o senza sottoclassi: lettura per coppie codice/valore
    righe = corpo.decode("latin-1").replace("\r", "").split("\n")
    out, dentro, p = [], False, {}
    for k in range(0, len(righe) - 1, 2):
        c, v = righe[k].strip(), righe[k + 1].strip()
        if c == "0":
            if dentro and "10" in p and "20" in p:
                out.append((p["10"], p["20"], p.get("30", 0.0)))
            dentro, p = v == "POINT", {}
        elif dentro and c in ("10", "20", "30"):
            p[c] = float(v)
    return np.array(out, dtype=np.float64).reshape(-1, 3)


def intestazione_las(path):
    with open(path, "rb") as f:
        h = f.read(375)
    if h[:4] != b"LASF":
        raise ValueError("Non e' un file LAS")
    fmt = h[104]
    if fmt & 0xC0:
        raise ValueError("LAS compresso (LAZ): esportare il file non compresso")
    hsize = struct.unpack("<H", h[94:96])[0]
    off = struct.unpack("<I", h[96:100])[0]
    rec = struct.unpack("<H", h[105:107])[0]
    n = struct.unpack("<I", h[107:111])[0]
    if h[25] >= 4 and hsize >= 375:
        n = struct.unpack("<Q", h[247:255])[0] or n
    n = min(n, (os.path.getsize(path) - off) // rec) if n else (os.path.getsize(path) - off) // rec
    return dict(versione=(h[24], h[25]), formato=fmt, record=rec, offset=off, n=int(n),
                scala=np.array(struct.unpack("<3d", h[131:155])), origine=np.array(struct.unpack("<3d", h[155:179])),
                software=h[58:90].split(b"\0")[0].decode("latin-1"))


def leggi_las(path, zmin=None, zmax=None, blocco=2_000_000):
    """Legge XYZ, intensita' e identificativo della sorgente (stazione) dei punti con zmin <= Z <= zmax.
    Restituisce (xyz float64, intensita' uint16, sorgente uint16, intestazione)."""
    h = intestazione_las(path)
    osorg = 20 if h["formato"] >= 6 else 18
    dt = np.dtype({"names": ["X", "Y", "Z", "I", "S"], "formats": ["<i4", "<i4", "<i4", "<u2", "<u2"],
                   "offsets": [0, 4, 8, 12, osorg], "itemsize": h["record"]})
    a = np.memmap(path, dtype=dt, mode="r", offset=h["offset"], shape=(h["n"],))
    P, I, S = [], [], []
    for i in range(0, h["n"], blocco):
        b = a[i:i + blocco]
        z = b["Z"] * h["scala"][2] + h["origine"][2]
        m = np.ones(len(z), bool)
        if zmin is not None:
            m &= z >= zmin
        if zmax is not None:
            m &= z <= zmax
        if m.any():
            P.append(np.column_stack([b["X"][m] * h["scala"][0] + h["origine"][0],
                                      b["Y"][m] * h["scala"][1] + h["origine"][1], z[m]]))
            I.append(np.array(b["I"][m]))
            S.append(np.array(b["S"][m]))
    if not P:
        return np.zeros((0, 3)), np.zeros(0, np.uint16), np.zeros(0, np.uint16), h
    return np.vstack(P), np.concatenate(I), np.concatenate(S), h
