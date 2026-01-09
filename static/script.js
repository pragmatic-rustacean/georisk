document.addEventListener('DOMContentLoaded', () => {

  // --- Map Init ---
  window.map = L.map('map', { zoomControl: false }).setView([0.5, 35.5], 10);
  L.control.zoom({ position: 'bottomright' }).addTo(map);

  const layers = {
    'street': L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png'),
    'satellite': L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'),
    'dark': L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png')
  };

  let currentBase = layers['satellite'];
  currentBase.addTo(map);

  // Store references to our temporal layers
  const temporalLayers = {};
  let allResultData = null; // Store stats for all years

  // --- Load GeoJSON Points Overlay ---
  let pointsLayer = null;
  fetch('/static/points/points.geojson')
    .then(response => response.json())
    .then(data => {
      // Style for the points
      const pointStyle = {
        radius: 4,
        fillColor: "#DC143C",
        color: "#000",
        weight: 1,
        opacity: 1,
        fillOpacity: 0.8
      };

      pointsLayer = L.geoJSON(data, {
        pointToLayer: function (feature, latlng) {
          return L.circleMarker(latlng, pointStyle);
        },
        onEachFeature: function (feature, layer) {
          if (feature.properties) {
            // Add popup with properties if available
            const props = feature.properties;
            let popupContent = `<b>Point</b><br>`;
            for (const key in props) {
              popupContent += `${key}: ${props[key]}<br>`;
            }
            layer.bindPopup(popupContent);
          }
        }
      });

      // Add a control to toggle the points layer
      const pointsControl = L.control({ position: 'topright' });
      pointsControl.onAdd = function (map) {
        const div = L.DomUtil.create('div', 'leaflet-control leaflet-bar');
        div.innerHTML = `
                    <a href="#" title="Toggle Points" style="padding: 6px 10px; display: block;">
                        <i class="fas fa-map-marker-alt"></i>
                    </a>
                `;

        div.onclick = function (e) {
          e.preventDefault();
          if (map.hasLayer(pointsLayer)) {
            map.removeLayer(pointsLayer);
            div.style.backgroundColor = '';
          } else {
            pointsLayer.addTo(map);
            div.style.backgroundColor = '#3388ff';
          }
        };

        // Add points layer by default
        pointsLayer.addTo(map);
        div.style.backgroundColor = '#3388ff';

        return div;
      };
      pointsControl.addTo(map);
    })
    .catch(error => {
      console.error('Error loading GeoJSON points:', error);
    });

  // --- Base Layer Switcher ---
  document.querySelectorAll('input[name="basemap"]').forEach(radio => {
    radio.addEventListener('change', (e) => {
      map.removeLayer(currentBase);
      currentBase = layers[e.target.value];
      map.addLayer(currentBase);
      // Re-add active temporal layers on top
      Object.values(temporalLayers).forEach(layer => {
        if (map.hasLayer(layer)) layer.bringToFront();
      });
      // Ensure points layer stays on top if it exists
      if (pointsLayer && map.hasLayer(pointsLayer)) {
        pointsLayer.bringToFront();
      }
    });
  });

  // --- File Uploads ---
  const modelInput = document.getElementById('file-model');
  modelInput.addEventListener('change', () => {
    if (modelInput.files.length) uploadFile(modelInput.files[0], 'model', 'status-model');
  });

  const rasterInput = document.getElementById('file-rasters');
  rasterInput.addEventListener('change', () => {
    if (rasterInput.files.length) {
      Array.from(rasterInput.files).forEach(file => {
        uploadFile(file, 'raster', 'status-raster');
      });
      document.getElementById('status-raster').innerText = `${rasterInput.files.length} files queued.`;
    }
  });

  function uploadFile(file, type, statusId) {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('type', type);
    const statusEl = document.getElementById(statusId);
    statusEl.innerHTML = `<i class="fas fa-spinner fa-spin"></i> Uploading...`;
    fetch('/upload', { method: 'POST', body: formData })
      .then(r => r.json()).then(d => {
        statusEl.innerHTML = d.error ? `<span style="color:red">Error</span>` : `<span style="color:green"><i class="fas fa-check"></i> Loaded</span>`;
      });
  }

  // --- Run Analysis ---
  const runBtn = document.getElementById('run-btn');
  const layerContainer = document.getElementById('temporal-layers');
  const statsSelect = document.getElementById('stats-year-select');

  runBtn.addEventListener('click', () => {
    runBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Running (1995-2025)...';
    runBtn.disabled = true;

    fetch('/run_analysis', { method: 'POST' })
      .then(res => res.json())
      .then(data => {
        runBtn.innerHTML = 'Run Spatio-Temporal Analysis';
        runBtn.disabled = false;

        if (data.status === 'success') {
          allResultData = data.data; // Store global data
          const bounds = data.bounds;

          // Clear UI
          layerContainer.innerHTML = '';
          statsSelect.innerHTML = '';
          Object.values(temporalLayers).forEach(l => map.removeLayer(l));

          // Process Each Year
          const years = ['1995', '2005', '2015', '2025'];

          years.forEach((year, index) => {
            const yearData = allResultData[year];
            if (!yearData) return;

            // 1. Create Map Layer
            const layer = L.imageOverlay(yearData.image_url, bounds, { opacity: 0.8 });
            temporalLayers[year] = layer;

            // 2. Add Toggle to Layer Control
            const div = document.createElement('div');
            div.innerHTML = `
                        <label class="checkbox-label" style="margin-bottom:5px;">
                            <input type="radio" name="active_layer" value="${year}" ${index === 3 ? 'checked' : ''}> 
                            Prediction ${year}
                        </label>
                    `;
            layerContainer.appendChild(div);

            // Add Listener to this radio
            div.querySelector('input').addEventListener('change', (e) => {
              // Remove all other layers
              Object.values(temporalLayers).forEach(l => map.removeLayer(l));
              // Add selected
              temporalLayers[e.target.value].addTo(map);
            });

            // 3. Populate Stats Dropdown
            const opt = document.createElement('option');
            opt.value = year;
            opt.innerText = year;
            if (index === 3) opt.selected = true; // Select latest by default
            statsSelect.appendChild(opt);
          });

          // Default state: Show 2025 Map and Stats
          temporalLayers['2025'].addTo(map);
          map.fitBounds(bounds);
          updateStatsView('2025');

          statsSelect.disabled = false;
          document.getElementById('legend').style.display = 'block';

          alert("Analysis Complete for all years!");
        } else {
          alert("Error: " + data.message);
        }
      })
      .catch(err => {
        console.error(err);
        runBtn.innerHTML = 'Run Spatio-Temporal Analysis';
        runBtn.disabled = false;
      });
  });

  // --- Stats Logic ---
  let riskChart = null;

  statsSelect.addEventListener('change', (e) => {
    updateStatsView(e.target.value);
  });

  function updateStatsView(year) {
    if (!allResultData || !allResultData[year]) return;
    const stats = allResultData[year].stats;

    const total = stats.very_low + stats.low + stats.moderate + stats.high + stats.very_high;
    if (total === 0) return;

    // Calc Percentages - TRUNCATED (not rounded)
    const p = {
      vlow: Math.floor((stats.very_low / total) * 100),  // Changed Math.round to Math.floor
      low: Math.floor((stats.low / total) * 100),        // Changed Math.round to Math.floor
      mod: Math.floor((stats.moderate / total) * 100),   // Changed Math.round to Math.floor
      high: Math.floor((stats.high / total) * 100),      // Changed Math.round to Math.floor
      vhigh: Math.floor((stats.very_high / total) * 100) // Changed Math.round to Math.floor
    };

    // Update DOM
    document.getElementById('val-vlow').innerText = p.vlow + "%";
    document.getElementById('val-low').innerText = p.low + "%";
    document.getElementById('val-mod').innerText = p.mod + "%";
    document.getElementById('val-high').innerText = p.high + "%";
    document.getElementById('val-vhigh').innerText = p.vhigh + "%";

    // Update Chart
    const ctx = document.getElementById('riskChart').getContext('2d');
    if (riskChart) riskChart.destroy();

    riskChart = new Chart(ctx, {
      type: 'bar',
      data: {
        labels: ['Very Low', 'Low', 'Moderate', 'High', 'Very High'],
        datasets: [{
          label: `Pixel Count (${year})`,
          data: [stats.very_low, stats.low, stats.moderate, stats.high, stats.very_high],
          backgroundColor: ['#006400', '#90EE90', '#FFFF00', '#FFA500', '#FF0000']
        }]
      },
      options: {
        responsive: true,
        plugins: { legend: { display: false } },
        scales: { y: { beginAtZero: true } }
      }
    });
  }
});