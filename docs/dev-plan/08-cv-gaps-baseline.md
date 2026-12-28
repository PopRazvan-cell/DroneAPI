# 08: CV B, golurile din cultură (baseline clasic)

| | |
|---|---|
| **Scop** | Unde nu s-a dezvoltat cultura și ce % din parcelă reprezintă |
| **Depinde de** | 02, 06 (și `cv/eval.py` din 07; dacă 07 nu e gata, se scrie aici și se mută) |
| **Model AI** | Implementare: **mare** · Review: **mare** |
| **Durată** | 4–6 zile |

> **Stare:** ✅ Implementat și benchmark-uit pe sintetic la 2026-12-28.
> Modulele `cv/gaps/vegetation.py`, `dense.py`, `rows.py`, `auto.py`, `analyzer.py`, comenzile
> `analyze gaps` și `bench gaps`, plus testele dedicate sunt disponibile. Pe 20 de seed-uri:
> `gaps_rows` are IoU=0,9275±0,0252, recall=0,9571±0,0113 și eroare `gap_pct` 2,15%;
> `gaps_dense` are IoU pe grila de 2 m=0,9802±0,0323 (IoU pixel 0,7091±0,0305).
> Modul `auto` alege corect `rows`/`dense` pe toate cele 20 de seed-uri pentru fiecare preset.
> Criteriile de acceptanță sunt bifate mai jos.

## Decizia pentru detecția rândurilor: FFT 2D, nu Hough pe skeleton

**Alegerea implementată: FFT 2D pe masca de vegetație + rafinare prin proiecție perpendiculară.**

- Rândurile de cultură sunt un semnal cvasi-periodic 2D pe toată parcela. FFT-ul agregă toate
  rândurile simultan, iar vârful dominant din banda de frecvențe utile (0,4–2,5 cicluri/m)
  dă direct **direcția normală** și **distanța dintre rânduri** (`1/|f|`). Nu depinde de
  existența unor linii continue: plantele izolate, golurile și buruienile doar reduc energia
  armonicii, fără să mute vârful.
- Hough pe skeleton ar cere întâi o skeletonizare fragile: la GSD 3 cm plantele mici
  (BBCH 12) au 2–4 pixeli, iar golurile rup liniile în zeci de segmente. Hough-ul ar fi
  dominat de blob-uri individuale, ar necesita praguri de edge/angle și ar fi mai scump
  (O(N·θ)); rafinarea ulterioară ar depinde de calitatea scheletului.
- FFT-ul se calculează pe masca decimată (factor 4), cu fereastră Hann; raportul
  `vârf / media benzii` dă o **încredere** clară pentru modul `auto` (rânduri: zeci de mii;
  cultură densă: sub câteva sute). După FFT, unghiul și pasul se rafinează prin maximizarea
  ascuțimii histogramei de proiecție perpendiculară (`±0,6°`, pas `0,05°`) și medianei
  distanțelor dintre maximele locale. Astfel se păstrează robustețea FFT-ului și se elimină
  eroarea de discretizare a frecvenței.

![Explicație vizuală: imagine cu rânduri, spectru FFT și proiecția perpendiculară](../diagrams/fft-rows-explained.png)

*Grafic didactic: imaginea cu rânduri la 70 cm (cu goluri și buruieni), spectrul FFT 2D cu vârful dominant și proiecția perpendiculară care arată vârfurile rândurilor.*

## Pipeline și praguri implicite

### Comune — `cv/gaps/vegetation.py`

1. Normalizare de lumină prin cromaticitate (`r/(r+g+b)`, `g/(r+g+b)`, `b/(r+g+b)`).
   Umbrele multiplicative păstrează cromatica, deci nu schimbă decizia.
2. Indice implicit `ExG = 2g_c - r_c - b_c` (opțional `ExG - ExR`); prag Otsu pe ExG,
   mărginit jos de `min_exg=0.18` (sau fix dacă `veg_method="fixed"`).
3. Cultură verde: `ExG >= prag` și dominanță verde `g_c - r_c >= 0.10`. Buruienile
   galben-verzui au ExG pozitiv dar dominanță verde mică; sunt scoase din masca de cultură
   și raportate separat (`weed`) când `ExG >= 0.15` și `-0.02 <= g_c - r_c < 0.08`.
   Prag `value >= 0.04` elimină zgomotul din umbre foarte închise.
4. Ieșire: masca binară de cultură, masca de buruieni, indicele continuu și pragul folosit;
   `veg_cover_pct` se calculează față de pixelii valizi ai parcelei.

### Modul `dense.py`

1. Decupare pe parcelă cu `geo.clip`; grilă pătrată `geo.make_grid(cell_m=2.0)`.
2. Se rasterizează ID-urile celulelor pe fereastra decupată; acoperirea celulei =
   pixeli de cultură / pixeli valizi.
3. O celulă e gol dacă `cover < 0.35` (prag absolut) **sau** `cover < 0.50 × mediana`
   acoperirii parcelei (prag relativ; mediana e robustă la golurile mari).
4. Poligoanele celulelor gol se unesc prin rasterizare; componentele sub `min_area_m2=1.0 m²`
   se elimină. Se produc masca cu stratul `gap` (cod 6) peste `soil`/`vegetation`/`weed`,
   detecțiile `gap`/`weed` și `debug/*.png`.

### Modul `rows.py`

1. `estimate_row_fft`: masca de vegetație este decimată (factor 4), se aplică fereastră Hann
   și FFT 2D. În banda `0.4–2.5 cicluri/m` se alege vârful maxim; frecvența se convertește
   în coordonate lume (semnul axei y din transform), dând unghiul rândurilor și pasul.
   Un vârf e considerat periodic dacă raportul `vârf/media benzii >= 1000` și pasul e în
   `0.25–2.0 m`; altfel se raportează încredere mică (`row_confidence`) și `auto` preferă
   `dense`.
2. Rafinare: unghiul se caută în `±0.6°` pentru a maximiza `sum(hist²)` a proiecției
   perpendiculare; pasul rafinat e mediana distanțelor dintre maximele locale plauzibile.
3. Centrele rândurilor: histograma proiecției pe normală (pas minim 5 cm), netezită,
   maxime locale la distanță minimă `0.6 × pas`.
4. Profil pe rând: pixelii de vegetație sunt proiectați în coordonate `(t, s)`; pentru fiecare
   centru se agregă o bandă de `± 10 cm` pe normală, cu rezoluție de 5 cm pe direcția rândului.
5. Goluri: run-uri fără vegetație interioare (nu la capetele parcelei) mai lungi de
   `min_gap_m=0.5 m`. Fiecare run devine un dreptunghi orientat, lățime `1.02 × pas`
   (pentru a uni rândurile adiacente), intersectat cu parcela; poligoanele se unesc cu
   `unary_union`. Banda nu conține buruienile galbene, deci acestea nu umplu golurile.
6. Statistici suplimentare: `rows_detected`, `row_angle_deg`, `row_spacing_m`,
   `row_confidence`.

### Modul `auto.py`

`choose_gap_mode` păstrează modurile explicite `rows`/`dense`; pentru `auto` rulează FFT-ul
și alege `rows` doar dacă vârful este clar periodic și pasul este plauzibil, altfel `dense`.
Decizia și încrederea sunt expuse în statistici (`selected_rows`, `row_confidence`).

### Corecturi în generatorul sintetic (pasul 02)

La validarea pasului 08 au fost găsite două erori în datele sintetice, corectate în
`mock/synthetic/texture.py`, fără schimbarea contractelor:

- `gaps_dense` folosea un prag de densitate prea mare (acoperire ~60%, sol ~40%), deși
  presetul descrie „cultură deasă, textură verde continuă”; golurile cerute de benchmark
  erau astfel ascunse în sol. Pragul a fost coborât la `0.05–0.12`, dând ~98% vegetație și
  goluri vizibile.
- `gaps_rows` desena dreptunghiurile golurilor într-o ordine „bow-tie” (poligon
  autointersectat), deci adevărul avea ~jumătate din aria geometrică a unui gol. Ordinea
  colțurilor a fost corectată (perimetru: stânga-jos, dreapta-jos, dreapta-sus, stânga-sus).

## Ce se construiește (`agridrone/cv/gaps/`)

### Comun: masca de vegetație (`vegetation.py`)

- Indice `ExG − ExR` (sau `ExG`) + prag Otsu (`params.veg_method`).
- Normalizare de lumină. Umbrele se tratează cu un prag adaptiv local.
- Ieșire: masca binară de vegetație și `veg_cover_pct`.

### Modul 1: culturi pe rânduri (`rows.py`), `params.mode = "rows"`

1. **Direcția rândurilor:** FFT 2D pe masca de vegetație (vârful dominant) sau Hough pe skeleton. Ieșiri: unghiul și distanța medie dintre rânduri (comparată cu `row_spacing_m` din `season_crop`, dacă există).
2. **Liniile rândurilor:** proiecție perpendiculară pe direcție, maxime locale → centrele rândurilor → linii (LineString UTM) tăiate pe parcelă.
3. **Profil pe rând:** se eșantionează masca într-o bandă de ± 10 cm în jurul fiecărei linii. Rezultatul e un semnal 1D de vegetație.
4. **Goluri:** segmente fără vegetație mai lungi de `min_gap_m` (implicit 0,5 m) → `gap` segments.
5. **Agregare:** segmentele vecine (pe rânduri adiacente, distanță < `merge_m`) se unesc în poligoane `gap` prin buffer + union.
6. **Buruieni:** vegetație în afara benzilor de rând → clasa `weed` + `weed_pct`.
7. **Opțional:** `plants_per_ha` din componentele conexe pe rânduri (aproximare).

### Modul 2: culturi dese (`dense.py`), `params.mode = "dense"`

1. Grila `geo.make_grid(cell_m=2)`.
2. Acoperirea per celulă = % pixeli de vegetație.
3. Celula e „gol” dacă `cover < abs_thr` sau `cover < rel_thr × mediana parcelei`.
4. Celulele gol adiacente → poligoane; se filtrează după `min_area_m2`.

### Mod automat

`params.mode = "auto"` alege `rows` dacă FFT-ul are un vârf clar (raport semnal/zgomot peste prag), altfel `dense`.

### Ieșiri

- Masca: `vegetation` / `soil` / `weed` + stratul `gap` (cod 6) peste.
- Poligoane `gap` și `weed`.
- Statistici: `gap_pct`, `gap_area_m2`, `gap_zones`, `gap_max_zone_m2`, `veg_cover_pct`, `weed_pct`, `rows_detected`.
- Atribute de corelare pe fiecare poligon (dacă există date): `overlaps_water_history`, `mean_depth_in_sink`, `distance_to_edge_m`.

### CLI și benchmark

```bash
agridrone analyze gaps --ortho ... --parcel ... --mode auto --out ...
agridrone bench gaps --preset gaps_rows --seeds 1..20 --jobs 4 --check
agridrone bench gaps --preset gaps_dense --seeds 1..20 --jobs 4 --check
# evaluare generică a măștii (implicit clasa 3=water; pentru goluri codul 6)
agridrone eval --pred .../mask.cog.tif --truth .../truth_mask_gap.cog.tif --class-code 6
```

`bench gaps` generează scenele, rulează analizorul în modul `auto`, rasterizează
`truth_gaps.geojson` pe grila predicției și raportează IoU, precizie, recall, eroarea relativă
`gap_pct` și (pentru `gaps_rows`) erorile de unghi/pas; pentru `gaps_dense` raportează și
IoU pe grila de 2 m. `--check` aplică pragurile din criteriile de acceptanță. Pentru
`gaps_rows` se verifică și că modul `auto` a ales `rows`, iar pentru `gaps_dense` că a ales
`dense`.

## Rezultate benchmark (20 seed-uri, `--jobs 4 --check`)

| Preset | Metrică | Medie ± deviație | Minim / maxim |
|---|---|---|---|
| `gaps_rows` | eroare unghi | 0,011° ± 0,008° | max 0,024° (țintă ≤ 1°) |
| `gaps_rows` | eroare relativă pas | ~0% (0,0000) | țintă ≤ 5% |
| `gaps_rows` | recall (toate golurile / >1 m) | 0,9571 ± 0,0113 / 0,9573 ± 0,0114 | min 0,9332 (țintă ≥ 0,85) |
| `gaps_rows` | eroare relativă `gap_pct` | 2,15% ± 2,33% | max 11,13% (țintă ≤ 15%) |
| `gaps_rows` | IoU / precizie | 0,9275 ± 0,0252 / 0,9678 ± 0,0244 | — |
| `gaps_rows` | mod `auto` corect | 20/20 | — |
| `gaps_dense` | IoU(gap) pe grila 2 m | 0,9802 ± 0,0323 | min 0,8889 (țintă ≥ 0,70) |
| `gaps_dense` | IoU(gap) pixel / precizie / recall | 0,7091 ± 0,0305 / 0,8407 ± 0,0345 / 0,8196 ± 0,0269 | — |
| `gaps_dense` | eroare relativă `gap_pct` | 4,98% ± 3,28% | max 10,98% |
| `gaps_dense` | mod `auto` corect | 20/20 | — |

## Criterii de acceptanță

- [x] `gaps_rows`: unghiul rândurilor e estimat cu ± 1°, iar distanța dintre rânduri cu ± 5%.
- [x] `gaps_rows`: recall ≥ 0,85 pe golurile adevărate de peste 1 m, eroarea `gap_pct` ≤ 15% relativ.
- [x] `gaps_dense`: IoU(gap) ≥ 0,70, comparat pe grilă.
- [x] Buruienile dintre rânduri nu „astupă” golurile (test dedicat: gol + buruiană în apropiere).
- [x] Modul `auto` alege corect pe ambele preseturi.

## Teste

- `tests/unit/cv/test_gaps.py`: separarea culturii de buruieni și invarianța la umbre,
  estimarea FFT (unghi/pas), detecția golurilor pe rânduri (recall și eroare de arie),
  testul dedicat cu buruieni în interiorul golului, detectarea pe cultură deasă (IoU) și
  decizia modului `auto`.
- `tests/unit/cv/test_eval.py`: evaluarea generică pe clasa `gap` (`--class-code 6`).
- Testele folosesc scene generate determinist în fixture-uri de sesiune și nu depind de
  date din `data/synthetic`.

## Prompt de start

```
Ești expert în computer vision pentru agricultură de precizie. Implementezi pasul 08 din
docs/dev-plan/08-cv-gaps-baseline.md, respectând docs/dev-plan/00-contracts.md.
Ordinea: vegetation.py → dense.py (mai simplu) → rows.py → auto.
Pentru fiecare modul: teste pe sintetic + benchmark. Propune întâi algoritmul pentru detecția rândurilor (FFT vs Hough) cu argumente.
```

## Capcane

- La GSD peste 3 cm, plantele mici (BBCH 12) au 2–4 pixeli. Detecția pe rânduri devine nesigură, așa că modulul trebuie să raporteze o încredere scăzută, nu rezultate false sigure.
- Rândurile curbe (la capătul parcelei) se exclud cu un buffer intern sau se tratează pe segmente.
