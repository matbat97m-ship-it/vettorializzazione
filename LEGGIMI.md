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
| `py/` | L'algoritmo in Python, lo stesso che si può usare dal PC. Dalla versione 0.6 c'è anche `ricostruisci.py`, la ricostruzione dei muri per gli edifici regolari |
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

1. **Questionario.** Fino a 6 spessori di muro, 4 larghezze di finestra e 4 larghezze di porta (vano murario), in centimetri. Le voci vuote non contano. Una misura che dista al massimo 3 cm da una voce prende quel valore; altrimenti resta quella misurata, arrotondata al centimetro. Il questionario viene ricordato per la volta successiva.
   **Edificio regolare** (voce spuntata in partenza): va lasciata quando i muri sono allineati tra loro e ad angolo retto. I muri vengono ricostruiti a partire dagli spessori del questionario; i dettagli sono nel paragrafo 5. Servono tre slice, la nuvola campionata e almeno uno spessore: se manca qualcosa il calcolo segue da solo il percorso normale e il riepilogo lo dice. Va tolta per capannoni, muri obliqui o curvi, edifici irregolari.
2. **File.** Tre slice in DXF di punti, in qualsiasi ordine: la quota si legge dai punti e la più alta è quella da cui nascono i muri. Più la nuvola del piano campionata a 2 cm, in LAS non compresso, nello stesso UCS delle slice e in metri. Ogni file si sceglie dal progetto ("Dal progetto") o dal computer.
3. **Avvia.** La prima volta il browser scarica Python (Pyodide con numpy e scipy) e lo tiene in memoria per le volte successive.
4. **Risultato.** Il DXF si scarica oppure si salva nel progetto, per default nella cartella delle slice.

Senza la nuvola campionata il calcolo parte lo stesso, ma non può togliere i falsi muri (macchinari, arredi alti) e non può usare il modo "edificio regolare".

La quota del pavimento si legge dalla nuvola campionata: le slice possono stare a qualsiasi quota dell'UCS (piani superiori compresi).

## 4. I layer del DXF

| Layer | Contenuto |
|---|---|
| `MURI` | Le facce dei muri, come polilinee |
| `FINESTRE` | Le due soglie di ogni finestra |
| `PORTE` | Le due soglie di ogni porta |
| `RISEGHE` | Rettangoli sulle riseghe dei muri da 1,5 a 10 cm: potrebbero essere pilastri, decide il tecnico |
| `MURI_SENZA_PUNTI` | Rettangoli sui tratti di muro creati solo per chiudere le linee, senza punti sotto: tratti di almeno 5 cm a più di 8 cm dal punto più vicino |
| `MURI_FUORI_NUVOLA` | Rettangoli sui tratti di muro che distano dai punti più dello scostamento indicato nel questionario (3 cm se non si cambia) e fino a 8 cm |

Nel modo "edificio regolare" i due layer di controllo segnalano solo tratti di almeno 20 cm e non segnalano spalle delle aperture e testate dei muri, che non hanno mai punti.

Il DXF è in formato R12, in metri, nelle coordinate delle slice.

## 5. Edificio regolare: come vengono ricostruiti i muri

1. Le facce di muro quasi sulla stessa retta vengono allineate; quelle viste a una sola quota, non in alto e per poco, si scartano (arredi, pannelli).
2. Due facce a distanza di uno spessore del questionario (entro 3 cm) sono un muro, che prende lo spessore nominale attorno al proprio asse. Se le due facce si vedono anche in alto vale pure una distanza fuori elenco, e lo spessore resta quello misurato. Dentro lo spessore non devono esserci punti e la nuvola non deve vedere il pavimento.
3. Se di un muro si vede una faccia sola, l'altra si cerca nei punti; se non c'è, il muro prende lo spessore del muro vicino che ha una faccia sulla stessa retta.
4. Un muro che si ferma prima di un muro perpendicolare viene prolungato fino a quello, se lungo il percorso la nuvola non vede il pavimento (arredi che lo nascondono) o se il muro continua in alto.
5. Porte e finestre si cercano nella nuvola, dentro lo spessore di ogni muro: porta dove il pavimento si vede attraverso lo spessore e sopra c'è il muro, finestra dove si vedono davanzale, telaio o vetro e il pavimento no. La larghezza è il varco tra le spalle; si aggancia a una voce del questionario entro 5 cm. La porta più stretta ammessa è 65 cm.
6. Il contorno dei muri nasce già chiuso. Le facce rimaste senza spessore restano linee singole.

Sul piano di prova (uffici con corridoio centrale, 56 x 16 m, confrontato con un modello 3D fatto a mano) si ritrova entro 3 cm l'84% dello sviluppo dei muri ed entro 5 cm il 92%; 62 aperture su 64, con 9 in più da controllare.

## 6. Uso dal PC, senza browser

Lo stesso codice gira anche da riga di comando, per piani molto grandi o per fare prove. Servono Python 3 con numpy e scipy.

```
python py/vettorializza_slice.py Pianta_0_7m.dxf Pianta_2_3m.dxf Pianta_2_7m.dxf --volume Nuvola_2cm.las --no-prompt --muro-1 0.30 --finestra-1 1.75 --porta-1 0.80
```

Qui le misure sono in metri. Il risultato è lo stesso DXF a sei layer. Per il modo "edificio regolare" si aggiunge `--muri-allineati 1`. Con `--completo` si ottengono anche il DXF con tutti i layer di lavoro, l'elenco delle segnalazioni e le anteprime (serve matplotlib).

## 7. Quando si modifica il codice

Dopo ogni modifica cambia il numero di versione in due punti, altrimenti il browser continua a usare i file vecchi:

- `VERSIONE` all'inizio di `app.js` (ora `2`);
- `app.js?v=...` in fondo a `index.html` (ora `2`).

La versione dell'algoritmo è `VERSIONE` in `py/vettorializza_slice.py` (ora `0.6`) e compare nel riepilogo dopo ogni calcolo: se non è quella attesa, il browser sta usando file vecchi e va ricaricata la pagina.

Un file Python nuovo va aggiunto anche all'elenco `CODICE` all'inizio di `worker.js`.

La versione di Pyodide è fissata nella prima riga utile di `worker.js` (`v0.27.7`, Python 3.12).

## 8. Limiti noti

- Percorso normale: le aperture si trovano solo nei muri con due facce e fino a 3,5 m di larghezza; i portoni restano chiusi.
- Edificio regolare: provato su un solo edificio. I muri obliqui restano linee singole; pilastri e tratti di muro più corti di 60 cm visti da un lato solo non entrano; una porta o una finestra larga può uscire più stretta se ante o arredi stringono il varco; una vetrata fino a terra esce come porta.
- I muri curvi non diventano ancora archi.
- Le soglie dell'algoritmo sono tarate su pochi rilievi: i rettangoli dei tre layer di controllo servono proprio a indicare dove guardare.
- LAZ ed E57 non vengono letti: la nuvola va esportata in LAS non compresso.
- Nel browser Python ha un limite di memoria di qualche GB. Il capannone di prova, con 12 milioni di punti, sul PC ne usa 0,55; nel browser la stima è meno di 1 GB, non misurata. Per piani molto più grandi conviene l'uso dal PC.

## 9. Aggiornare dalla versione 0.5 alla 0.6

Nel repository vanno sostituiti `index.html`, `app.js`, `worker.js`, `LEGGIMI.md`, `py/vettorializza_slice.py`, `py/volume.py`, `py/esegui_browser.py` e va aggiunto `py/ricostruisci.py`. Gli altri file non cambiano. Dopo un minuto circa GitHub Pages pubblica la versione nuova; in Trimble Connect basta ricaricare la pagina del progetto. Non serve toccare la Developer Console.
