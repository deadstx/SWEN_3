# Document Management System

Ein Dokumentenmanagementsystem zum **Archivieren, Verarbeiten, Durchsuchen und Verwalten von PDF-Dokumenten**.

Hochgeladene PDFs werden in einem Objektspeicher abgelegt, per **OCR** automatisch in Text umgewandelt und in **Elasticsearch** für die **Volltext- und Fuzzy-Suche** indexiert. Dokumente lassen sich über Metadaten, Tags und Sammlungen verwalten.

Projekt im Rahmen des **SWEN3 BIF5 Semesterprojekts**. Aktueller Stand: **Sprint 5** (Google Gemini und Android-App). Siehe [Sprint-5-Änderungen und Abnahmetest](SPRINT-5.md).

## Architektur

```
Frontend (Next.js) ──► Backend (Spring Boot) ──► RustFS (PDF-Dateien)
                            │   │
                            │   └──► PostgreSQL (Metadaten, objectKey)
                            ▼
                       ocr.queue (RabbitMQ)
                            ▼
                OCR-Worker (Python, Tesseract)
                  lädt PDF aus RustFS
                            ▼
                      index.queue (RabbitMQ)
                            ▼
               Indexing-Worker (Python) ──► Elasticsearch
                                                 ▲
Frontend-Suche ──► Backend /api/documents/search ┘
```

| Service | Technologie | Port | Aufgabe |
|---|---|---|---|
| `frontend` | Next.js | 3000 | Web-UI (Dashboard, Dokumente, Sammlungen, Upload, Suche) |
| `backend` | Spring Boot (Java 25) | 8080 / 8081 | REST-API, Validierung, Speicherung, Suche |
| `postgres` | PostgreSQL 17 | 5432 | Metadaten (Name, Größe, Tags, `objectKey`, Sammlungen) |
| `rustfs` | RustFS (S3-kompatibel) | 9000 / 9001 | Ablage der PDFs (Bucket `documents`), Konsole auf 9001 |
| `rabbitmq` | RabbitMQ 4 | 5672 / 15672 | Queues zwischen Backend und Workern |
| `ocr-worker` | Python, Tesseract, Poppler | – | PDF laden, Text erkennen |
| `genai-worker` | Python, Gemini API | - | OCR-Text zusammenfassen und Ergebnis ans Backend melden |
| `indexing-worker` | Python | – | Text in Elasticsearch schreiben |
| `elasticsearch` | Elasticsearch 8.15 | 9200 | Volltext- und Fuzzy-Suche |

## Ablauf eines Uploads

1. Das Frontend sendet das PDF an `POST /api/documents`.
2. Das Backend prüft die Datei (nur PDF, nicht leer) und legt sie in RustFS unter `documents/<uuid>.pdf` ab. Die Metadaten und der `objectKey` kommen in PostgreSQL. Schlägt das Speichern der Metadaten fehl, wird das PDF in RustFS wieder entfernt.
3. Nach dem PostgreSQL-Commit sendet das Backend eine Nachricht an `ocr.queue`.
4. Der OCR-Worker lädt das PDF aus RustFS, wandelt die Seiten in Bilder um, erkennt den Text mit Tesseract (Deutsch + Englisch) und sendet ihn an `index.queue` und `genai.queue`.
5. Der Indexing-Worker schreibt den Text in den Elasticsearch-Index `documents` (Dokument-ID = ID aus PostgreSQL).
6. Der GenAI-Worker ruft Gemini auf und schickt das Ergebnis über `genai.result.queue` zurück. Das Backend speichert Zusammenfassung und Status in PostgreSQL.
7. Die Suche im Frontend ruft `GET /api/documents/search?q=...` auf. Das Backend fragt Elasticsearch ab (Felder `text` und `fileName`, `fuzziness: AUTO`) und lädt die Treffer aus PostgreSQL.

## Queues und Nachrichtenformate

`ocr.queue` (Backend → OCR-Worker):

```json
{
  "documentId": 42,
  "fileName": "HelloWorld.pdf",
  "bucket": "documents",
  "objectKey": "documents/<uuid>.pdf"
}
```

`index.queue` (OCR-Worker → Indexing-Worker):

```json
{
  "documentId": 42,
  "fileName": "HelloWorld.pdf",
  "text": "Hello World ..."
}
```

Beide Queues sind `durable`. Fehlerhafte Nachrichten werden von den Workern verworfen (kein Requeue), damit die Queue nicht blockiert.

## REST-API

Dokumente (`/api/documents`):

| Methode | Pfad | Beschreibung |
|---|---|---|
| POST | `/api/documents` oder `/` auf Port 8080 | PDF hochladen (`multipart/form-data`, Feld `file`) |
| GET | `/api/documents` | Alle Dokumente |
| GET | `/api/documents/{id}` | Ein Dokument |
| GET | `/api/documents/{id}/download` | PDF aus RustFS (inline, für Vorschau und Download) |
| GET | `/api/documents/search?q=...` | Volltext- und Fuzzy-Suche |
| PATCH | `/api/documents/{id}` | Name und/oder Tags ändern |
| DELETE | `/api/documents/{id}` | Löscht Metadaten, PDF in RustFS und den Suchindex-Eintrag |

Sammlungen (`/api/collections`): `POST`, `GET`, `GET /{id}`, `DELETE /{id}`, `PUT /{id}/documents/{documentId}`, `DELETE /{id}/documents/{documentId}`.

Fehler werden als HTTP-Problem-Responses geliefert. Probleme mit dem Objektspeicher ergeben HTTP 503.

## Starten

Voraussetzung: Docker Desktop.

```sh
docker compose up --build
```

Entwicklungsmodus (Frontend mit Hot Reload):

```sh
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

| Was | URL |
|---|---|
| Frontend | http://localhost:3000 |
| Backend | http://localhost:8081 |
| RustFS-Konsole | http://localhost:9001 |
| RabbitMQ-Verwaltung | http://localhost:15672 (`guest` / `guest`) |
| Elasticsearch | http://localhost:9200 |

Die lokalen Zugangsdaten für RustFS sind `paperlessadmin` / `paperless-local-secret`. Sie lassen sich über die Umgebungsvariablen `STORAGE_ACCESS_KEY` und `STORAGE_SECRET_KEY` überschreiben (gilt für RustFS, Backend und OCR-Worker).

## Mobile App (Android-Emulator)

Die Android-App liegt in `swen3-android/` und nutzt dieselbe REST-API wie das Web-UI. Im Emulator erreicht sie das Backend unter `http://10.0.2.2:8080` (voreingestellt).

Voraussetzungen: Android Studio mit SDK unter `~/Library/Android/sdk` (Build Tools ab 36), ein JDK ab 17 und ein angelegtes virtuelles Gerät (AVD). Das Backend muss laufen (`docker compose up --build -d`).

APK bauen (macOS/Linux):

```sh
./swen3-android/build.sh
```

Verfügbare Emulatoren anzeigen und einen starten (hier `Pixel_9`):

```sh
~/Library/Android/sdk/emulator/emulator -list-avds
~/Library/Android/sdk/emulator/emulator -avd Pixel_9 &
~/Library/Android/sdk/platform-tools/adb wait-for-device
```

App installieren, Test-PDF auf den Emulator kopieren und die App starten:

```sh
~/Library/Android/sdk/platform-tools/adb install -r swen3-android/build/Paperless-SWEN3.apk
~/Library/Android/sdk/platform-tools/adb push demo/HelloWorld.pdf /sdcard/Download/
~/Library/Android/sdk/platform-tools/adb shell am start -n at.technikum.swen3mobile/.MainActivity
```

In der App „PDF auswählen“ drücken, im Seitenmenü „Downloads“ öffnen und `HelloWorld.pdf` wählen. „Dokumente aktualisieren“ zeigt danach Status und Zusammenfassung. Erscheint die Datei nicht in der Auswahl, den Download-Ordner neu einlesen lassen:

```sh
~/Library/Android/sdk/platform-tools/adb shell content call --method scan_volume --uri content://media --arg external_primary
```

Unter Windows wird die APK mit `.\swen3-android\build.ps1 -Sdk <SDK-Pfad> -Jdk <JDK-Pfad>` gebaut (siehe [SPRINT-5.md](SPRINT-5.md)).

## Abnahmetest (Sprint 4)

1. `docker compose up --build` ausführen und warten, bis alle Container laufen.
2. `HelloWorld.pdf` im Frontend unter http://localhost:3000/upload hochladen.
3. Optional prüfen: `docker compose logs ocr-worker` zeigt `OCR done`, `docker compose logs indexing-worker` zeigt `Indexed documentId=...`.
4. Unter http://localhost:3000/documents im Suchfeld nach `Hello` suchen. `HelloWorld.pdf` erscheint in der Liste.

Direkt prüfen, was im Index liegt:

```sh
curl "http://localhost:9200/documents/_search?q=Hello"
```

## Hinweise

- PDFs, die vor Sprint 4 hochgeladen wurden, sind nicht im Suchindex, weil ihr OCR-Job nie lief. Sie müssen neu hochgeladen werden.
- Der Elasticsearch-Python-Client ist auf Version 8 festgelegt (`elasticsearch>=8,<9`), passend zum Server 8.15.
- Als Objektspeicher wird RustFS verwendet (S3-kompatibel) statt MinIO. Der Zugriff erfolgt über die S3-API mit Path-Style-Adressierung und der Region `us-east-1`.

## Integrationstest (Sprint 6)

Der Test prüft die User Story "US-019 - Elasticsearch integrieren". Überprüft wird: PDF hochladen und über einen Begriff aus dem
Dokumentinhalt wiederfinden. Er lädt `demo/HelloWorld.pdf` über die REST-API
hoch und sucht nach `summaries`. Der Begriff steht im PDF-Text und fehlt im
Upload-Dateinamen. Der Test prüft die Dokument-ID aus der Upload-Antwort, damit
Treffer aus früheren Uploads keinen falschen Erfolg auslösen. Er löscht das
Testdokument anschließend über die REST-API.

Voraussetzungen sind Docker Desktop und Python 3 (ohne zusätzliche Pakete).
Im Projektordner zunächst alle Container starten und warten, bis das Backend
unter Port 8081 erreichbar ist:

```sh
docker compose up --build -d
python integration-test.py
```

Der Test wartet standardmäßig bis zu 120 Sekunden auf das Suchergebnis.
Mit `python integration-test.py --timeout 180` lässt sich das Zeitlimit erhöhen.
Bei Erfolg gibt der Test `PASS` aus. Bei einem Fehler endet er mit Exitcode 1.
Für die Fehlersuche helfen `docker compose logs backend ocr-worker indexing-worker elasticsearch`.
Für diesen Ablauf ist kein Gemini-Key erforderlich.

## Access-Log-Batch (Sprint 6)

Der Compose-Service `access-log-batch` importiert XML-Dateien externer Systeme
standardmäßig täglich um 01:00 Uhr (Europe/Vienna). Er legt die Tabellen
`access_log_imports` und `access_log_entries` beim ersten Import an.
Die Quelldatei wird erst nach dem PostgreSQL-Commit ins Archiv verschoben.
Bei einem Importfehler bleibt sie im Eingabeordner. Scheitert nur das
Verschieben, bleiben sowohl die gespeicherten Zeilen als auch die XML-Datei
erhalten. Beim nächsten Lauf erkennt PostgreSQL den SHA-256-Hash des
Dateiinhalts als bereits importiert. Der Worker versucht dann erneut, die
Datei zu archivieren. Der Hash ist der Primärschlüssel in
`access_log_imports`.

| Variable in `.env` | Standard | Bedeutung |
| --- | --- | --- |
| `ACCESS_LOG_CRON` | `0 1 * * *` | Cron-Zeitplan (Minute, Stunde, Tag, Monat, Wochentag) |
| `ACCESS_LOG_TIMEZONE` | `Europe/Vienna` | IANA-Zeitzone für den Zeitplan |
| `ACCESS_LOG_PATTERN` | `access-*.xml` | Glob-Muster für Dateinamen |
| `ACCESS_LOG_DATA_DIR` | `./batch-data` | Arbeitsordner auf dem Host, im Container unter `/batch` eingebunden |
| `ACCESS_LOG_INPUT_DIR` | `/batch/input` | Eingabeordner im Container, unter `/batch` |
| `ACCESS_LOG_ARCHIVE_DIR` | `/batch/archive` | Archivordner im Container, unter `/batch` |

Beispieldateien liegen unter `demo/access-logs/`.

```xml
<accessLogs source="gateway">
    <entry timestamp="2026-12-07T08:13:00+01:00" method="GET" path="/documents" status="200"/>
</accessLogs>
```

| Feld | Regel |
| --- | --- |
| `source` | Nicht leerer Name des Quellsystems. Gilt für alle Zugriffe der Datei. |
| `timestamp` | Datum und Uhrzeit mit Sekunden, optional bis zu sechs Nachkommastellen, mit UTC-Offset oder `Z`. |
| `method` | HTTP-Methodentoken, beispielsweise `GET` oder `POST`. |
| `path` | Beginnt mit `/` und enthält keine Leerzeichen oder anderen Whitespace. |
| `status` | Dreistelliger HTTP-Statuscode von 100 bis 599. |

Eine Datei enthält mindestens einen `entry`. Zusätzliche Attribute, Kindelemente,
Textinhalte und DTDs werden abgewiesen. Der Worker validiert alle Einträge
vor dem Speichern. Bei einem ungültigen Eintrag protokolliert er dessen
Nummer und den Grund. Die gesamte Datei bleibt im Eingabeordner.

Externe Systeme sollen fertige Dateien unter dem
Zielnamen im Eingabeordner bereitstellen, etwa durch Umbenennen einer
temporären Datei nach dem Schreiben.

Mit der Standardkonfiguration lässt sich der Import sofort demonstrieren
(PowerShell im Projektordner):

```powershell
New-Item -ItemType Directory -Force batch-data/input | Out-Null
Copy-Item demo/access-logs/*.xml batch-data/input/
docker compose up --build -d
docker compose run --rm access-log-batch --once
docker compose exec -T postgres psql -U documentuser -d documentdb -c "SELECT i.file_name, e.source_system, e.occurred_at, e.http_method, e.request_path, e.status_code FROM access_log_entries e JOIN access_log_imports i USING (content_hash) ORDER BY e.id;"
Get-ChildItem batch-data/archive
```

Auf einer leeren Datenbank ergeben die zwei Beispieldateien drei Logeinträge.
Ein erneutes Kopieren und Importieren derselben Dateien erzeugt keine weiteren
Datenbankeinträge. Der geplante Dienst protokolliert nach jedem Lauf sein
Ergebnis. Die Logs lassen sich mit `docker compose logs access-log-batch` lesen.

## Tests

Unit-Tests des Backends laufen beim Docker-Build mit, lokal im Ordner `swen3-backend`:

```sh
./mvnw test
```

## Projektstruktur

```
swen3-backend/           Spring Boot REST-API
swen3-frontend/          Next.js Web-UI
swen3-ocr-worker-py/     Python OCR-Worker
swen3-indexing-worker/   Python Indexing-Worker
docker-compose.yml       Alle Services
docker-compose.dev.yml   Overrides für die Entwicklung
```

## Beteiligte

- Lars Hosnedl – deadstx
- Elena Dordevic – elenaDord
- Abdussalim Sen – salimsn