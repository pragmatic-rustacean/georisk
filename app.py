import os
import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling as WarpResampling, transform_bounds
from flask import Flask, request, jsonify, render_template
from werkzeug.utils import secure_filename
import joblib
from matplotlib import colors
import matplotlib.pyplot as plt
from PIL import Image

app = Flask(__name__)

# --- Configuration ---
UPLOAD_FOLDER = 'uploads'
RESULTS_FOLDER = 'static/results'
ALLOWED_EXTENSIONS = {'csv', 'tif', 'tiff', 'pkl'}

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['RESULTS_FOLDER'] = RESULTS_FOLDER

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(RESULTS_FOLDER, exist_ok=True)

# Global State
app_state = {
    'model': None,
    'feature_names': [],
    'uploaded_rasters': {}
}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/upload', methods=['POST'])
def upload_file():
    if 'file' not in request.files: return jsonify({'error': 'No file part'}), 400
    file = request.files['file']
    file_type = request.form.get('type')
    
    if file and allowed_file(file.filename):
        filename = secure_filename(file.filename)
        save_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(save_path)
        
        if file_type == 'model':
            try:
                model_data = joblib.load(save_path)
                if isinstance(model_data, dict):
                    app_state['model'] = model_data.get('model')
                    app_state['feature_names'] = model_data.get('feature_names')
                else:
                    app_state['model'] = model_data
                return jsonify({'message': 'Model loaded', 'features': app_state['feature_names']})
            except Exception as e:
                return jsonify({'error': str(e)}), 500
        elif file_type == 'raster':
            app_state['uploaded_rasters'][filename] = save_path
            return jsonify({'message': f'{filename} uploaded'}), 200
            
    return jsonify({'error': 'Invalid file'}), 400

def get_matching_raster(feature_name):
    # Match 'slope_1' to 'slope_1.tif'
    for filename, path in app_state['uploaded_rasters'].items():
        name_no_ext = filename.rsplit('.', 1)[0]
        if name_no_ext.lower() == feature_name.lower():
            return path
    # Fallback: fuzzy match
    for filename, path in app_state['uploaded_rasters'].items():
        if feature_name.lower() in filename.lower():
            return path
    return None

@app.route('/run_analysis', methods=['POST'])
def run_analysis():
    if not app_state['model']:
        return jsonify({'status': 'error', 'message': 'Model not loaded.'}), 400

    required_features = app_state['feature_names']
    if not required_features: # Fallback if model pkl didn't have names
        required_features = [
            "profile", "plan", "curvature", "twi", "elevation", "slope_1", 
            "aspect", "lithology", "dist_to_ro", "dist_to_ri", "silt", 
            "sand", "clay", "ndvi", "landcover", "Rainfall"
        ]

    raster_paths = []
    missing = []
    
    for feat in required_features:
        path = get_matching_raster(feat)
        if path: raster_paths.append(path)
        else: missing.append(feat)
    
    if missing:
        return jsonify({'status': 'error', 'message': f'Missing rasters: {", ".join(missing)}'}), 400

    try:
        # 1. Define Master Grid (Use the first raster)
        with rasterio.open(raster_paths[0]) as src:
            master_meta = src.profile.copy()
            master_transform = src.transform
            master_crs = src.crs
            master_width = src.width
            master_height = src.height
            
            # --- CRITICAL FIX: Transform Bounds to Lat/Lon (WGS84) ---
            # Leaflet only understands EPSG:4326. Even if your map is UTM, we need WGS84 bounds.
            wgs84_bounds = transform_bounds(src.crs, 'EPSG:4326', *src.bounds)
            # wgs84_bounds = (min_lon, min_lat, max_lon, max_lat)

        # 2. Stack Rasters
        stack = []
        for path in raster_paths:
            with rasterio.open(path) as src:
                destination = np.zeros((master_height, master_width), dtype=np.float32)
                reproject(
                    source=rasterio.band(src, 1),
                    destination=destination,
                    src_transform=src.transform,
                    src_crs=src.crs,
                    dst_transform=master_transform,
                    dst_crs=master_crs,
                    resampling=WarpResampling.nearest
                )
                
                # Nodata Handling
                if src.nodata is not None:
                    destination[np.isclose(destination, src.nodata)] = np.nan
                with np.errstate(invalid='ignore'):
                     destination[np.abs(destination) > 1e10] = np.nan
                
                stack.append(destination)

        feature_stack = np.array(stack)
        
        # 3. Predict
        n_features, rows, cols = feature_stack.shape
        flat_features = feature_stack.reshape(n_features, -1).T
        flat_features = np.nan_to_num(flat_features, nan=0.0)

        prediction_probs = app_state['model'].predict_proba(flat_features)[:, 1]
        prediction_grid = prediction_probs.reshape(rows, cols)

        # 4. Generate Classified Map (5 Classes)
        # 0.0-0.2 (Very Low), 0.2-0.4 (Low), 0.4-0.6 (Mod), 0.6-0.8 (High), 0.8-1.0 (Very High)
        
        # Define Color Ramp: DarkGreen -> LightGreen -> Yellow -> Orange -> Red
        colors_list = ['#006400', '#90EE90', '#FFFF00', '#FFA500', '#FF0000']
        cmap = colors.ListedColormap(colors_list)
        bounds = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
        norm = colors.BoundaryNorm(bounds, cmap.N)

        # Apply colormap
        # We need to use matplotlib to map values to RGBA
        colored_data = cmap(norm(prediction_grid)) # Returns (rows, cols, 4) float array
        
        # 5. Masking
        # Use valid data mask (e.g. from elevation layer)
        valid_mask = ~np.isnan(feature_stack[4])
        colored_data[~valid_mask, 3] = 0.0 # Set Alpha to 0 (Transparent)

        # Convert to 0-255 uint8
        img_data = (colored_data * 255).astype(np.uint8)
        
        result_filename = 'prediction_classified.png'
        result_path = os.path.join(app.config['RESULTS_FOLDER'], result_filename)
        Image.fromarray(img_data).save(result_path)

        # 6. Calculate Stats based on classes
        valid_probs = prediction_grid[valid_mask]
        stats = {
            'very_low': int(np.sum(valid_probs < 0.2)),
            'low': int(np.sum((valid_probs >= 0.2) & (valid_probs < 0.4))),
            'moderate': int(np.sum((valid_probs >= 0.4) & (valid_probs < 0.6))),
            'high': int(np.sum((valid_probs >= 0.6) & (valid_probs < 0.8))),
            'very_high': int(np.sum(valid_probs >= 0.8))
        }

        # Leaflet Bounds: [[lat_min, lon_min], [lat_max, lon_max]] 
        # CAREFUL: imageOverlay uses [ [lat_top, lon_left], [lat_bottom, lon_right] ]
        # wgs84_bounds is (min_lon, min_lat, max_lon, max_lat)
        leaflet_bounds = [[wgs84_bounds[3], wgs84_bounds[0]], [wgs84_bounds[1], wgs84_bounds[2]]]

        return jsonify({
            'status': 'success',
            'image_url': f'/static/results/{result_filename}?t={os.urandom(4).hex()}',
            'bounds': leaflet_bounds,
            'stats': stats
        })

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'status': 'error', 'message': str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)