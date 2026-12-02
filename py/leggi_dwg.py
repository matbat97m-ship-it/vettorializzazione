#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
leggi_dwg.py - lettore minimale di file DWG AutoCAD 2010 (AC1024), Python puro.

Estrae cio' che serve alla vettorializzazione:
  - POINT (nuvola di punti esportata come entita' punto)
  - LINE, LWPOLYLINE, ARC, CIRCLE (disegno vettoriale)
  - nome del layer di ogni entita'

Non e' un lettore DWG completo: le entita' non riconosciute vengono contate e saltate.
"""
import struct
import sys
from collections import Counter

import numpy as np

TIPI = {1: "TEXT", 2: "ATTRIB", 3: "ATTDEF", 4: "BLOCK", 5: "ENDBLK", 6: "SEQEND", 7: "INSERT",
        8: "MINSERT", 10: "VERTEX_2D", 11: "VERTEX_3D", 12: "VERTEX_MESH", 13: "VERTEX_PFACE",
        14: "VERTEX_PFACE_FACE", 15: "POLYLINE_2D", 16: "POLYLINE_3D", 17: "ARC", 18: "CIRCLE",
        19: "LINE", 20: "DIM_ORDINATE", 21: "DIM_LINEAR", 22: "DIM_ALIGNED", 23: "DIM_ANG3PT",
        24: "DIM_ANG2LN", 25: "DIM_RADIUS", 26: "DIM_DIAMETER", 27: "POINT", 28: "3DFACE",
        29: "POLYLINE_PFACE", 30: "POLYLINE_MESH", 31: "SOLID", 32: "TRACE", 33: "SHAPE",
        34: "VIEWPORT", 35: "ELLIPSE", 36: "SPLINE", 37: "REGION", 38: "3DSOLID", 39: "BODY",
        40: "RAY", 41: "XLINE", 42: "DICTIONARY", 43: "OLEFRAME", 44: "MTEXT", 45: "LEADER",
        46: "TOLERANCE", 47: "MLINE", 48: "BLOCK_CONTROL", 49: "BLOCK_HEADER", 50: "LAYER_CONTROL",
        51: "LAYER", 52: "STYLE_CONTROL", 53: "STYLE", 56: "LTYPE_CONTROL", 57: "LTYPE",
        60: "VIEW_CONTROL", 61: "VIEW", 62: "UCS_CONTROL", 63: "UCS", 64: "VPORT_CONTROL",
        65: "VPORT", 66: "APPID_CONTROL", 67: "APPID", 68: "DIMSTYLE_CONTROL", 69: "DIMSTYLE",
        70: "VP_ENT_HDR_CONTROL", 71: "VP_ENT_HDR", 72: "GROUP", 73: "MLINESTYLE", 74: "OLE2FRAME",
        77: "LWPOLYLINE", 78: "HATCH", 79: "XRECORD", 80: "PLACEHOLDER", 81: "VBA_PROJECT",
        82: "LAYOUT"}
ENTITA = set(range(1, 42)) | {43, 44, 45, 46, 47, 74, 77, 78}


# --------------------------------------------------------------------------
# Contenitore R2004+ (usato anche da AC1024)
# --------------------------------------------------------------------------
def _decomprimi(src, dim_out):
    """Decompressione LZ dei file DWG 2004+."""
    out = bytearray()
    n = len(src)
    i = 0

    def lit_len():
        nonlocal i
        b = src[i]; i += 1
        if 1 <= b <= 0x0F:
            return b + 3, 0
        if b == 0:
            tot = 0x0F
            b = src[i]; i += 1
            while b == 0:
                tot += 0xFF
                b = src[i]; i += 1
            return tot + b + 3, 0
        return 0, b          # nibble alto impostato: e' gia' il prossimo opcode

    def long_off():
        nonlocal i
        tot = 0
        b = src[i]; i += 1
        while b == 0:
            tot += 0xFF
            b = src[i]; i += 1
        return tot + b

    def two_byte():
        nonlocal i
        b1, b2 = src[i], src[i + 1]; i += 2
        return (b1 >> 2) | (b2 << 6), b1 & 3

    ll, op = lit_len()
    out += src[i:i + ll]; i += ll
    while i < n and len(out) < dim_out:
        if op == 0:
            op = src[i]; i += 1
        if op >= 0x40:
            nb = ((op & 0xF0) >> 4) - 1
            op2 = src[i]; i += 1
            off = (op2 << 2) | ((op & 0x0C) >> 2)
            ll = op & 3
            if ll:
                op = 0
            else:
                ll, op = lit_len()
        elif 0x21 <= op <= 0x3F:
            nb = op - 0x1E
            off, ll = two_byte()
            if ll:
                op = 0
            else:
                ll, op = lit_len()
        elif op == 0x20:
            nb = long_off() + 0x21
            off, ll = two_byte()
            if ll:
                op = 0
            else:
                ll, op = lit_len()
        elif op == 0x11:
            break
        elif 0x10 <= op <= 0x1F:
            # il bit 3 dell'opcode e' il bit alto dell'offset (serve oltre 32 kB, es. mappe di file grandi)
            alto = (op & 8) << 11
            nb = op & 7
            if nb == 0:
                nb = long_off() + 7
            nb += 2
            off, ll = two_byte()
            off += alto + 0x3FFF
            if ll:
                op = 0
            else:
                ll, op = lit_len()
        else:
            raise ValueError(f"opcode di compressione non valido 0x{op:02x}")
        p = len(out) - off - 1
        if p < 0:
            raise ValueError("offset di compressione fuori dai limiti")
        if off + 1 >= nb:
            out += out[p:p + nb]
        else:
            for k in range(nb):
                out.append(out[p + k])
        out += src[i:i + ll]; i += ll
    return bytes(out)


def leggi_sezioni(dati):
    ver = dati[:6].decode("ascii", "replace")
    if ver not in ("AC1018", "AC1024", "AC1027", "AC1032"):
        raise ValueError(f"Versione DWG {ver} non supportata (previste: 2004-2018)")
    # intestazione cifrata a 0x80
    seme, chiave = 1, bytearray()
    for _ in range(0x6C):
        seme = (seme * 0x343FD + 0x269EC3) & 0xFFFFFFFF
        chiave.append((seme >> 16) & 0xFF)
    h = bytes(a ^ b for a, b in zip(dati[0x80:0x80 + 0x6C], chiave))
    if not h.startswith(b"AcFssFcAJMB"):
        raise ValueError("Intestazione DWG non valida")
    id_mappa_pagine, = struct.unpack_from("<I", h, 0x50)
    ind_mappa_pagine, = struct.unpack_from("<Q", h, 0x54)
    id_mappa_sezioni, = struct.unpack_from("<I", h, 0x5C)

    def pagina_sistema(ind):
        tipo, dim_dec, dim_comp, _, _ = struct.unpack_from("<5I", dati, ind)
        return _decomprimi(dati[ind + 20: ind + 20 + dim_comp], dim_dec)

    # mappa delle pagine: numero pagina -> indirizzo nel file
    pm = pagina_sistema(ind_mappa_pagine + 0x100)
    pagine, ind, i = {}, 0x100, 0
    while i + 8 <= len(pm):
        num, dim = struct.unpack_from("<iI", pm, i)
        i += 8
        if num < 0:
            i += 16
        else:
            pagine[num] = ind
        ind += dim
    # mappa delle sezioni
    sm = pagina_sistema(pagine[id_mappa_sezioni])
    nsez, = struct.unpack_from("<I", sm, 0)
    i, sezioni = 20, {}
    for _ in range(nsez):
        dim_sez, npag, dim_max, _, compr, _, cifr = struct.unpack_from("<QIIIIII", sm, i)
        nome = sm[i + 0x20:i + 0x60].split(b"\0")[0].decode("ascii", "replace")
        i += 0x60
        buf = bytearray(max(dim_sez, npag * dim_max))
        for _ in range(npag):
            num, dim_dati, inizio = struct.unpack_from("<IIQ", sm, i)
            i += 16
            a = pagine[num]
            maschera = 0x4164536B ^ a
            hd = [x ^ maschera for x in struct.unpack_from("<8I", dati, a)]
            if hd[0] != 0x4163043B:
                raise ValueError("Pagina dati DWG non valida")
            corpo = dati[a + 32:a + 32 + hd[2]]
            if compr == 2:
                corpo = _decomprimi(corpo, dim_max)
            buf[inizio:inizio + len(corpo)] = corpo
        if nome:
            sezioni[nome] = bytes(buf[:dim_sez]) if dim_sez else bytes(buf)
    return ver, sezioni


# --------------------------------------------------------------------------
# Lettore a bit
# --------------------------------------------------------------------------
class Bit:
    __slots__ = ("v", "n", "p")

    def __init__(self, b):
        self.v = int.from_bytes(b, "big")
        self.n = len(b) * 8
        self.p = 0

    def bits(self, k):
        r = (self.v >> (self.n - self.p - k)) & ((1 << k) - 1)
        self.p += k
        return r

    def B(self):
        return self.bits(1)

    def BB(self):
        return self.bits(2)

    def RC(self):
        return self.bits(8)

    def RS(self):
        v = self.bits(16)
        return ((v & 0xFF) << 8) | (v >> 8)

    def RL(self):
        return int.from_bytes(self.bits(32).to_bytes(4, "big"), "little")

    def RD(self):
        return struct.unpack("<d", self.bits(64).to_bytes(8, "big"))[0]

    def BS(self):
        c = self.bits(2)
        if c == 0:
            return self.RS()
        if c == 1:
            return self.RC()
        return 0 if c == 2 else 256

    def BL(self):
        c = self.bits(2)
        if c == 0:
            return self.RL()
        if c == 1:
            return self.RC()
        return 0

    def BLL(self):
        k = self.bits(3)
        return int.from_bytes(self.bits(8 * k).to_bytes(k, "big"), "little") if k else 0

    def BD(self):
        c = self.bits(2)
        if c == 0:
            return self.RD()
        return 1.0 if c == 1 else 0.0

    def DD(self, default):
        c = self.bits(2)
        if c == 0:
            return default
        if c == 3:
            return self.RD()
        d = bytearray(struct.pack("<d", default))
        if c == 1:
            d[0:4] = self.bits(32).to_bytes(4, "big")
        else:
            d[4:6] = self.bits(16).to_bytes(2, "big")
            d[0:4] = self.bits(32).to_bytes(4, "big")
        return struct.unpack("<d", bytes(d))[0]

    def BT(self):
        return 0.0 if self.B() else self.BD()

    def BE(self):
        if self.B():
            return (0.0, 0.0, 1.0)
        return (self.BD(), self.BD(), self.BD())

    def H(self):
        b = self.RC()
        cod, cnt = b >> 4, b & 0x0F
        return cod, (self.bits(8 * cnt) if cnt else 0)

    def BOT(self):
        c = self.bits(2)
        if c == 0:
            return self.RC()
        if c == 1:
            return self.RC() + 0x1F0
        return self.RS()


def _href(cod, val, proprio):
    if cod == 6:
        return proprio + 1
    if cod == 8:
        return proprio - 1
    if cod == 0xA:
        return proprio + val
    if cod == 0xC:
        return proprio - val
    return val


def _mappa_oggetti(hsez):
    """Sezione AcDb:Handles -> lista (handle, offset)."""
    out, i = [], 0
    while i + 2 <= len(hsez):
        dim = (hsez[i] << 8) | hsez[i + 1]
        if dim <= 2:
            break
        fine = i + dim
        j = i + 2
        h = loc = 0
        while j < fine:
            # handle: modular char senza segno
            v, sh = 0, 0
            while True:
                b = hsez[j]; j += 1
                v |= (b & 0x7F) << sh; sh += 7
                if not b & 0x80:
                    break
            h += v
            # offset: modular char con segno
            v, sh = 0, 0
            while True:
                b = hsez[j]; j += 1
                if b & 0x80:
                    v |= (b & 0x7F) << sh; sh += 7
                else:
                    v |= (b & 0x3F) << sh
                    if b & 0x40:
                        v = -v
                    break
            loc += v
            out.append((h, loc))
        i = fine + 2
    return out


def leggi_dwg(path, verboso=False):
    """Ritorna dict con: punti (N,3), linee, polilinee, archi, cerchi, layer, conteggi."""
    with open(path, "rb") as f:
        dati = f.read()
    ver, sez = leggi_sezioni(dati)
    if ver != "AC1024":
        raise ValueError(f"Lettore provato solo su DWG 2010 (AC1024); trovato {ver}. "
                         f"Salvare il disegno in formato AutoCAD 2010 oppure in DXF.")
    ogg = sez["AcDb:AcDbObjects"]
    mappa = _mappa_oggetti(sez["AcDb:Handles"])
    conteggi = Counter()
    punti, linee, poli, archi, cerchi = [], [], [], [], []
    nomi_layer = {}
    grezzi = []        # (tipo, layer_handle, dati)
    errori = 0
    for handle, off in mappa:
        try:
            # MS dimensione
            i, dim, sh = off, 0, 0
            while True:
                w = ogg[i] | (ogg[i + 1] << 8); i += 2
                dim |= (w & 0x7FFF) << sh; sh += 15
                if not w & 0x8000:
                    break
            # UMC dimensione flusso handle in bit
            hbits, sh = 0, 0
            while True:
                b = ogg[i]; i += 1
                hbits |= (b & 0x7F) << sh; sh += 7
                if not b & 0x80:
                    break
            r = Bit(ogg[i:i + dim])
            fine_dati = dim * 8 - hbits
            tipo = r.BOT()
            nome_t = TIPI.get(tipo, f"CLASSE_{tipo}")
            conteggi[nome_t] += 1
            if tipo not in (19, 27, 77, 17, 18, 51):
                continue
            _, proprio = r.H()
            while True:                     # EED
                dim_eed = r.BS()
                if not dim_eed:
                    break
                r.H()
                r.p += 8 * dim_eed
            if tipo == 51:                  # LAYER: il nome e' la prima stringa del flusso stringhe
                p = fine_dati - 1
                r.p = p
                if r.B():
                    p -= 16; r.p = p
                    ds = r.RS()
                    if ds & 0x8000:
                        p -= 16; r.p = p
                        ds = (ds & 0x7FFF) | (r.RS() << 15)
                    r.p = p - ds
                    n = r.BS()
                    nomi_layer[proprio] = bytes(r.bits(8) for _ in range(2 * n)).decode("utf-16-le", "replace")
                continue
            if r.B():                       # grafica proxy
                r.p += 8 * r.BLL()
            entmode = r.BB()
            nreact = r.BL()
            xdic_manca = r.B()
            col = r.BS()
            fl = col >> 8
            if fl & 0x80:
                r.BL()
            if fl & 0x20:
                r.BL()
            r.BD()                          # scala tipo linea
            ltf = r.BB()
            r.BB()                          # plotstyle
            r.BB(); r.RC()                  # materiale, ombre
            r.B(); r.B(); r.B()             # stili visuali
            r.BS()                          # invisibile
            r.RC()                          # spessore linea
            if tipo == 27:
                d = (r.BD(), r.BD(), r.BD())
            elif tipo == 19:
                zz = r.B()
                x1 = r.RD(); x2 = r.DD(x1)
                y1 = r.RD(); y2 = r.DD(y1)
                z1 = z2 = 0.0
                if not zz:
                    z1 = r.RD(); z2 = r.DD(z1)
                d = (x1, y1, z1, x2, y2, z2)
            elif tipo == 17:
                c = (r.BD(), r.BD(), r.BD()); rad = r.BD()
                r.BT(); r.BE()
                d = (c[0], c[1], rad, r.BD(), r.BD())
            elif tipo == 18:
                c = (r.BD(), r.BD(), r.BD())
                d = (c[0], c[1], r.BD())
            else:                           # LWPOLYLINE
                f = r.BS()
                if f & 4:
                    r.BD()
                if f & 8:
                    r.BD()
                if f & 2:
                    r.BD()
                if f & 1:
                    r.BD(); r.BD(); r.BD()
                npt = r.BL()
                nb = r.BL() if f & 16 else 0
                nid = r.BL() if f & 1024 else 0
                nw = r.BL() if f & 32 else 0
                pts = []
                x = r.RD(); y = r.RD()
                pts.append((x, y))
                for _ in range(npt - 1):
                    x = r.DD(x); y = r.DD(y)
                    pts.append((x, y))
                bulge = [r.BD() for _ in range(nb)]
                d = (pts, bool(f & 512), bulge)
            # flusso handle: proprietario, reattori, xdic, layer
            r.p = fine_dati
            if entmode == 0:
                r.H()
            for _ in range(nreact):
                r.H()
            if not xdic_manca:
                r.H()
            if fl & 0x40:
                r.H()
            lay = _href(*r.H(), proprio)
            grezzi.append((tipo, lay, d, entmode))
        except Exception as ex:  # noqa: BLE001
            errori += 1
            if verboso and errori < 5:
                print("  errore oggetto", hex(handle), ex)
    for tipo, lay, d, em in grezzi:
        nome = nomi_layer.get(lay, f"?{lay:X}")
        if tipo == 27:
            punti.append(d)
        elif tipo == 19:
            linee.append((nome, d))
        elif tipo == 77:
            poli.append((nome, d))
        elif tipo == 17:
            archi.append((nome, d))
        else:
            cerchi.append((nome, d))
    return dict(versione=ver, punti=np.array(punti, float).reshape(-1, 3), linee=linee, polilinee=poli,
                archi=archi, cerchi=cerchi, layer=nomi_layer, conteggi=conteggi, errori=errori,
                layer_punti=Counter(nomi_layer.get(l, "?") for t, l, _, _ in grezzi if t == 27))


if __name__ == "__main__":
    r = leggi_dwg(sys.argv[1], verboso=True)
    print("versione", r["versione"], "errori", r["errori"])
    for k, v in r["conteggi"].most_common():
        print(f"  {k:22s} {v}")
    print("layer:", sorted(r["layer"].values()))
    P = r["punti"]
    if len(P):
        print("punti:", len(P), "min", P.min(0), "max", P.max(0))
    print("linee", len(r["linee"]), "polilinee", len(r["polilinee"]), "archi", len(r["archi"]),
          "cerchi", len(r["cerchi"]))
