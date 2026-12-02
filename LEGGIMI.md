# Vettorializzazione — estensione per Trimble Connect

Dalle slice orizzontali di una nuvola di punti alla pianta in DXF.
Si scelgono tre slice (DXF di punti) e la nuvola del piano campionata a 2 cm (LAS), si compila il questionario e si ottiene un DXF con sei layer.

Il calcolo avviene **sul computer di chi usa l'estensione, dentro il browser**: i file passano da Trimble Connect al browser e non vanno a nessun altro server. Non c'è niente da installare.

## Cosa contiene la cartella

| File | A cosa serve |
|---|---|
| `index.html`, `app.js` | La pagina: questionario, scelta dei file, collegamento a Trimble Connect, salvataggio del DXF |
| `worker.js` | Il calcolo, in un thread separato: legge i file e avvia Python nel browser (Pyodide) |
| `lettori.js` | Lettura a pezzi dei DXF di punti e del LAS, senza caricare in memoria il file intero |
| `py/` | L'algoritmo in Python, lo stesso che si può usare dal PC |
| `manifest.json`, `icon.svg` | Descrizione e icona dell'estensione |
| `.nojekyll` | File vuoto: dice a GitHub Pages di pubblicare i file così come sono |

## 1. Mettere il codice su GitHub

1. Crea un repository **pubblico** chiamato `vettorializzazione` nell'account `matbat97m-ship-it`.
2. Carica tutto il contenuto di questa cartella, mantenendo la sottocartella `py/` e il file `.nojekyll`.
3. In *Settings → Pages* scegli *Deploy from a branch*, ramo `main`, cartella `/ (root)`.
4. Dopo circa un minuto la pagina risponde a
   `https://matbat97m-ship-it.github.io/vettorializzazione/index.html`.
   Aperta così, fuori da Connect, funziona già con i file scelti dal computer: è il modo più rapido per provarla.

Se il repository ha un altro nome, cambia i due indirizzi in `manifest.json`.

## 2. Registrare l'estensione nella Developer Console

Stessa procedura già fatta per "Punti in DXF" (app `CSVtoDXF`):

1. Crea una nuova app di tipo **Extension App**, prodotto **Trimble Connect**.
2. Tra i Redirect URL aggiungi `https://web.connect.trimble.com/extension-oauth-callback.html`.
3. Nel campo **App manifest** conviene copiare quello di `CSVtoDXF` e cambiare solo tre valori:
   - `title`: `Vettorializzazione`
   - `url`: `https://matbat97m-ship-it.github.io/vettorializzazione/index.html`
   - `icon`: `https://matbat97m-ship-it.github.io/vettorializzazione/icon.svg`

   Restano come sono `extensionType` (`["project"]`), `scope` (`["connect"]`) e i campi a `null`.
4. Premi **Authorize for production**.
5. In Trimble Connect apri il progetto, vai in *Impostazioni → App e funzionalità → Aggiungi personalizzato*, scegli **ID app** e incolla il Client ID dell'app (si legge in *Credentials & grant type*). L'estensione compare nell'elenco come abilitata e nel menu del progetto. Va fatto una volta per ogni progetto in cui serve.
6. La prima volta che si preme "Dal progetto" o "Salva nel progetto", Connect apre una finestra di accesso Trimble per autorizzare l'estensione a leggere i file: va completata, con i popup di `web.connect.trimble.com` consentiti.

## 3. Come si usa

1. **Questionario.** Fino a 4 spessori di muro, 4 larghezze di finestra e 4 larghezze di porta (vano murario), in centimetri. Le voci vuote non contano. Una misura che dista al massimo 3 cm da una voce prende quel valore; altrimenti resta quella misurata, arrotondata al centimetro. Il questionario viene ricordato per la volta successiva.
2. **File.** Tre slice in DXF di punti, in qualsiasi ordine: la quota si legge dai punti e la più alta è quella da cui nascono i muri. Più la nuvola del piano campionata a 2 cm, in LAS non compresso, nello stesso UCS delle slice e in metri. Ogni file si sceglie dal progetto ("Dal progetto") o dal computer.
3. **Avvia.** La prima volta il browser scarica Python (Pyodide con numpy e scipy) e lo tiene in memoria per le volte successive.
4. **Risultato.** Il DXF si scarica oppure si salva nel progetto, per default nella cartella delle slice.

Senza la nuvola campionata il calcolo parte lo stesso, ma non può togliere i falsi muri (macchinari, arredi alti).

## 4. I layer del DXF

| Layer | Contenuto |
|---|---|
| `MURI` | Le facce dei muri, come polilinee |
| `FINESTRE` | Le due soglie di ogni finestra |
| `PORTE` | Le due soglie di ogni porta |
| `RISEGHE` | Rettangoli sulle riseghe dei muri da 1,5 a 10 cm: potrebbero essere pilastri, decide il tecnico |
| `MURI_SENZA_PUNTI` | Rettangoli sui tratti di muro creati solo per chiudere le linee, senza punti sotto: tratti di almeno 5 cm a più di 8 cm dal punto più vicino |
| `MURI_FUORI_NUVOLA` | Rettangoli sui tratti di muro che distano dai punti più dello scostamento indicato nel questionario (3 cm se non si cambia) e fino a 8 cm |

Il DXF è in formato R12, in metri, nelle coordinate delle slice.

## 5. Uso dal PC, senza browser

Lo stesso codice gira anche da riga di comando, per piani molto grandi o per fare prove. Servono Python 3 con numpy e scipy.

```
python py/vettorializza_slice.py Pianta_0_7m.dxf Pianta_2_3m.dxf Pianta_2_7m.dxf --volume Nuvola_2cm.las --no-prompt --muro-1 0.30 --finestra-1 1.75 --porta-1 0.80
```

Qui le misure sono in metri. Il risultato è lo stesso DXF a sei layer. Con `--completo` si ottengono anche il DXF con tutti i layer di lavoro, l'elenco delle segnalazioni e le anteprime (serve matplotlib).

## 6. Quando si modifica il codice

Dopo ogni modifica cambia il numero di versione in due punti, altrimenti il browser continua a usare i file vecchi:

- `VERSIONE` all'inizio di `app.js`;
- `app.js?v=...` in fondo a `index.html`.

La versione di Pyodide è fissata nella prima riga utile di `worker.js` (`v0.27.7`, Python 3.12).

## 7. Limiti noti

- Le aperture si trovano solo nei muri con due facce e fino a 3,5 m di larghezza: i portoni restano chiusi.
- I muri curvi non diventano ancora archi.
- Le soglie dell'algoritmo sono tarate su pochi rilievi: i rettangoli dei tre layer di controllo servono proprio a indicare dove guardare.
- LAZ ed E57 non vengono letti: la nuvola va esportata in LAS non compresso.
- Nel browser Python ha un limite di memoria di qualche GB. Il capannone di prova, con 12 milioni di punti, sul PC ne usa 0,55; nel browser la stima è meno di 1 GB, non misurata. Per piani molto più grandi conviene l'uso dal PC.
