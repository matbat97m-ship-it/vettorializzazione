#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Punto di ingresso unico per l'estensione Trimble Connect (gira nel browser con Pyodide) e per le
prove sul PC. Legge i dati gia' convertiti in binario dalla pagina:

    <cartella>/slice_0.bin, slice_1.bin, ...   coordinate XYZ float64 (little endian), una terna per punto
    <cartella>/volume.bin                      facoltativo: XYZ float32 della nuvola campionata

e scrive <cartella>/risultato.dxf con i sei layer finali. Restituisce un riepilogo in JSON."""
import glob
import json
import os

import numpy as np

import vettorializza_slice as V

VOCI = [k for k, _, _ in V.NOMINALI_MURI + V.NOMINALI_APERTURE if k not in V.VOCI_VECCHIE]


def esegui(cartella, parametri_json="{}", log=print):
    richiesti = json.loads(parametri_json) if isinstance(parametri_json, str) else dict(parametri_json)
    par = dict(V.DEFAULT)
    for k in VOCI:                               # questionario: valori in metri, vuoto = non usato
        v = richiesti.get(k)
        if v not in (None, ""):
            par[k] = float(v)
    for k, v in richiesti.items():               # parametri avanzati, solo se esistono e sono numeri
        if k in V.DEFAULT and k not in VOCI and isinstance(v, (int, float)):
            par[k] = type(V.DEFAULT[k])(v)

    nomi = sorted(glob.glob(os.path.join(cartella, "slice_*.bin")))
    if not nomi:
        raise ValueError("Nessuna slice da elaborare")
    slices = []
    for n in nomi:
        a = np.fromfile(n, dtype="<f8").reshape(-1, 3)
        if len(a) < 100:
            raise ValueError("Una delle slice contiene meno di 100 punti: controlla il file")
        slices.append(a)
        log(f"slice a quota {np.median(a[:, 2]):.2f} m: {len(a):,} punti")

    volume = None
    pv = os.path.join(cartella, "volume.bin")
    if os.path.exists(pv):
        from volume import Volume
        xyz = np.fromfile(pv, dtype="<f4").reshape(-1, 3)
        lo = np.min([s[:, :2].min(0) for s in slices], 0)
        hi = np.max([s[:, :2].max(0) for s in slices], 0)
        z_alta = max(float(np.median(s[:, 2])) for s in slices)
        volume = Volume(xyz, lo, hi, z_max=max(13.0, z_alta + 10.0))
        log(f"nuvola campionata: {len(xyz):,} punti letti, {volume.punti:,} usati")
        del xyz

    ris = V.elabora(slices, par, log=log, volume=volume)
    conta = V.scrivi_dxf_consegna(os.path.join(cartella, "risultato.dxf"), ris, par["scala"])
    quote = [round(float(q), 2) for q in ris["quote"]] if ris.get("quote") is not None else []
    rc = ris.get("ricostruzione")                # edificio regolare: i muri sono quelli ricostruiti per spessore
    muri = [dict(tn=m["t"]) for m in rc["muri"]] if rc else ris["muri"]
    return json.dumps(dict(
        versione=V.VERSIONE, quote=quote, layer=conta, muri=len(muri), regolare=bool(rc),
        finestre=sum(1 for a in ris["aperture"] if a["tipo"].startswith("FINESTRA")),
        porte=sum(1 for a in ris["aperture"] if not a["tipo"].startswith("FINESTRA")),
        aperture=[dict(tipo="finestra" if a["tipo"].startswith("FINESTRA") else "porta",
                       larghezza=round(float(a["largh"]), 3)) for a in ris["aperture"]],
        spessori=sorted(round(float(m["tn"]), 3) for m in muri),
        con_volume=volume is not None))


if __name__ == "__main__":
    import sys
    print(esegui(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "{}"))
