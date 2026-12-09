# Ethiopian Soil and Crop viability Information System

- A summary of what the project is. What it isn't. Major sources, data delivery machanisms (rasters, POSTGIS).
- screenshots

## Pipeline

1. Original Sources + Attributions
   - table with columns: data, source, liscense
   Nutrient Data: EthioSIS | CSV
   Nutrient Data: SoilGrids | tiled Rasters
   Elevation data: Copernicus | tiled Rasters
   etc
2. Resamplings
   - breifing on the GDAL algorithms, rasterio, SciPy (the nearest-neighbour search) and other algorithms.
   SoilGrids: Original: 250m | Resampled to 1KM
   CHIRPS: original 5KM | Resampled to 1KM
3. Derivations
   Slope: the algorithm over the copernicus DEM data

## Delivery Architecture
1. Common Grid COG
2. PostGIS Database

## scoring

## Backend

## Frontend

## How to run the project locally

   ### Building the rasters

   ### Building the database

   ### Running the backend and the frontend

# limitations


