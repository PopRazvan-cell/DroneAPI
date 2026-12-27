# 07: CV A, detecția zonelor cu apă (baseline clasic)

| | |
|---|---|
| **Scop** | Primul analizor funcțional: unde e apă, ce % din parcelă, câte zone |
| **Depinde de** | 02, 06 |
| **Model AI** | Implementare: **mare** · Review: **mare** · Experimente de parametri și notebook: **mediu** |
| **Durată** | 4–6 zile |

> **Stare:** 🔧 Implementat și benchmark-uit pe sintetic la 2026-12-27. `WaterBaselineAnalyzer`
> (pipeline spectral + textură + prior DSM), `cv/eval.py`, comenzile `analyze water`, `eval`
> și `bench water` sunt disponibile. Pe 20 de seed-uri `water`: IoU=0,9875±0,0040 și eroare
> de arie 1,23% cu DSM; fără DSM IoU=0,9887±0,0030. Timp pe scena `water`: ~14 s. Testat
> suplimentar pe o fotografie reală DJI Mini 2 cu iaz (fără georeferențiere): pragurile
> implicite detectează bazinul, cu limitările date de lipsa DSM-ului și a ortorectificării.
> Validarea pe un ortomozaic DroneDeploy georeferențiat rămâne de făcut.

## Pipeline și praguri implicite

1. **Decupare pe parcelă** cu `geo.clip` (transform-ul ferestrei este păstrat).
2. **Normalizare de lumină** prin cromaticitate (`r/(r+g+b)`, etc.); opțional `gray_world`.
3. **Candidat spectral:** dominanță albastru-verde `b_c - r_c > prag` (prag adaptiv Otsu
   mărginit între 0,05 și 0,18), `ExG = 2g_c - r_c - b_c >= 0,0`, fracție albastră
   `b_c >= 0,30`, saturație `<= 0,75`, luminozitate `0,03..0,80`.
   Motivație: apa absoarbe roșul și reflectă albastru/verde; umbrele păstrează cromatica
   solului (roșu dominant), deci nu trec pragul de dominanță albastră. Pragurile largi
   acoperă și apa verde-închis cu alge/reflexii din fotografiile reale.
4. **Textură:** deviația standard locală (Gaussian, sigma=2 px) `<= 0,050`; apa este netedă,
   solul/vegetația au textură mai mare, iar umbrele peste sol rămân texturate. Valoarea
   permite riplurile și compresia JPEG din fotografiile reale.
5. **Prior de teren:** dacă există DSM, `depth_in_sink >= 0,005 m`; componentele spectrale
   slabe sunt păstrate doar dacă ating prior-ul dilatat cu 1 m. Pixelii cu apă albastră
   puternică (`blue_dom >= 0,10`, `ExG >= 0,03`) rămân candidați direcți.
6. **Post-procesare:** open/close box de 0,05/0,10 m, eliminare componente < 0,5 m²,
   umplere găuri < 1 m².
7. **Sol ud:** pixeli întunecați, nesaturați, adiacenți apei (~1 m), cu textură locală
   `>= 0,005`; clasa `wet_soil`.
8. **Ieșiri:** `mask.cog.tif` (coduri §5), `detections.geojson` (apă + sol ud), `stats.json`,
   `debug/*.png` (candidați, prior, apă, sol ud).

## Ce se construiește (`agridrone/cv/water/baseline.py`)

Clasa `WaterBaselineAnalyzer` implementează `Analyzer` din contracte §6. Pașii pipeline-ului:

1. **Pregătire:** decupare pe parcelă (`geo.clip`), normalizare de lumină (gray-world sau CLAHE pe L din Lab), opțional pe tile-uri.
2. **Caracteristici per pixel:**
   - `V`, `S` (HSV), `L`, `a`, `b` (Lab);
   - `ExG = 2g − r − b` (pe cromaticitate normalizată), `VARI`;
   - textură: `local_std(gray, 7)`;
   - opțional, entropie locală.
3. **Candidați spectrali:**
   - praguri adaptive per scenă (Otsu sau percentile) pe întunecime, saturație și netezime, cu `ExG < 0`;
   - toate pragurile sunt în `params`, cu valori implicite documentate.
4. **Prior de teren** (dacă există DSM):
   - `depth_in_sink > d_min` sau `TWI > t_min`;
   - candidații se păstrează doar dacă ating o zonă de prior dilatată cu `prior_dilate_m`.
5. **Sol ud:** pixeli întunecați, nesaturați, adiacenți apei, dar cu textură → clasa `wet_soil`.
6. **Post-procesare:** open/close, `remove_small_objects(min_area_m2)`, umplerea găurilor mici.
7. **Ieșiri:**
   - masca (coduri §5);
   - poligoane (`geo.vectorize`);
   - statisticile din §7: `water_pct`, `water_area_m2`, `water_zones`, `water_max_zone_m2`, `wet_soil_pct`;
   - `debug/`: hărțile intermediare (candidați, prior, final) ca PNG.

### CLI

```bash
agridrone analyze water --ortho data/synthetic/water_s42/orthophoto.cog.tif \
  --dsm data/synthetic/water_s42/dsm.cog.tif --parcel data/synthetic/water_s42/parcel.geojson \
  --out data/work/water_s42 [--params params.yaml]
```

### Evaluare (`agridrone/cv/eval.py`, reutilizat la pasul 08)

```bash
agridrone eval --pred data/work/water_s42/mask.cog.tif --truth data/synthetic/water_s42/truth_mask.cog.tif
```

- Raportează IoU per clasă, precizie, recall, eroarea relativă de arie pentru `water` și matricea de confuzie.
- Scrie `eval.json` și un PNG cu suprapunerea erorilor: FP roșu, FN albastru.

### Benchmark

`agridrone bench water --seeds 1..20` generează 20 de scene, rulează analizorul, evaluează și raportează media și deviația. **Ăsta e testul de regresie** pentru orice modificare.

## Criterii de acceptanță

- [x] Pe benchmark-ul sintetic (20 de seed-uri), cu DSM: **IoU(water) = 0,9875 ± 0,0040**, eroare de arie 1,23% ± 0,40%.
- [x] Fără DSM (doar RGB): **IoU = 0,9887 ± 0,0030**, eroare de arie 1,12% ± 0,29% (ținta ≥ 0,60).
- [x] Umbrele sintetice nu sunt detectate ca apă în mai mult de 20% din aria lor (test pe masca `shadow_mask`).
- [ ] Rulează pe un ortomozaic real din 02B (DroneDeploy, care are apă și elevație). Rezultatul e evaluat vizual și, unde există etichete, cu IoU.
- [x] Timp: ~14 s pentru scena `water` (300 × 200 m, 5 cm) pe laptop.

## Prompt de start

```
Ești expert în computer vision și teledetecție. Implementezi pasul 07 din
docs/dev-plan/07-cv-water-baseline.md, respectând docs/dev-plan/00-contracts.md (interfața Analyzer §6, clase §5, metrici §7).
Folosește doar numpy/opencv/scikit-image și agridrone.geo.
1) Propune pipeline-ul și pragurile implicite, explicând de ce.
2) Implementează analizorul + `agridrone/cv/eval.py` + CLI.
3) Rulează benchmark-ul pe 20 de seed-uri și raportează metricile. Iterează până la criteriile de acceptanță,
   dar NU supraantrena pe sintetic: orice prag nou trebuie să aibă o justificare fizică.
```

## Capcane

- Dacă baseline-ul ajunge la IoU 0,99 pe sintetic, **datele sintetice sunt prea ușoare**. Se revine la pasul 02 și se adaugă variație.
- Reflexiile cerului fac apa luminoasă și albastră. Pragul doar pe „întunecat” nu e suficient, de aceea textura și prior-ul de teren sunt esențiale.
