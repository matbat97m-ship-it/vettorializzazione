# Vettorializzazione — estensione per Trimble Connect

Dalle slice orizzontali di una nuvola di punti alla pianta in DXF.
Si scelgono tre slice (DXF di punti) e la nuvola del piano campionata a 2 cm o più fitta (LAS), si compila il questionario e si ottiene un DXF con sei layer. Le slice sono facoltative: basta la nuvola campionata. Dalla versione 0.8 il programma analizza prima la nuvola (pavimento, altezza dei soffitti, davanzali, architravi, fasce ingombre di oggetti) e poi sceglie da solo dove tagliare le tre sezioni.

Il calcolo avviene **sul computer di chi usa l'estensione, dentro il browser**: i file passano da Trimble Connect al browser e non vanno a nessun altro server. Non c'è niente da installare.

## Cosa contiene la cartella

| File | A cosa serve |
|---|---|
| `index.html`, `app.js` | La pagina: questionario, scelta dei file, collegamento a Trimble Connect, salvataggio del DXF |
| `worker.js` | Il calcolo, in un thread separato: legge i file e avvia Python nel browser (Pyodide) |
| `lettori.js` | Lettura a pezzi dei DXF di punti e del LAS, senza caricare in memoria il file intero. La nuvola resta divisa in pezzi da 2 milioni di punti e, oltre il massimo, viene diradata mentre si legge |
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
2. **File.** Due modi.
   - *Slice e nuvola.* Tre slice in DXF di punti, in qualsiasi ordine: la quota si legge dai punti e la più alta è quella da cui nascono i muri. Più la nuvola del piano campionata a 2 cm, in LAS non compresso, nello stesso UCS delle slice e in metri.
   - *Solo la nuvola.* Si lasciano vuoti i tre posti delle slice e si sceglie solo la nuvola campionata: il programma analizza le altezze dell'edificio e taglia da solo le tre sezioni (paragrafo 6). I campi delle altezze sotto i file si lasciano vuoti; si compilano solo per imporre un'altezza, anche una sola.

   Sotto il posto della nuvola c'è scritto quanti punti può avere al massimo su quel computer e, scelta la nuvola, quanti ne ha (paragrafo 6).

   Ogni file si sceglie dal progetto ("Dal progetto") o dal computer.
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
6. Il contorno dei muri nasce già chiuso. Dove due muri si incontrano ad angolo (spigoli dell'edificio, gradini della facciata) ognuno arriva alla faccia esterna dell'altro, così lo spigolo è pieno. Le facce rimaste senza spessore restano linee singole.
7. Un lato esterno del contorno che non ha punti sotto viene portato sulla retta parallela vista da fuori, se c'è entro 25 cm (gradini della facciata più grossi del tramezzo che li prosegue).
8. Un tratto sottile che sta dentro la linea di un muro più grosso, con quel muro che prosegue ai due lati, viene tolto se a metà altezza non si vedono tutte e due le sue facce: è un telaio, un'anta o una veletta.

Sul piano di prova (uffici con corridoio centrale, 56 x 16 m, confrontato con un modello 3D fatto a mano) con la versione 0.7 si ritrova entro 3 cm l'85% dello sviluppo dei muri ed entro 5 cm il 93%; l'87% delle linee disegnate sta sul modello entro 3 cm; 61 aperture su 64, con 7 in più da controllare. Con la sola nuvola (sezioni a 20, 150 e 280 cm) i numeri sono 88%, 95%, 86%, 59 aperture su 64 e 5 in più.

## 6. Solo la nuvola: analisi delle altezze e numero massimo di punti

**Prima l'analisi, poi i tagli.** Le altezze buone per le sezioni cambiano da edificio a edificio, quindi il programma non usa altezze fisse. Legge la nuvola e costruisce una griglia a cubetti di 5 x 5 x 10 cm allineata al pavimento; poi, colonna per colonna, guarda come sono distribuiti i punti in verticale e ricava:

- la quota del **pavimento** (lo strato orizzontale più denso nella metà bassa della nuvola);
- l'**altezza dei soffitti**: la più bassa, quella centrale e la più alta fra le stanze;
- gli **architravi** delle porte (punti dal soffitto in giù, poi vuoto) e i **davanzali** (punti dal pavimento in su, poi vuoto fino all'architrave);
- fascia per fascia, ogni 10 cm, quanti punti stanno su tratti verticali lunghi almeno 1 m (muri) e quanti su tratti corti (arredi, oggetti, davanzali, architravi, travi).

Con questi dati sceglie le tre altezze. Parte da quelle consuete (0,20 / 1,50 / 2,70 m) e si sposta solo dove l'edificio lo richiede:

- **alta**: almeno 20 cm sopra gli architravi delle porte e 25 cm sotto il soffitto più basso, lontano dalle fasce con travi e cassonetti;
- **media**: almeno 25 cm sopra i davanzali e 40 cm sotto gli architravi;
- **bassa**: almeno 30 cm sotto i davanzali, alla prima altezza in cui i muri non sono coperti da oggetti o battiscopa.

Fra le fasce ammesse scarta quelle sporche (muri meno oggetti sotto l'80% della fascia migliore) e prende la più vicina all'altezza consueta. Le altezze trovate, quelle scelte e il motivo compaiono nel registro e nel riepilogo. Lo spessore di ogni sezione è 10 cm.

**Numero massimo di punti.** Nel browser ogni punto della nuvola occupa 12 byte (tre coordinate). La nuvola non viene mai tenuta in un blocco unico: resta divisa in pezzi da 2 milioni di punti, che Python legge uno alla volta. Il limite dipende quindi dalla memoria del computer, che Chrome ed Edge dichiarano alla pagina:

| Memoria dichiarata dal browser | Massimo di punti | Memoria usata dalla nuvola |
|---|---|---|
| 8 GB o più | 100 milioni | 1,2 GB |
| 4 GB | 40 milioni | 0,5 GB |
| meno di 4 GB | 15 milioni | 0,2 GB |
| non dichiarata (Firefox, Safari) | 40 milioni | 0,5 GB |

Se la nuvola ha più punti del massimo non viene rifiutata: mentre si legge viene diradata in modo uniforme (un punto ogni 2, ogni 4...) e il registro lo dice. Il limite vale anche quando si usano le slice; in quel caso contano solo i punti dentro l'area delle slice.

Una nuvola più fitta serve soprattutto quando le sezioni le taglia il programma: nel capannone di prova ogni sezione tagliata dalla nuvola a 2 cm ha 70-90.000 punti, mentre le slice esportate da RealWorks ne avevano circa un milione. Sotto i 5 mm non si guadagna più: è il passo a cui le sezioni vengono comunque sfoltite.

## 7. Uso dal PC, senza browser

Lo stesso codice gira anche da riga di comando, per piani molto grandi o per fare prove. Servono Python 3 con numpy e scipy.

```
python py/vettorializza_slice.py Pianta_0_7m.dxf Pianta_2_3m.dxf Pianta_2_7m.dxf --volume Nuvola_2cm.las --no-prompt --muro-1 0.30 --finestra-1 1.75 --porta-1 0.80
```

Qui le misure sono in metri. Il risultato è lo stesso DXF a sei layer. Per il modo "edificio regolare" si aggiunge `--muri-allineati 1`. Con `--completo` si ottengono anche il DXF con tutti i layer di lavoro, l'elenco delle segnalazioni e le anteprime (serve matplotlib).

## 8. Quando si modifica il codice

Dopo ogni modifica cambia il numero di versione in due punti, altrimenti il browser continua a usare i file vecchi:

- `VERSIONE` all'inizio di `app.js` (ora `4`);
- `app.js?v=...` in fondo a `index.html` (ora `4`).

La versione dell'algoritmo è `VERSIONE` in `py/vettorializza_slice.py` (ora `0.8`) e compare nel riepilogo dopo ogni calcolo: se non è quella attesa, il browser sta usando file vecchi e va ricaricata la pagina.

Un file Python nuovo va aggiunto anche all'elenco `CODICE` all'inizio di `worker.js`.

La versione di Pyodide è fissata nella prima riga utile di `worker.js` (`v0.27.7`, Python 3.12).

In Pyodide gli interi di numpy sono a 32 bit: gli indici passati a `np.bincount` vanno creati con `np.intp`, altrimenti il calcolo si ferma solo nel browser e non sul PC.

## 9. Limiti noti

- Percorso normale: le aperture si trovano solo nei muri con due facce e fino a 3,5 m di larghezza; i portoni restano chiusi.
- Edificio regolare: provato su un solo edificio. I muri obliqui restano linee singole; pilastri e tratti di muro più corti di 60 cm visti da un lato solo non entrano; una porta o una finestra larga può uscire più stretta se ante o arredi stringono il varco; una vetrata fino a terra esce come porta.
- I muri curvi non diventano ancora archi.
- Le soglie dell'algoritmo sono tarate su pochi rilievi: i rettangoli dei tre layer di controllo servono proprio a indicare dove guardare.
- LAZ ed E57 non vengono letti: la nuvola va esportata in LAS non compresso.
- La scelta automatica delle altezze è stata provata su due edifici. In un edificio con stanze a quote o altezze molto diverse le tre sezioni restano uniche per tutto il piano: la sezione alta sta sotto il soffitto più basso (escluso il 5% della superficie).
- Memoria: misurata con lo stesso Pyodide della pagina (0.27.7), fatto girare fuori dal browser. Piano di prova (5,5 milioni di punti): 0,2 GB per la nuvola e 0,3 GB per Python. Capannone con le tre slice (12 milioni di punti): 0,4 e 0,6 GB. Nuvola di prova da 88 milioni di punti (LAS da 3,2 GB): 1,2 e 0,65 GB, in un minuto e mezzo. Dentro una scheda del browser queste prove non sono state fatte.

## 10. Aggiornare alla versione 0.8

Nel repository vanno sostituiti `index.html`, `app.js`, `worker.js`, `lettori.js`, `LEGGIMI.md`, `py/vettorializza_slice.py`, `py/ricostruisci.py`, `py/volume.py` e `py/esegui_browser.py`. Restano uguali `manifest.json`, `icon.svg`, `py/leggi_punti.py` e `py/leggi_dwg.py`. Vale sia partendo dalla 0.6 sia dalla 0.7. Dopo un minuto circa GitHub Pages pubblica la versione nuova; in Trimble Connect basta ricaricare la pagina del progetto. Non serve toccare la Developer Console.

Cosa cambia rispetto alla 0.7: senza slice le altezze delle sezioni non sono più fisse, le sceglie il programma dopo aver analizzato la nuvola; accanto alla nuvola compare il numero massimo di punti; la nuvola viene letta e passata a Python a pezzi, quindi può essere molto più pesante; corretto un errore che con piani grandi o nuvole fitte faceva esaurire la memoria nella ricostruzione dei muri. Con le tre slice il DXF è identico a quello della 0.7.

Cosa era cambiato nella 0.7 rispetto alla 0.6: spigoli pieni dove due muri perimetrali si incontrano; gradini della facciata con lo spessore giusto; niente più muri prolungati oltre uno spigolo; finestre larghe quanto il varco nella faccia esterna; tratti sottili dentro un muro più grosso tolti; slice facoltative (sezioni tagliate dalla nuvola).
