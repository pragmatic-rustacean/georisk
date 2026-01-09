document.addEventListener('DOMContentLoaded', () => {
    
    // --- 1. Map Initialization ---
    // Centered roughly on Elgeyo Marakwet / West Pokot
    window.map = L.map('map', { zoomControl: false }).setView([0.5, 35.5], 10);
    L.control.zoom({ position: 'bottomright' }).addTo(map);

    const layers = {
        'street': L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png'),
        'satellite': L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'),
        'dark': L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png')
    };
    
    let currentBase = layers['satellite'];
    currentBase.addTo(map);
    let predictionLayer = null;

    // --- 2. Base Layer Switching ---
    document.querySelectorAll('input[name="basemap"]').forEach(radio => {
        radio.addEventListener('change', (e) => {
            map.removeLayer(currentBase);
            currentBase = layers[e.target.value];
            map.addLayer(currentBase);
            if(predictionLayer && document.getElementById('layer-prediction').checked) {
                predictionLayer.bringToFront();
            }
        });
    });

    // Toggle Prediction Overlay
    document.getElementById('layer-prediction').addEventListener('change', (e) => {
        if(!predictionLayer) return;
        if(e.target.checked) predictionLayer.addTo(map);
        else map.removeLayer(predictionLayer);
    });

    // --- 3. File Upload Handlers ---
    
    // Model Upload
    const modelInput = document.getElementById('file-model');
    modelInput.addEventListener('change', () => {
        if(modelInput.files.length) uploadFile(modelInput.files[0], 'model', 'status-model');
    });

    // Raster Upload (Multiple)
    const rasterInput = document.getElementById('file-rasters');
    rasterInput.addEventListener('change', () => {
        if(rasterInput.files.length) {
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
        .then(res => res.json())
        .then(data => {
            if(data.error) {
                statusEl.innerHTML = `<span style="color:red">Error</span>`;
                alert(data.error);
            } else {
                statusEl.innerHTML = `<span style="color:green"><i class="fas fa-check"></i> Loaded</span>`;
                if(type === 'model') console.log("Required features:", data.features_required);
            }
        })
        .catch(err => statusEl.innerHTML = "Upload failed");
    }

    // --- 4. Run Analysis ---
    const runBtn = document.getElementById('run-btn');
    let riskChart = null;

    runBtn.addEventListener('click', () => {
        runBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Processing ML...';
        runBtn.disabled = true;

        fetch('/run_analysis', { method: 'POST' })
        .then(res => res.json())
        .then(data => {
            runBtn.innerHTML = 'Run Prediction';
            runBtn.disabled = false;

            if(data.status === 'success') {
                // A. Update Map
                if(predictionLayer) map.removeLayer(predictionLayer);
                
                // data.bounds comes as [[lat_min, lon_min], [lat_max, lon_max]] or similar
                // Leaflet imageOverlay needs [ [lat_top, lon_left], [lat_bottom, lon_right] ] (NW, SE)
                predictionLayer = L.imageOverlay(data.image_url, data.bounds, { opacity: 0.7 });
                predictionLayer.addTo(map);
                map.fitBounds(data.bounds);
                
                // Enable controls
                document.getElementById('layer-prediction').disabled = false;
                document.getElementById('legend').style.display = 'block';

                // B. Update Stats
                updateStats(data.stats);
                
                alert("Analysis Complete!");
            } else {
                alert("Error: " + data.message);
            }
        })
        .catch(err => {
            console.error(err);
            runBtn.innerHTML = 'Run Prediction';
            runBtn.disabled = false;
            alert("Processing error. Check console.");
        });
    });

    // ... existing map code ...

function updateStats(stats) {
    const total = stats.very_low + stats.low + stats.moderate + stats.high + stats.very_high;
    if (total === 0) return;

    // Helper to calculate percent
    const pct = (val) => Math.round((val / total) * 100) + '%';

    // Update Text (Add these IDs to your HTML stat-boxes or adjust accordingly)
    // You might want to update index.html to have 5 stat boxes or just summarize
    // For now, let's update the chart
    
    const ctx = document.getElementById('riskChart').getContext('2d');
    if(riskChart) riskChart.destroy();

    riskChart = new Chart(ctx, {
        type: 'bar', // Bar chart is often better for 5 classes
        data: {
            labels: ['Very Low', 'Low', 'Moderate', 'High', 'Very High'],
            datasets: [{
                label: 'Pixel Count',
                data: [stats.very_low, stats.low, stats.moderate, stats.high, stats.very_high],
                backgroundColor: ['#006400', '#90EE90', '#FFFF00', '#FFA500', '#FF0000'],
                borderWidth: 1
            }]
        },
        options: {
            responsive: true,
            plugins: { legend: { display: false } },
            scales: { y: { beginAtZero: true } }
        }
    });
}});