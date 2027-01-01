# agridrone-api

Backend Python pentru AgriDrone CV: detecția zonelor cu băltire și a golurilor din culturi, din imagini de dronă.
Frontend-ul este în repo-ul separat `agridrone-web`.

## Cerințe

- Python 3.12 (manager: [uv](https://docs.astral.sh/uv/))
- Docker Engine + Docker Compose v2
- MySQL 8.0+ existent, în container pe host (serverul curent rulează 8.0.44; nu este pornit de acest stack; fără PostGIS)
- Linux sau macOS (pe macOS arm64, NodeODM rulează doar prin emulare, în profilul `odm`)

## Pornire rapidă

```bash
cp .env.example .env
# completează în .env datele containerului MySQL existent
uv sync
make up
uv run agridrone --help
```

`make up` folosește `infra/docker-compose.yml` și reconstruiește imaginea. Există și un wrapper
`docker-compose.yml` în rădăcină, deci merge și:

```bash
docker compose up -d --build
```

Compose poate fi rulat și din `infra/`: fișierul încarcă `../.env` prin `env_file`, iar `MYSQL_*`
ajung în containere fără interpolare obligatorie.

API-ul este la **http://localhost:7100**, nu la 8000:

```bash
curl -i http://localhost:7100/api/v1/healthz
curl -H 'Authorization: Bearer dev-token' http://localhost:7100/api/v1/farms
```

`make up` pornește Redis, tusd, API-ul, worker-ul și beat-ul de cleanup. MySQL este containerul existent de pe host,
configurat prin `MYSQL_HOST`/`MYSQL_PORT` în `.env`; API-ul îl verifică prin `/healthz`.
Toate serviciile cu healthcheck trebuie să ajungă `healthy`. NodeODM nu pornește implicit:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile odm up -d
```

## Servicii locale

| Serviciu | Port host | URL / note |
|---|---|---|
| API | 7100 | <http://localhost:7100/docs> |
| tusd | 7101 | upload-uri reluabile, scrie în `data/store/_uploads` |
| MySQL | `MYSQL_PORT` (implicit 3306) | container existent pe host; baza `Agridrone` (case-sensitive) |
| Redis | 7103 | broker Celery |
| beat | – | cleanup periodic al upload-urilor tus abandonate |
| NodeODM | 7104 | doar cu profilul `odm`, `platform: linux/amd64` |
| Web (Vite) | 5173 | `agridrone-web`, origine permisă prin CORS |

Porturile interne din containere rămân cele din contracte (API 8000, tusd 8080, Redis 6379,
NodeODM 3000). Pe host sunt mapate în intervalul 7100–7200, ca să nu intre în conflict
cu alte containere de pe mașină. MySQL își păstrează portul existent, configurabil prin `MYSQL_PORT`.
Web-ul trebuie configurat să apeleze API-ul la `http://localhost:7100`.

Containerul MySQL existent trebuie să fie accesibil din rețeaua Docker a stack-ului. Implicit se
folosește `host.docker.internal:MYSQL_PORT` (prin `extra_hosts: host-gateway`); dacă MySQL e într-o
rețea Docker comună, setează `MYSQL_HOST` la numele containerului și atașează serviciile la acea rețea.

API-ul, worker-ul, beat-ul și tusd montează același director `data/` și rulează cu UID/GID-ul utilizatorului
hostului (`AGRIDRONE_UID`/`AGRIDRONE_GID`, exportate de Makefile), ca scrierile să fie consistente.

## Comenzi

```bash
make build         # reconstruiește imaginea api/worker (după schimbări de dependențe)
make up            # construiește și pornește infrastructura și aplicația
make down          # oprește serviciile
make logs          # logurile serviciilor
make test          # pytest
make lint          # ruff check + ruff format --check + mypy strict
make fmt           # ruff format + ruff check --fix
make migrate       # alembic upgrade head
make seed          # agridrone db seed (organizație, fermă, 3 parcele, 3 zboruri)
make mock-data     # generatorul de date mock (preset water, seed 42)
make mock-data PRESET=gaps_rows SEED=7
make mock-data PRESET=gaps_dense SEED=3
make public-data   # descarcă setul public implicit (odm_brighton_beach)
make public-data DATASET=odm_aukerman
make samples-data  # poze/video libere pentru galerie
make seed-fixture  # fixture JSON pentru DB (inserarea reală la pasul 03)
make openapi       # scrie openapi/openapi.json
make openapi-check # verifică dacă openapi/openapi.json este la zi
make gate-a0       # lint + teste + OpenAPI + smoke test compose

# ingestie locală (fallback fără browser); deduplică după SHA-256
uv run agridrone ingest folder data/synthetic/water_s42/photos --flight <flight-id>
uv run agridrone ingest cleanup --older-than-hours 48

# fotogrametrie mock (implicit) sau NodeODM, în funcție de AGRIDRONE_PHOTOGRAMMETRY_MODE
uv run agridrone photogrammetry run --flight <flight-id>
uv run agridrone photogrammetry run --flight <flight-id> --force

# analiză apă + evaluare + benchmark sintetic
uv run agridrone analyze water \
  --ortho data/synthetic/water_s42/orthophoto.cog.tif \
  --dsm data/synthetic/water_s42/dsm.cog.tif \
  --parcel data/synthetic/water_s42/parcel.geojson --out data/work/water_s42
uv run agridrone eval --pred data/work/water_s42/mask.cog.tif \
  --truth data/synthetic/water_s42/truth_mask.cog.tif
uv run agridrone bench water --seeds 1..20 --jobs 4 --check

# analiză goluri în cultură (auto alege rows/dense după FFT) + benchmark
uv run agridrone analyze gaps \
  --ortho data/synthetic/gaps_rows_s7/orthophoto.cog.tif \
  --parcel data/synthetic/gaps_rows_s7/parcel.geojson \
  --mode auto --out data/work/gaps_rows_s7
uv run agridrone bench gaps --preset gaps_rows --seeds 1..20 --jobs 4 --check
uv run agridrone bench gaps --preset gaps_dense --seeds 1..20 --jobs 4 --check

# pasul 09 — proiect ML separat: conversie date, manifest, mozaic QA (vezi ml/README.md)
uv sync --project ml --group dev
uv run --project ml python -m ml.data.cli convert-synthetic \
  --data-dir data/synthetic --out data/ml/synthetic --overwrite
uv run --project ml python -m ml.data.cli visualize \
  --dataset data/ml/synthetic --out docs/ml/tile_examples.jpg --count 20 --seed 42

# pasul 14 — planificator misiuni (JSON / KML / CSV Litchi) și simulare poze din plan
uv run agridrone mission plan --parcel data/synthetic/water_s42/parcel.geojson \
  --altitude 80 --format json --out data/work/mission.json
uv run agridrone mock photos --plan data/work/mission.json --out data/work/photos_plan --max-photos 3
```

Testele și lint-ul se pot rula și direct:

```bash
uv sync --group geo --group cv
uv run pytest
uv run ruff check
uv run mypy
```

## Teste pentru fiecare dezvoltare

Orice funcționalitate sau modificare nouă se livrează **împreună cu teste automate**, atât în repo, cât și în Test Manager. Un PR fără teste nu este considerat complet.

- Testele unitare și de integrare se scriu în `tests/` și trebuie să treacă la `uv run pytest`, `uv run ruff check` și `uv run mypy`.
- Pentru fiecare dezvoltare nouă, adăugați sau actualizați testele și în Test Manager:
  - cazurile HTTP pentru endpointurile atinse, în suita **API - AgriDrone**;
  - testele unitare și de contract din CI sunt vizibile prin suita command **Backend - CI (unit & contract, fără MySQL)**.
- După adăugare, porniți suita în Test Manager și reparați testele până când trec. Nu modificați aplicația doar ca să treacă testul.
- Datele de test se prefixează cu `[TEST QA]` și se curăță la finalul fluxului; credențialele stau doar în configurația suitei sau în `{{env.NUME}}`, niciodată în fișiere versionate.
- Dacă schimbați testele din repo, sincronizați-le în workspace-ul `workspaces/agridrone` al Test Manager înainte de rularea suitei command.
- Contractul platformei este disponibil la `GET https://testmanager.binarysquad.club/api/help`.

## Date sintetice

```bash
# scenă completă: orthophoto COG, DSM, mască adevărată, parcelă, scene.json, preview
uv run --group geo --group cv agridrone mock generate --preset water --seed 42 \
  --out data/synthetic/water_s42

# poze individuale cu EXIF GPS, tăiate din ortomozaic
uv run --group geo --group cv agridrone mock photos \
  --scene data/synthetic/water_s42 --altitude 80 --max-photos 3 \
  --out data/synthetic/water_s42/photos
```

Preseturi: `water`, `gaps_rows`, `gaps_dense`, `tiny`. Pentru teste rapide se folosește `tiny`
(512 × 512 px). Fișierele generate stau în `data/` și nu se comit.

## Seturi publice

```bash
uv run agridrone mock datasets
uv run agridrone mock download --dataset odm_brighton_beach
uv run agridrone mock download --dataset agriculture_vision   # manifest manual, fără download
```

Seturile disponibile:

- `odm_brighton_beach` — 18 poze cu GPS EXIF, BSD-2-Clause, descărcare automată;
- `odm_aukerman` — 77 poze cu GPS EXIF, CC0-1.0, descărcare automată (~543 MB);
- `agriculture_vision` — non-comercial, acces prin acceptarea termenilor;
- `dronedeploy_sample` — licență neclară, manifest manual;
- `weedmap` — licență neprecizată pe pagina setului, manifest manual;
- `cropandweed` — licență non-comercială, manifest manual.

Fiecare download scrie `MANIFEST.json` cu sursă, licență, dată, dimensiuni și SHA-256.
Datele ajung în `data/public/` și nu se comit. Seturile cu acces manual primesc doar manifestul
și un mesaj cu linkul de acces.

## Media de test

```bash
uv run agridrone mock samples          # poze + video libere, cu SOURCES.md
uv run agridrone mock samples --list
uv run agridrone mock seed-db          # fixture JSON pentru DB (inserare la pasul 03)
```

Media sunt descărcate în `data/samples/` și nu se comit; `data/samples/SOURCES.md` rămâne în git.
Seed-ul construiește organizația demo, ferma, cele 3 parcele și 3 zboruri istorice pentru parcela
`water`. Inserarea efectivă în MySQL se face la pasul 03.

## API

- Swagger UI: <http://localhost:7100/docs>; OpenAPI: `openapi/openapi.json`.
- Autentificare dev: `Authorization: Bearer dev-token` (acceptat doar când `AGRIDRONE_ENV=dev`).
  În Swagger, apasă **Authorize** și introdu `dev-token` (fără prefixul `Bearer`).
- Codul auth-ului: `src/agridrone/api/deps.py`; tokenul se configurează cu
  `AGRIDRONE_DEV_TOKEN`, iar userul dev este creat de `agridrone db seed`.
- Nu există încă login real; OIDC/user-parolă vine la pasul 16.
- Endpoint-uri core: `/api/v1/farms`, `/api/v1/parcels`, `/api/v1/parcels/{id}/crops`,
  `/api/v1/flights`, `/api/v1/parcels/import`, `/api/v1/missions`.
- Rezultate H4 (stub-uri funcționale cu date demo deterministe până la pipeline-ul din pașii 10–11):
  `GET /api/v1/farms/{id}/summary`, `GET /api/v1/farms/{id}/weather`,
  `GET /api/v1/parcels/{id}/timeline`, `GET /api/v1/parcels/{id}/stats`,
  `GET /api/v1/parcels/{id}/compare`, `POST /api/v1/parcels/{id}/risk-map`,
  `GET /api/v1/analyses/{id}/detections.geojson`,
  `GET /api/v1/analyses/{id}/export?format=geojson|shp|kml|csv`,
  `GET /api/v1/orthomosaics/{id}/tilejson` + tile-uri semnate,
  `GET /api/v1/risk-maps/{id}/tilejson` + tile-uri semnate, `POST /api/v1/reports` (PDF).
  `GET /api/v1/media/{id}/stream.m3u8` este stub 501 până la pasul 13.
  Rândurile reale din `orthomosaic`/`analysis_run`/`detection`/`parcel_stat`/`weather_event`
  au prioritate când există; altfel rezultatele sunt derivate din zboruri (profiluri demo).
- `GET /api/v1/meta/classes` și `GET /api/v1/healthz` sunt publice; tile-urile folosesc URL-uri
  semnate HMAC (valabile 1 h) sau tokenul dev în Swagger.
- Erorile sunt `application/problem+json` (RFC 9457).

```bash
curl -H 'Authorization: Bearer dev-token' http://localhost:7100/api/v1/farms
```

## Dacă API-ul nu pornește

Dacă `docker compose` raportează o variabilă lipsă, rulează:

```bash
make env
```

Apoi:

```bash
docker compose ps
docker compose logs --tail=100 api
curl -i http://localhost:7100/api/v1/healthz
```

Dacă `healthz` răspunde 503, verifică:

1. MySQL-ul existent este accesibil din container:
   ```bash
   docker compose exec api python - <<'PY'
   import os, socket
   socket.create_connection((os.environ["MYSQL_HOST"], int(os.environ["MYSQL_PORT"])), timeout=3)
   print("MySQL reachable")
   PY
   ```
2. `.env` are `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER` și `MYSQL_PASSWORD`
   corecte; numele bazei este **`Agridrone`**, cu majusculă (MySQL pe Linux este case-sensitive).
   Dacă MySQL e într-o rețea Docker privată, pune `MYSQL_HOST` la numele containerului
   și atașează stack-ul la acea rețea.
3. Schema există:
   ```bash
   make migrate
   make seed
   ```
4. Imaginea a fost reconstruită după schimbări de dependențe:
   ```bash
   make build
   docker compose up -d --wait
   ```

## Configurare

Toate variabilele aplicației au prefixul `AGRIDRONE_` și sunt citite cu `pydantic-settings`.
Lista completă este în `.env.example`. `.env` nu se comite niciodată.

- `AGRIDRONE_ENV=dev|prod` — în `prod` logurile sunt JSON; în `dev`, text.
- `AGRIDRONE_STORAGE_DIR` — rădăcina fișierelor aplicației (implicit `./data/store`).
- `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD` — sursa unică pentru conexiunea MySQL; URL-ul SQLAlchemy este construit din ele. Nu există host/port/bază hardcodate în cod.
- `AGRIDRONE_REDIS_URL` — în Docker hostul este `redis`.
- `AGRIDRONE_CORS_ORIGINS` — listă separată prin virgule.
- Geometriile sunt stocate ca GeoJSON (EPSG:4326, lon/lat) în coloane `JSON`, cu coloane `bbox_*` pentru indexare; calculele metrice se fac în UTM, în Python.

## Structură

```
src/agridrone/
├── core/      # config, logging, coduri de clase, erori de domeniu
├── api/v1/    # routere FastAPI
├── db/        # modele SQLAlchemy, sesiuni, migrări Alembic
├── storage/   # FileStore pe disc local (pasul 04)
├── ingest/    # EXIF, validare, asociere zbor (pasul 04)
├── photogrammetry/  # mock + NodeODM (pasul 05)
├── geo/       # COG, reproiectare, decupare, teren (pasul 06)
├── cv/        # analizoare water/gaps (pașii 07–08)
├── mission/   # planificator de misiuni (pasul 14)
├── mock/      # date sintetice (pasul 02)
├── workers/   # Celery (pasul 10)
└── cli.py     # comanda `agridrone`
```

Contracte obligatorii: [`docs/dev-plan/00-contracts.md`](docs/dev-plan/00-contracts.md).
Planul pe faze: [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).
