import os
import glob
import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling as WarpResampling, transform_bounds
from flask import Flask, request, jsonify, render_template
from werkzeug.utils import secure_filename
import joblib
from matplotlib import colors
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

# State
app_state = {
    'model': None,
    'feature_names': []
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
            return jsonify({'message': f'{filename} uploaded'}), 200
            
    return jsonify({'error': 'Invalid file'}), 400

# --- Spatio-Temporal File Matching ---
def get_matching_raster(feature_name, year):
    """
    Finds the best raster file.
    Priority 1: Temporal file (e.g., 'landcover_1995.tif' or 'landcover1995')
    Priority 2: Static file (e.g., 'elevation.tif' - used for all years)
    """
    all_files = glob.glob(os.path.join(app.config['UPLOAD_FOLDER'], '*'))
    
    # Clean feature name
    feat_clean = feature_name.lower().replace(' ', '')
    
    # 1. Search for TEMPORAL Match (Feature + Year)
    target_temporal = f"{feat_clean}_{year}"
    target_temporal_simple = f"{feat_clean}{year}"
    
    for filepath in all_files:
        fname = os.path.basename(filepath).lower()
        if target_temporal in fname or target_temporal_simple in fname:
            return filepath

    # 2. Search for STATIC Match (Feature only)
    # Only if temporal match failed.
    for filepath in all_files:
        fname = os.path.basename(filepath).lower()
        # Ensure we don't accidentally grab a file meant for another year 
        # (e.g. looking for 'landcover' but grabbing 'landcover_2025' when we want generic)
        # However, for simplicity, if specific year failed, we assume the base name is the static one.
        if feat_clean in fname:
             # Check if this file has a year in it that ISN'T the current year (avoid mixing years)
             # If filename has '1995', '2005', etc and it doesn't match our current year loop, skip it.
             years = ['1995', '2005', '2015', '2025']
             if any(y in fname and y != str(year) for y in years):
                 continue
             return filepath
            
    return None

@app.route('/run_analysis', methods=['POST'])
def run_analysis():
    if not app_state['model']:
        return jsonify({'status': 'error', 'message': 'Model not loaded.'}), 400

    required_features = app_state['feature_names']
    if not required_features:
        required_features = [
            "profile", "plan", "curvature", "twi", "elevation", "slope_1", 
            "aspect", "lithology", "dist_to_ro", "dist_to_ri", "silt", 
            "sand", "clay", "ndvi", "landcover", "Rainfall"
        ]

    years_to_process = ['1995', '2005', '2015', '2025']
    results = {}
    master_bounds_leaflet = None

    try:
        # --- LOOP THROUGH YEARS ---
        for year in years_to_process:
            print(f"Processing Year: {year}")
            
            raster_paths = []
            missing = []
            
            for feat in required_features:
                path = get_matching_raster(feat, year)
                if path:
                    raster_paths.append(path)
                else:
                    missing.append(f"{feat} ({year})")
            
            # If we miss files for a year, strictly we fail, or we could skip. 
            # For robustness, let's fail to warn user.
            if missing:
                return jsonify({'status': 'error', 'message': f'Missing rasters: {", ".join(missing)}'}), 400

            # 1. Define Master Grid (Use first raster of this year batch)
            with rasterio.open(raster_paths[0]) as src:
                master_meta = src.profile.copy()
                master_transform = src.transform
                master_crs = src.crs
                master_width = src.width
                master_height = src.height
                # Get bounds once (assuming all years cover same area)
                if master_bounds_leaflet is None:
                    wgs84_bounds = transform_bounds(src.crs, 'EPSG:4326', *src.bounds)
                    master_bounds_leaflet = [[wgs84_bounds[3], wgs84_bounds[0]], [wgs84_bounds[1], wgs84_bounds[2]]]

            # 2. Stack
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

            # 4. Generate Map Image
            colors_list = ['#006400', '#90EE90', '#FFFF00', '#FFA500', '#FF0000']
            cmap = colors.ListedColormap(colors_list)
            bounds_norm = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
            norm = colors.BoundaryNorm(bounds_norm, cmap.N)

            colored_data = cmap(norm(prediction_grid))
            
            # Use valid mask (assuming index 4 is elevation or similar static valid layer)
            valid_mask = ~np.isnan(feature_stack[4]) 
            colored_data[~valid_mask, 3] = 0.0

            img_data = (colored_data * 255).astype(np.uint8)
            result_filename = f'prediction_{year}.png'
            result_path = os.path.join(app.config['RESULTS_FOLDER'], result_filename)
            Image.fromarray(img_data).save(result_path)

            # 5. Calculate Stats
            valid_probs = prediction_grid[valid_mask]
            year_stats = {
                'very_low': int(np.sum(valid_probs < 0.2)),
                'low': int(np.sum((valid_probs >= 0.2) & (valid_probs < 0.4))),
                'moderate': int(np.sum((valid_probs >= 0.4) & (valid_probs < 0.6))),
                'high': int(np.sum((valid_probs >= 0.6) & (valid_probs < 0.8))),
                'very_high': int(np.sum(valid_probs >= 0.8))
            }

            results[year] = {
                'image_url': f'/static/results/{result_filename}?t={os.urandom(4).hex()}',
                'stats': year_stats
            }

        return jsonify({
            'status': 'success',
            'bounds': master_bounds_leaflet,
            'data': results # Dictionary containing data for all 4 years
        })

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'status': 'error', 'message': str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)