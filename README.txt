BEV Basisdaten-Tool  (v1.2)
============================
(English version: see README.md – the dashboard can be switched to English via the DE | EN button.)

Laedt passend zu Rover-RINEX-Dateien die Beobachtungsdaten einer APOS-Referenzstation
des BEV (https://data.bev.gv.at, Archiv RDH1) und fuehrt sie je Messordner zu einer
RINEX-3-Datei zusammen, zugeschnitten auf den Rover-Zeitraum plus Puffer.

START
  Doppelklick auf  start.bat
  - Beim allerersten Start wird ein portables Python (python.org, ca. 11 MB) in den
    Unterordner "python" geladen. Danach ist der Ordner komplett portabel und kann auf
    andere Windows-PCs, einen USB-Stick oder ein Netzlaufwerk kopiert werden.
  - Das Dashboard oeffnet sich im Standardbrowser. Das schwarze Konsolenfenster
    offen lassen; Beenden ueber den Button "Beenden" oder durch Schliessen des Fensters.

ABLAUF IM DASHBOARD
  1  Rover-RINEX einlesen: Dateien oder Messordner waehlen bzw. per Drag & Drop in das
     Feld ziehen (Ordner -> Gruppe = Ordnername, Einzeldateien -> Gruppe = Markername). Je Datei werden erste/letzte
     Epoche, Intervall, Empfaenger und Luecken bestimmt. Gruppiert wird nach Ordner.
  2  Einstellungen: BEV-Produkt, Referenzstation (sortiert nach Entfernung zu den Rovern),
     Zeitpuffer, Merge-Verfahren, Zielordner.
  3  Verfuegbarkeit pruefen: zeigt alle benoetigten Stunden-/Tagesdateien und ob sie im
     BEV-Archiv (STAC-Katalog) vorhanden sind.
  4  Praezise Orbits & Uhren (ESA): zeigt je Messtag, ob finale ESA-Produkte (SP3 + CLK)
     bereits verfuegbar sind. Quelle: https://navigation-office.esa.int/products/gnss-products/
     (frei, ohne Anmeldung; identisch mit den Dateien im NASA-CDDIS-Archiv).
     Nach dem Download wird geprueft, welche Satellitensysteme SP3/CLK enthalten und ob alle
     vom Rover beobachteten Systeme und Satelliten abgedeckt sind.
  5  Download - drei Buttons:
       "Basisdaten + Orbits laden"   alles in einem Lauf
       "Nur Basisdaten (BEV)"        Download, Entpacken (gzip + crx2rnx), Zusammenfuehren, Zuschneiden
       "Nur Orbits & Uhren (ESA)"    SP3 + CLK je Messtag inkl. Systempruefung
     Bereits geladene Dateien werden jeweils uebersprungen.

BEV-PRODUKTE
  01S  1-s-Daten als Stundendateien  - nur ca. 60 Tage im Archiv!
  30S  30-s-Daten als Tagesdateien    - ganzes Jahr verfuegbar

ERGEBNIS IM ZIELORDNER
  <Messordner>\<STAT>00AUT_R_<JJJJDDDHHMM>_<Dauer>_<Intervall>_MO.rnx   zusammengefuehrte Basisdaten
  <Messordner>\ESA0OPSFIN_<JJJJDDD>0000_01D_05M_ORB.SP3 / _30S_CLK.CLK  Orbits und Uhren des Messtags (entpackt)
  _download\<STAT>\<JJJJ>\<DOY>\...crx.gz                              Original-Downloads (Cache)
  BEV_Protokoll_<Datum>.log                                            Protokoll je Lauf (Einstellungen,
                                                                       Rover-Dateien, Ablauf, Zusammenfassung)

MERGE-VERFAHREN
  Verlustfrei (Standard): eigener RINEX-3-Merge in Python. Uebernimmt alle Signale und
    SNR-Werte, vereinigt Beobachtungstypen und GLONASS-Slots, aktualisiert
    TIME OF FIRST/LAST OBS, entfernt doppelte Epochen.
  RTKLIB convbin: wie RTKCONV (RTKLIB 2.4.3). Liest nur die Signale, die RTKLIB 2.4.3
    kennt; ein Teil der Beobachtungen kann dabei wegfallen.

HINWEISE
  - Zeiten werden in GPS-Zeit gefuehrt (wie in den RINEX-Dateien). Der Puffer deckt die
    Differenz zu UTC ab.
  - Einstellungen werden in config.json im Tool-Ordner gespeichert.
  - Sprache: Umschalter DE | EN oben rechts im Dashboard (gilt auch fuer Log und Protokoll).
  - Bei Problemen: Inhalt des Konsolenfensters bzw. BEV_Protokoll_*.log ansehen.

ENTHALTENE FREMDSOFTWARE (Ordner bin)
  crx2rnx.exe  RNXCMP ver.4.0.5, Y. Hatanaka / GSI Japan (frei weitergebbar laut RNXCMP-Lizenz)
  convbin.exe  RTKLIB 2.4.3, T. Takasu (BSD-2-Clause-Lizenz)
