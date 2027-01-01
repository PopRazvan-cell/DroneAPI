# Starea implementării

**Ultima actualizare:** 2027-01-01
**Pas curent:** **11 — API rezultate (stub-uri H4 funcționale)** (out-of-order pentru DroneWeb; pașii 10 și pipeline-ul real rămân neîncepuți, pasul 09 rămâne la Pas 1)

Se bifează un pas numai după ce criteriile lui de acceptanță sunt îndeplinite. După fiecare pas:
commit + push, apoi actualizarea acestui fișier.

| Pas | Componentă | Stare |
|---|---|---|
| 01 | [Repo, tooling, infra locală](01-repo-infra.md) | ✅ Completat |
| 02 | [Date mock: generator sintetic + seturi publice](02-mock-data.md) | ✅ Completat (A, B, C) |
| 03 | [Baza de date + API core](03-db-api-core.md) | ✅ Completat |
| 04 | [Stocare + ingestie media](04-ingest-storage.md) | ✅ Completat |
| 05 | [Fotogrametrie](05-photogrammetry.md) | ✅ Completat |
| 06 | [Procesare geo](06-geo-processing.md) | ✅ Completat |
| 07 | [CV A: detecție apă](07-cv-water-baseline.md) | 🔧 Implementat; benchmark sintetic trecut; validare reală rămasă |
| 08 | [CV B: goluri în cultură](08-cv-gaps-baseline.md) | ✅ Completat (benchmark sintetic) |
| 09 | [ML: antrenare modele](09-ml-training.md) | 🔧 Pas 1: date + manifest + QA; antrenare în așteptare |
| 10 | [Orchestrare pipeline](10-pipeline-orchestration.md) | ☐ |
| 11 | [API rezultate](11-results-api.md) | 🔧 Stub-uri H4 funcționale (date demo deterministe; persistarea reală după pasul 10) |
| 12 | Frontend (`agridrone-web`) | ➖ Alt repo |
| 13 | [Media: galerie și video](13-media-video.md) | ☐ |
| 14 | [Planificator de misiuni](14-mission-planner.md) | ✅ Completat (inclusiv extensia REST DroneApp) |
| 15 | [End-to-end + demo](15-e2e-demo.md) | ☐ |
| 16 | [Deploy](16-deploy.md) | ☐ |

## Note

- **Pasul 01** este complet la nivel de cod și configurație. În sandbox, `make up` nu a putut rula
  pentru că nu există Docker daemon; `docker compose config -q` trece. Rularea completă a stack-ului
  și verificarea `healthy` se fac pe hostul cu Docker.
- **Pasul 02, Partea A:** generator determinist pentru cele 4 preseturi, COG-uri valide,
  `mock photos` cu EXIF GPS, preview-uri și teste (52 de teste în total).
- **Pasul 02, Partea B:** registry cu 6 seturi publice, download automat pentru ODM Brighton Beach
  și Aukerman, manifeste cu licență/SHA-256, manifeste manuale pentru seturile restricționate.
  Brighton Beach a fost descărcat și verificat (18 poze, BSD-2-Clause).
- **Pasul 02, Partea C:** video și două poze de la sol cu licențe libere (Commons), `SOURCES.md`
  comis, seed fixture cu organizație, fermă, 3 parcele, 3 culturi și 3 zboruri istorice.
  Inserarea în MySQL se face la pasul 03.
- **Pasul 03:** schemă SQLAlchemy + migrare Alembic, JSON geometry + bbox, auth dev, CRUD
  ferme/parcele/culturi/zboruri, import GeoJSON/KML/SHP, seed DB. 75 de teste trec; testul de
  migrare este sărit local (lipsă `REFERENCES` pentru baze noi) și rulează în CI pe o bază dedicată.
- **Pasul 04:** FileStore local cu protecție la traversal, URL-uri semnate HMAC (expirare 15 min),
  hook-uri tusd `pre-create`/`post-finish`, ingestie EXIF/XMP + ffprobe, deduplicare SHA-256,
  blur score, asociere GPS cu buffer de 50 m, thumbnail 512 px, sumar de captură, respingeri
  înregistrate în `media_rejection`, comandă `agridrone ingest folder` și cleanup pentru
  upload-uri abandonate. 111 teste trec, 2 sunt sărite local (migrarea pe bază dedicată și
  testul E2E tus, care rulează în Test Manager cu infrastructura live). Fluxul a fost verificat
  pe setul ODM Brighton Beach (18 poze). În Test Manager: suita API 56/56, suita command
  97/97 și suita E2E media 1/1. Reluarea unui upload întrerupt și testul de migrare se
  validează pe host/CI, unde există Docker respectiv `TEST_MIGRATION_DATABASE_URL`.
- **Pasul 05:** `PhotogrammetryEngine`, `MockEngine` (implicit, copiază COG-urile unei scene
  sintetice), `NodeOdmEngine` cu PyODM, conversie COG, persistență `orthomosaic` cu raport/GSD/
  footprint/error_message și comanda `agridrone photogrammetry run`. 120 teste trec, 3 sunt
  sărite local (migrarea pe bază dedicată, E2E tus și E2E NodeODM; ultimele două rulează în
  Test Manager). NodeODM real a procesat setul public Brighton Beach (18 poze) în suita
  `E2E - Photogrammetry (NodeODM)`; orthophoto/DSM sunt COG valide. Deschiderea vizuală în
  QGIS rămâne verificarea manuală finală.
- **Pasul 06:** biblioteca geo completă: `crs` (round-trip Hypothesis), `cog` pe tipuri
  (RGB/DEM/mask/prob), `raster` (aliniere, ferestre, scriere), `clip` cu transform de fereastră,
  `terrain` (WhiteboxTools + fallback numpy), `vectorize`, `grid` și `coregister` ORB/RANSAC.
  139 teste trec, 3 sunt sărite local. Binarul WhiteboxTools este descărcat la build-ul imaginii
  Docker, nu la runtime.
- **Pasul 07:** `WaterBaselineAnalyzer` (cromaticitate + ExG + textură + prior DSM),
  `cv/eval.py`, comenzile `analyze water`, `eval` și `bench water`. Benchmark pe 20 seed-uri
  `water`: cu DSM IoU=0,9875±0,0040, eroare de arie 1,23%±0,40%; fără DSM IoU=0,9887±0,0030,
  eroare 1,12%±0,29%; timp ~14 s pe scena water. Umbrele sintetice testate separat (≤20%).
  Testat și pe o fotografie reală DJI Mini 2 cu iaz (fără georeferențiere): 11.459 px apă
  detectați, fără false pozitive mari; validarea pe ortomozaic DroneDeploy georeferențiat
  rămâne de făcut.
- **Pasul 08:** `cv/gaps/` cu `vegetation.py` (ExG/cromaticitate + Otsu, separare cultură
  verde/buruieni), `dense.py` (grilă 2 m, prag absolut/relativ la mediană), `rows.py` (FFT 2D
  pentru unghi/pas + rafinare prin proiecție, profil pe bandă de ±10 cm, agregare poligoane)
  și `auto.py`; comenzi `analyze gaps` și `bench gaps`, evaluare generică pe clasa `gap`.
  Pe 20 de seed-uri: `gaps_rows` IoU=0,9275±0,0252, recall=0,9571±0,0113 (0,9573 pe goluri
  >1 m), eroare unghi 0,011°, eroare `gap_pct` 2,15%±2,33%; `gaps_dense` IoU pe grilă
  0,9802±0,0323 (pixel 0,7091±0,0305), eroare `gap_pct` 4,98%±3,28%; `auto` corect 40/40.
  Teste dedicate pentru umbre, buruieni în gol, FFT, dense și evaluare. La validare s-au
  corectat două erori în generatorul sintetic (`gaps_dense` avea doar ~60% vegetație;
  dreptunghiurile `gaps_rows` erau desenate „bow-tie”), documentate în `08-cv-gaps-baseline.md`.
- **Pasul 09, Pas 1 (2026-12-28):** proiect `ml/` cu `uv.lock`, convertoare comune 512×512
  pentru `synthetic`, `dronedeploy` și `agriculture_vision`, `manifest.parquet` cu sursă/scenă/
  split/GSD/clase și metadate de licență, plus mozaicul QA cu 20 tile-uri (`docs/ml/tile_examples.jpg`).
  Demo-ul local are 227 tile-uri din 4 scene sintetice (split-uri pe scenă; fără scurgere).
  Licențe verificate pe web: `synthetic` intern; DroneDeploy **fără licență explicită** (repo
  arhivat, fără LICENSE, link Dropbox 403; permisiune necesară); Agriculture-Vision
  **non-comercial, fără redistribuire**; ODM Brighton Beach BSD-2-Clause dar fără etichete pixel.
  DroneDeploy și Agriculture-Vision nu au fost descărcate; Pașii 2–4 rămân în așteptare după
  confirmarea exemplelor.
- **Pasul 11 / H4 (2027-01-01, out-of-order pentru DroneWeb):** stub-uri H4 funcționale în
  `src/agridrone/api/v1/results.py` (+ `results_demo.py`, `results_tiles.py`, `results_export.py`,
  `results_schemas.py`), versiune API `0.3.0`, 39 de căi OpenAPI:
  `GET /farms/{id}/summary`, `GET /farms/{id}/weather`, `GET /parcels/{id}/timeline`,
  `GET /parcels/{id}/stats`, `GET /parcels/{id}/compare`, `POST /parcels/{id}/risk-map`,
  `GET /analyses/{id}/detections.geojson`, `GET /analyses/{id}/export?format=geojson|shp|kml|csv`,
  `GET /orthomosaics/{id}/tilejson`, `GET /orthomosaics/{id}/tiles/{z}/{x}/{y}.png`,
  `GET /risk-maps/{id}/tilejson`, `GET /risk-maps/{id}/tiles/{z}/{x}/{y}.png`,
  `POST /reports` (PDF), plus stub-ul `GET /media/{id}/stream.m3u8` (501 până la pasul 13).
  Până la pipeline-ul din pașii 10–11, rezultatele sunt derivate determinist din zborurile și
  parcelele existente (3 profile: `reference_dry`, `post_rain` 24 h/72 h); rândurile reale din
  `orthomosaic`/`analysis_run`/`detection`/`parcel_stat`/`weather_event` au prioritate când există.
  Tile-urile sunt PNG-uri sintetice 256×256 semnate HMAC (fără `titiler` încă); exporturile și
  raportul PDF sunt generate local, fără dependențe noi. Fără ML/pipeline și fără migrare nouă.
- **Pasul 14 (2026-12-29, out-of-order pentru DroneApp):** planificator pur în
  `agridrone/mission/` (`camera`, `grid`, `estimate`, `export`, `types`), cu format misiune
  `format_version=1` + `sha256` canonic, export JSON/KML/Litchi CSV (46 coloane verificate) și
  simulare `mock photos --plan`. API complet: preview/CRUD/export, plus extensia DroneApp
  (`GET /missions?status=ready`, `GET /missions/{id}?format=json`, `POST /missions/{id}/runs`,
  `POST /mission-runs/{id}/events` idempotent, `PATCH /mission-runs/{id}`, `GET /missions/{id}/runs`),
  cu tabelele `mission`, `mission_run`, `mission_run_event` (migrarea `a7d9f0c2e4b1`). Pe 20 ha la
  80 m (75/70): 323 poze, 17 leg-uri, 24 min, 2 baterii; prima baterie ≈13,3 ha. Teste Hypothesis
  convex/concav, export și integrare API/izolare organizație; 164 teste trec (3 sărite local); OpenAPI regenerat (25 căi).
  Pasul 14 fusese plasat târziu în plan (A3, independent de 09); a fost făcut acum deoarece
  DroneApp are nevoie de contractul de misiuni înainte de pașii D03–D05.
- **Baza de date:** MySQL 8.0.44 (InnoDB, `utf8mb4`) rulează în containerul existent de pe host;
  compose-ul nu pornește un MySQL. Conexiunea se configurează prin `MYSQL_HOST`/`MYSQL_PORT`/
  `MYSQL_DATABASE`/`MYSQL_USER`/`MYSQL_PASSWORD`. Geometriile sunt GeoJSON (EPSG:4326, lon/lat)
  în coloane `JSON`, cu coloane `bbox_*` pentru index B-tree; fără PostGIS. Calculele metrice se fac
  în Python, în UTM.
- Pentru `make up`, `.env` trebuie să conțină datele reale ale MySQL-ului existent; stack-ul nu
  creează baza de date și nu pornește un container MySQL.
- Porturile publicate pe host pentru stack-ul nostru sunt în intervalul **7100–7200**:
  API `7100`, tusd `7101`, Redis `7103`, NodeODM `7104`. MySQL folosește portul existent
  (`MYSQL_PORT`, implicit `3306`). Porturile interne din containere rămân cele din contracte.
