/* ==========================================================================
 * Rekrutacja PK — wektorowe mapy offline (Canvas 2D) dla zakładki Akademiki
 * Renderuje w przeglądarce interaktywny plan Osiedla Studenckiego w Czyżynach
 * oraz mapę zasięgu odległości od kampusu przy ul. Warszawskiej (Kraków / Polska).
 * Korzysta wyłącznie z lokalnych plików JSON w /assets/maps/, dzięki czemu działa
 * bez zewnętrznych serwerów kafelków mapowych i bez przekazywania danych poza uczelnię.
 * ========================================================================== */
(function () {
  const ESTATE_CENTER = [50.08565, 19.99696];
  const EARTH_RADIUS_KM = 6371.0088;
  const LOCAL_LAYERS = ['green', 'parking', 'building', 'path', 'street', 'major'];
  const LOCAL_STREETS = {
    'Stanisława Skarżyńskiego': 'ul. Skarżyńskiego',
    'Izydora Stella-Sawickiego': 'ul. Stella-Sawickiego',
    'Aleja Generała Tadeusza Bora-Komorowskiego': 'al. Bora-Komorowskiego',
    'Romana Florera': 'ul. Florera'
  };
  const NEIGHBOURHOODS = [
    ['Krowodrza', 50.0808, 19.9185], ['Stare Miasto', 50.0606, 19.9331],
    ['Grzegórzki', 50.0628, 19.9693], ['Kazimierz', 50.0515, 19.9448],
    ['Czyżyny', 50.0779, 20.0050], ['Dębniki', 50.0480, 19.9241]
  ];
  const REGIONAL_CITIES = [
    ['Skawina', 49.9768, 19.8281], ['Wieliczka', 49.9871, 20.0649], ['Niepołomice', 50.0359, 20.2180],
    ['Bochnia', 49.9696, 20.4291], ['Myślenice', 49.8335, 19.9385], ['Olkusz', 50.2790, 19.5652],
    ['Chrzanów', 50.1398, 19.4046], ['Wadowice', 49.8835, 19.4936], ['Oświęcim', 50.0392, 19.2230],
    ['Katowice', 50.2599, 19.0216], ['Tarnów', 50.0121, 20.9858], ['Kielce', 50.8661, 20.6255],
    ['Nowy Sącz', 49.6239, 20.6971], ['Zakopane', 49.2992, 19.9507], ['Rzeszów', 50.0374, 22.0047],
    ['Warszawa', 52.2297, 21.0122], ['Wrocław', 51.1079, 17.0385], ['Łódź', 51.7592, 19.4560]
  ];

  // Pamięć podręczna lokalnych warstw mapy (GeoJSON/JSON) ładowanych jednorazowo na sesję strony
  const cache = {};
  // Pobiera i buforuje plik JSON z geometrią wybranej warstwy mapy z katalogu /assets/maps/
  function loadMap(file) {
    if (!cache[file]) {
      cache[file] = fetch('/assets/maps/' + file)
        .then((response) => {
          if (!response.ok) throw new Error('Nie udało się wczytać warstwy mapy.');
          return response.json();
        })
        .catch((error) => {
          delete cache[file];
          throw error;
        });
    }
    return cache[file];
  }

  // Dopasowuje rozdzielczość płótna Canvas do gęstości pikseli ekranu (HiDPI / Retina), aby linie i napisy były ostre
  function setupHiDPI(canvas) {
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(300, Math.round(rect.width));
    const h = Math.max(260, Math.round(rect.height));
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  // Rysuje w lewym dolnym rogu podziałkę liniową odpowiadającą aktualnej skali mapy (w metrach lub kilometrach)
  function drawScaleBar(ctx, w, h, scale, km) {
    const px = km * scale;
    const x = 14, y = h - 18;
    ctx.fillStyle = 'rgba(255,255,255,0.88)';
    ctx.fillRect(x - 6, y - 16, Math.max(66, px + 14), 24);
    ctx.strokeStyle = '#062B55';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(x, y); ctx.lineTo(x + px, y);
    ctx.moveTo(x, y - 4); ctx.lineTo(x, y + 2);
    ctx.moveTo(x + px, y - 4); ctx.lineTo(x + px, y + 2);
    ctx.stroke();
    ctx.fillStyle = '#062B55';
    ctx.font = '600 10px "Segoe UI", sans-serif';
    ctx.textAlign = 'left';
    const text = km < 1 ? `${Math.round(km * 1000)} m` : `${km} km`;
    ctx.fillText(text, x, y - 6);
  }

  // Sprawdza metodą przecięć promienia (ray-casting), czy punkt leży wewnątrz wielokąta (np. obrysu budynku akademika)
  function pointInPolygon(x, y, pts) {
    let inside = false;
    for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
      const xi = pts[i][0], yi = pts[i][1], xj = pts[j][0], yj = pts[j][1];
      if (((yi > y) !== (yj > y)) && (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi)) {
        inside = !inside;
      }
    }
    return inside;
  }

  // Inicjalizuje interaktywną mapę Osiedla Studenckiego w Czyżynach; pozwala klikać akademiki i zwraca uchwyt highlight()
  window.initCzyzynyMap = async function (canvas, dorms, initialCode, onSelect) {
    const features = await loadMap('czyzyny-osm.json');
    let active = initialCode || '';
    let markers = [];

    // Przerysowuje warstwy osiedla (zieleń, budynki, ulice), etykiety akademików, różę wiatrów i skalę
    function draw() {
      const { ctx, w, h } = setupHiDPI(canvas);
      ctx.fillStyle = '#F1EFE7';
      ctx.fillRect(0, 0, w, h);

      const scale = Math.min((h - 18) / 0.28, Math.max(w / 0.57, h / 0.43));
      const lonFactor = 111.195 * Math.cos(ESTATE_CENTER[0] * Math.PI / 180);
      const project = (lat, lon) => [
        w / 2 + (lon - ESTATE_CENTER[1]) * lonFactor * scale,
        h / 2 - (lat - ESTATE_CENTER[0]) * 111.195 * scale
      ];

      const selectedDorm = dorms.find(d => d.code === active);
      const selectedPt = selectedDorm ? project(selectedDorm.latitude, selectedDorm.longitude) : null;
      const streetLabels = {};

      for (const layer of LOCAL_LAYERS) {
        for (const [kind, name, coords] of features) {
          if (kind !== layer) continue;
          const pts = coords.map(([lat, lon]) => project(lat, lon));
          ctx.beginPath();
          pts.forEach(([x, y], idx) => idx === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y));

          if (kind === 'green' || kind === 'parking' || kind === 'building') {
            ctx.closePath();
            const chosen = kind === 'building' && selectedPt && pointInPolygon(selectedPt[0], selectedPt[1], pts);
            const palette = {
              green: ['#D5E5CA', '#BCDBAD'],
              parking: ['#E6E6E3', '#D3D5CF'],
              building: ['#D6C8BE', '#AB9C91']
            };
            const [fill, edge] = chosen ? ['#8BCEB8', '#147D69'] : palette[kind];
            ctx.fillStyle = fill;
            ctx.fill();
            ctx.strokeStyle = edge;
            ctx.lineWidth = chosen ? 2 : 0.7;
            ctx.stroke();
          } else if (kind === 'path') {
            ctx.setLineDash([4, 4]);
            ctx.strokeStyle = '#B9C3B6';
            ctx.lineWidth = 1.4;
            ctx.stroke();
            ctx.setLineDash([]);
          } else {
            const strokeW = kind === 'major' ? 8 : 5;
            ctx.lineCap = 'round';
            ctx.lineJoin = 'round';
            ctx.strokeStyle = '#D5CABA';
            ctx.lineWidth = strokeW;
            ctx.stroke();
            ctx.strokeStyle = '#FFFEF9';
            ctx.lineWidth = strokeW - 2;
            ctx.stroke();
            if (name && LOCAL_STREETS[name]) {
              for (let i = 0; i < pts.length - 1; i++) {
                const mx = (pts[i][0] + pts[i + 1][0]) / 2;
                const my = (pts[i][1] + pts[i + 1][1]) / 2;
                if (mx > 52 && mx < w - 52 && my > 20 && my < h - 28) {
                  const len = Math.abs(pts[i + 1][0] - pts[i][0]) + Math.abs(pts[i + 1][1] - pts[i][1]);
                  if (!streetLabels[name] || len > streetLabels[name].len) {
                    streetLabels[name] = { len, x: mx, y: my };
                  }
                }
              }
            }
          }
        }
      }

      ctx.font = '11px "Segoe UI", sans-serif';
      ctx.fillStyle = '#575D56';
      ctx.textAlign = 'center';
      Object.entries(streetLabels).forEach(([name, pos]) => {
        ctx.fillText(LOCAL_STREETS[name], pos.x, pos.y);
      });

      markers = [];
      for (const dorm of dorms) {
        const [x, y] = project(dorm.latitude, dorm.longitude);
        const isSel = dorm.code === active;
        const text = `${dorm.code} · ${dorm.name}`;
        ctx.font = '700 11px "Segoe UI", sans-serif';
        const pillW = ctx.measureText(text).width + 18;
        const pillH = 22;
        const pillX = x + 10;
        const pillY = y - pillH / 2;
        markers.push({ code: dorm.code, x, y, box: [x - 10, y - 13, pillX + pillW, y + 13] });

        // Etykieta z nazwą akademika (odwzorowanie natywnego widżetu Qt CampusMap)
        ctx.beginPath();
        ctx.roundRect(pillX, pillY, pillW, pillH, 6);
        ctx.fillStyle = isSel ? '#E5F5F0' : 'rgba(255,255,255,0.95)';
        ctx.fill();
        ctx.strokeStyle = isSel ? '#147D69' : '#CBD6E2';
        ctx.lineWidth = isSel ? 1.6 : 1;
        ctx.stroke();

        ctx.fillStyle = isSel ? '#147D69' : '#003571';
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(text, pillX + 9, y + 0.5);

        // Punkt lokalizacji (pinezka)
        ctx.beginPath();
        ctx.arc(x, y, isSel ? 7 : 5.5, 0, Math.PI * 2);
        ctx.fillStyle = isSel ? '#147D69' : '#003571';
        ctx.fill();
        ctx.strokeStyle = '#FFFFFF';
        ctx.lineWidth = 2.2;
        ctx.stroke();
      }
      ctx.textBaseline = 'alphabetic';

      // Znacznik kierunku północnego (prawy górny róg, spójny z aplikacją Qt)
      ctx.beginPath();
      ctx.roundRect(w - 42, 10, 32, 22, 6);
      ctx.fillStyle = 'rgba(255,255,255,0.92)';
      ctx.fill();
      ctx.strokeStyle = '#D5DEE8';
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.fillStyle = '#062B55';
      ctx.font = '700 10.5px "Segoe UI", sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('N ↑', w - 26, 25);

      drawScaleBar(ctx, w, h, scale, 0.05);
    }

    canvas.style.cursor = 'pointer';
    canvas.addEventListener('click', (ev) => {
      const rect = canvas.getBoundingClientRect();
      const x = ev.clientX - rect.left;
      const y = ev.clientY - rect.top;
      const hit = markers.find(m =>
        Math.hypot(m.x - x, m.y - y) <= 18 ||
        (x >= m.box[0] && x <= m.box[2] && y >= m.box[1] && y <= m.box[3])
      );
      if (hit) {
        active = hit.code;
        draw();
        if (onSelect) onSelect(hit.code);
      }
    });

    const ro = new ResizeObserver(draw);
    ro.observe(canvas);
    draw();

    return {
      highlight(code) { active = code || ''; draw(); }
    };
  };

  // Inicjalizuje mapę przeglądową (projekcja azymutalna równoodległościowa) pokazującą okrąg progu odległości od kampusu PK
  window.initOverviewMap = function (canvas, campus, radiusKm) {
    const radius = radiusKm !== null && radiusKm !== undefined ? Number(radiusKm) : null;
    let revision = 0;

    // Dobiera szczegółowość warstw (Kraków / region / Polska) do wyliczonej skali i rysuje mapę z okręgiem odległości
    async function draw() {
      const current = ++revision;
      const { ctx, w, h } = setupHiDPI(canvas);
      const scale = Math.min(w, h) * 0.33 / Math.max(radius !== null ? radius : 3.3, 0.28);
      const [cityRows, regionRows, countryRows] = await Promise.all([
        scale >= 7 ? loadMap('krakow-osm.json') : [],
        scale < 28 ? loadMap('region-natural-earth.json') : [],
        scale < 9 ? loadMap('granice-natural-earth.json') : []
      ]);
      // Jeśli w trakcie wczytywania pojawiło się nowsze przerysowanie (np. zmiana rozmiaru okna), porzucamy starszy wynik
      if (current !== revision) return;
      const lat0 = campus[0] * Math.PI / 180;
      const lon0 = campus[1] * Math.PI / 180;
      const sin0 = Math.sin(lat0), cos0 = Math.cos(lat0);

      function project(lat, lon) {
        const la = lat * Math.PI / 180;
        const dl = lon * Math.PI / 180 - lon0;
        const sinL = Math.sin(la), cosL = Math.cos(la);
        const x = cosL * Math.sin(dl);
        const y = cos0 * sinL - sin0 * cosL * Math.cos(dl);
        const radial = Math.hypot(x, y);
        if (radial < 1e-12) return [w / 2, h / 2];
        const z = sin0 * sinL + cos0 * cosL * Math.cos(dl);
        const f = scale * EARTH_RADIUS_KM * Math.atan2(radial, z) / radial;
        return [w / 2 + x * f, h / 2 - y * f];
      }

      ctx.fillStyle = '#F1F1E9';
      ctx.fillRect(0, 0, w, h);

      function drawLayer(rows, kindFilter, style, closed) {
        ctx.beginPath();
        for (const [kind, coords] of rows) {
          if (kind !== kindFilter) continue;
          coords.forEach(([lat, lon], idx) => {
            const [x, y] = project(lat, lon);
            if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
          });
          if (closed) ctx.closePath();
        }
        if (style.fill) { ctx.fillStyle = style.fill; ctx.fill(); }
        if (style.stroke) {
          ctx.strokeStyle = style.stroke;
          ctx.lineWidth = style.width || 1;
          ctx.lineCap = 'round';
          ctx.lineJoin = 'round';
          ctx.stroke();
        }
      }

      if (scale < 9) {
        for (const [code, coords] of countryRows) {
          ctx.beginPath();
          coords.forEach(([lat, lon], idx) => {
            const [x, y] = project(lat, lon);
            if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
          });
          ctx.closePath();
          ctx.fillStyle = code === 'POL' ? '#F1F1E9' : '#E6EBE2';
          ctx.fill();
          ctx.strokeStyle = '#BCCBC1';
          ctx.lineWidth = 0.85;
          ctx.stroke();
        }
      }
      if (scale < 28) {
        drawLayer(regionRows, 'road', { stroke: '#D2D5CC', width: 1.0 }, false);
        drawLayer(regionRows, 'river', { stroke: '#AFCEDB', width: 1.2 }, false);
      }
      if (scale >= 7) {
        drawLayer(cityRows, 'park', { fill: '#DBEAD6' }, true);
        drawLayer(cityRows, 'water', { fill: '#B7D7E6' }, true);
        drawLayer(cityRows, 'river', { stroke: '#B7D7E6', width: Math.max(2.2, Math.min(10, scale * 0.09)) }, false);
        if (scale >= 43) {
          drawLayer(cityRows, 'street', { stroke: '#FCFCF8', width: 1.35 }, false);
        }
      }

      // Nazwy dzielnic Krakowa lub miast regionu w zależności od skali mapy
      const labels = scale >= 14 ? NEIGHBOURHOODS : REGIONAL_CITIES;
      ctx.font = '600 10.5px "Segoe UI", sans-serif';
      ctx.fillStyle = '#53667E';
      ctx.textAlign = 'center';
      for (const [name, lat, lon] of labels) {
        const [x, y] = project(lat, lon);
        if (x > 26 && x < w - 26 && y > 18 && y < h - 22) {
          ctx.fillText(name, x, y);
        }
      }

      // Okrąg progu odległości kwalifikującej do akademika
      if (radius !== null) {
        const rPx = radius * scale;
        ctx.beginPath();
        ctx.arc(w / 2, h / 2, rPx, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(20, 125, 105, 0.14)';
        ctx.fill();
        ctx.strokeStyle = '#147D69';
        ctx.lineWidth = 2;
        ctx.setLineDash([6, 4]);
        ctx.stroke();
        ctx.setLineDash([]);
      }

      // Pinezka centralna kampusu przy ul. Warszawskiej
      ctx.beginPath();
      ctx.arc(w / 2, h / 2, 7, 0, Math.PI * 2);
      ctx.fillStyle = '#003571';
      ctx.fill();
      ctx.strokeStyle = '#FFFFFF';
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.fillStyle = '#062B55';
      ctx.font = '700 11px "Segoe UI", sans-serif';
      ctx.fillText('PK Warszawska', w / 2, h / 2 - 12);

      // Podziałka liniowa dobrana do bieżącej skali mapy
      const target = 76 / scale;
      const unit = Math.pow(10, Math.floor(Math.log10(target)));
      const niceKm = [1, 2, 5].reduce((best, s) => (unit * s <= target ? unit * s : best), unit);
      drawScaleBar(ctx, w, h, scale, niceKm);
    }

    const ro = new ResizeObserver(draw);
    ro.observe(canvas);
    draw();
  };
})();
