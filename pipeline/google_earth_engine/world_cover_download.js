// to be ran on google earth engine.

var ethiopia = ee.FeatureCollection('FAO/GAUL/2015/level0').filter(ee.Filter.eq('ADM0_NAME', 'Ethiopia'));

var lc = ee.ImageCollection('ESA/WorldCover/v200').first().select('Map');

var lc1km = lc
  .reduceResolution({reducer: ee.Reducer.mode(), maxPixels: 65536})
  .reproject({crs: 'EPSG:4326', scale: 1000});

Map.centerObject(ethiopia, 6);
Map.addLayer(lc1km.clip(ethiopia), {min: 10, max: 100,
  palette: ['006400','ffbb22','ffff4c','f096ff','fa0000','b4b4b4',
            'f0f0f0','0064c8','0096a0','00cf75','fae6a0']}, 'WorldCover 1km');

Export.image.toDrive({
  image: lc1km.clip(ethiopia),
  description: 'WorldCover_Ethiopia_1km',
  folder: 'GEE_exports',
  region: ethiopia.geometry(),
  crs: 'EPSG:4326',
  scale: 1000,
  maxPixels: 1e9,
  fileFormat: 'GeoTIFF'
});