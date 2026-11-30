# BEV Base Data Tool · BEV Basisdaten-Tool

**[English](#english) · [Deutsch](#deutsch)**

A small, portable Windows tool that downloads reference station data from the Austrian
**BEV / APOS** GNSS network to match your rover RINEX files, merges it into one RINEX 3 file per
survey point (cut to the rover period plus a buffer), and fetches the matching **precise
orbits and clocks (SP3/CLK)** from ESA. The dashboard runs in your browser and can be switched
between German and English (DE | EN button, top right).

---

## English

### Quick start (recommended)
1. Download **`BEV-Basisdaten-Tool_v…_win64.zip`** from the
   [latest release](../../releases/latest) – it already contains a portable Python, nothing to install.
2. Unzip it anywhere (desktop, USB stick, network drive).
   *Tip:* if Windows warns about the downloaded file, right-click the ZIP → *Properties* →
   tick *Unblock* → OK, **before** unzipping.
3. Double-click **`start.bat`**. The dashboard opens in your default browser.
   Keep the console window open; quit via the **Quit** button or by closing the window.

<details><summary>Alternative: run from source (green <b>Code</b> button → <i>Download ZIP</i>)</summary>

The source ZIP contains no Python. On first start `start.bat` downloads a portable Python
(python.org, approx. 11 MB) into the `python` subfolder; if that fails, an installed
Python 3.10+ is used. Only the Python standard library is required.
</details>

### Workflow
| Step | What happens |
|---|---|
| 1 Load rover RINEX | Select files/folders or drag & drop them. First/last epoch, interval, receiver and gaps are determined per file. Files are grouped by folder (= survey point). |
| 2 Settings | BEV product, reference station (sorted by distance to the rover), time buffer, merge method, output folder. |
| 3 Required base data | Lists all hourly/daily files needed and checks if they exist in the BEV archive (STAC catalogue). |
| 4 Precise orbits & clocks | Checks per survey day whether final ESA products (SP3 + CLK) are available. After download, it checks that all GNSS systems and satellites observed by the rover are covered. |
| 5 Download | *Base data + orbits*, *base data only* or *orbits & clocks only*. Files already downloaded are skipped. |

### BEV products
| Product | Content | Availability |
|---|---|---|
| `01S` | 1 s data, hourly files | approx. last 60 days only |
| `30S` | 30 s data, daily files | full year |

### Output
```
<output>\<group>\<STAT>00AUT_R_<YYYYDDDHHMM>_<dur>_<int>_MO.rnx   merged base data
<output>\<group>\ESA0OPSFIN_<YYYYDDD>0000_01D_05M_ORB.SP3          precise orbits (decompressed)
<output>\<group>\ESA0OPSFIN_<YYYYDDD>0000_01D_30S_CLK.CLK          precise clocks (decompressed)
<output>\_download\...                                             original downloads (cache)
<output>\BEV_Report_<date>.log                                     report per run
```

### Merge methods
- **Lossless (default):** own RINEX 3 merge in Python. Keeps all signals and SNR values,
  unifies observation types and GLONASS slots, updates TIME OF FIRST/LAST OBS, removes
  duplicate epochs.
- **RTKLIB convbin:** like RTKCONV (RTKLIB 2.4.3). Only keeps signals known to RTKLIB 2.4.3.

### Notes
- Times are GPS time (as in the RINEX files); the buffer covers the GPS–UTC offset.
- Settings are stored in `config.json` in the tool folder (not part of the repository).
- File dialogs require Windows; on other systems paths can be entered manually
  (`python app/server.py`), but `bin/*.exe` are Windows binaries.

### Data sources
- BEV RINEX archive: <https://data.bev.gv.at> (APOS, archive RDH1)
- ESA Navigation Office: <https://navigation-office.esa.int/products/gnss-products/> (free, no login)

---

## Deutsch

### Schnellstart (empfohlen)
1. **`BEV-Basisdaten-Tool_v…_win64.zip`** aus dem [neuesten Release](../../releases/latest)
   herunterladen – enthält bereits ein portables Python, es muss nichts installiert werden.
2. An beliebiger Stelle entpacken (Desktop, USB-Stick, Netzlaufwerk).
   *Tipp:* Falls Windows bei der heruntergeladenen Datei warnt: Rechtsklick auf die ZIP →
   *Eigenschaften* → *Zulassen* anhaken → OK, **vor** dem Entpacken.
3. Doppelklick auf **`start.bat`**. Das Dashboard öffnet sich im Standardbrowser.
   Konsolenfenster offen lassen; beenden über **Beenden** oder durch Schließen des Fensters.

<details><summary>Alternative: aus dem Quellcode starten (grüner Button <b>Code</b> → <i>Download ZIP</i>)</summary>

Der Quellcode-Download enthält kein Python. `start.bat` lädt beim ersten Start ein portables
Python (python.org, ca. 11 MB) in den Unterordner `python`; schlägt das fehl, wird ein
installiertes Python 3.10+ verwendet. Es wird nur die Python-Standardbibliothek benötigt.
</details>

### Ablauf
| Schritt | Was passiert |
|---|---|
| 1 Rover-RINEX einlesen | Dateien/Ordner wählen oder per Drag & Drop. Je Datei werden erste/letzte Epoche, Intervall, Empfänger und Lücken bestimmt. Gruppiert wird nach Ordner (= Messpunkt). |
| 2 Einstellungen | BEV-Produkt, Referenzstation (sortiert nach Entfernung zum Rover), Zeitpuffer, Merge-Verfahren, Zielordner. |
| 3 Benötigte Basisdaten | Zeigt alle benötigten Stunden-/Tagesdateien und ob sie im BEV-Archiv (STAC-Katalog) vorhanden sind. |
| 4 Präzise Orbits & Uhren | Prüft je Messtag, ob finale ESA-Produkte (SP3 + CLK) verfügbar sind. Nach dem Download wird geprüft, ob alle vom Rover beobachteten Systeme und Satelliten abgedeckt sind. |
| 5 Download | *Basisdaten + Orbits*, *nur Basisdaten* oder *nur Orbits & Uhren*. Bereits geladene Dateien werden übersprungen. |

### BEV-Produkte
| Produkt | Inhalt | Verfügbarkeit |
|---|---|---|
| `01S` | 1-s-Daten, Stundendateien | nur ca. 60 Tage |
| `30S` | 30-s-Daten, Tagesdateien | ganzes Jahr |

### Ergebnis im Zielordner
```
<Ziel>\<Gruppe>\<STAT>00AUT_R_<JJJJDDDHHMM>_<Dauer>_<Int>_MO.rnx   zusammengeführte Basisdaten
<Ziel>\<Gruppe>\ESA0OPSFIN_<JJJJDDD>0000_01D_05M_ORB.SP3          Orbits (entpackt)
<Ziel>\<Gruppe>\ESA0OPSFIN_<JJJJDDD>0000_01D_30S_CLK.CLK          Uhren (entpackt)
<Ziel>\_download\...                                              Original-Downloads (Cache)
<Ziel>\BEV_Protokoll_<Datum>.log                                  Protokoll je Lauf
```

### Merge-Verfahren
- **Verlustfrei (Standard):** eigener RINEX-3-Merge in Python. Übernimmt alle Signale und
  SNR-Werte, vereinigt Beobachtungstypen und GLONASS-Slots, aktualisiert TIME OF FIRST/LAST OBS,
  entfernt doppelte Epochen.
- **RTKLIB convbin:** wie RTKCONV (RTKLIB 2.4.3). Übernimmt nur die RTKLIB 2.4.3 bekannten Signale.

### Hinweise
- Zeiten sind GPS-Zeit (wie in den RINEX-Dateien); der Puffer deckt die Differenz zu UTC ab.
- Einstellungen werden in `config.json` im Tool-Ordner gespeichert (nicht Teil des Repositorys).
- Bei Problemen: Konsolenfenster bzw. `BEV_Protokoll_*.log` ansehen.

---

## License · Lizenz
The tool's own code (`app/`, `start.bat`, documentation) is released under
**[MIT No Attribution (MIT-0)](LICENSE)** – free for any use, no attribution required.
The bundled third-party programs (`bin/`, and `python/` in the release ZIP) are **not** covered
by this license; they keep their own licenses, see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
Keep those notices when redistributing the package.

Der eigene Code des Tools steht unter **MIT-0** – frei nutzbar für jeden Zweck, ohne
Namensnennung. Die mitgelieferten Fremdprogramme (`bin/`, im Release auch `python/`) behalten ihre
eigenen Lizenzen (siehe [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)); bei Weitergabe des
Pakets diese Hinweise bitte beilassen.

## Disclaimer · Haftungsausschluss
This is an independent tool and **not an official product of BEV or ESA**. It only downloads
publicly available data from their servers; please observe the respective terms of use and
cite the data sources (e.g. BEV/APOS reference station data, ESA precise orbits and clocks)
in your work. No warranty – check your results.

Dies ist ein unabhängiges Werkzeug und **kein offizielles Produkt des BEV oder der ESA**. Es lädt
lediglich öffentlich bereitgestellte Daten von deren Servern; bitte die jeweiligen
Nutzungsbedingungen beachten und die Datenquellen in eigenen Arbeiten angeben. Keine Gewähr –
Ergebnisse bitte prüfen.

## Third-party software (`bin/`)
The RNXCMP license asks for this reference: Hatanaka, Y. (2008): A Compression Format and Tools
for GNSS Observation Data. Bulletin of the GSI, 55, 21–30.


| File | Source | License |
|---|---|---|
| `crx2rnx.exe` | RNXCMP 4.0.5, Y. Hatanaka / GSI Japan – <https://terras.gsi.go.jp/ja/crx2rnx.html> | RNXCMP license / GSI Website Terms of Use, see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) |
| `python/` (release ZIP only) | Python 3.12 embeddable package – <https://www.python.org> | PSF License, see `python/LICENSE.txt` |
| `convbin.exe` | RTKLIB 2.4.3, T. Takasu – <https://github.com/tomojitakasu/RTKLIB> | BSD-2-Clause, see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) |
