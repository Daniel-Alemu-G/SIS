// CHIRTS-daily -> monthly mean Tmax / Tmin, Ethiopia grid (EPSG:4326, 1/120 deg)
// to be ran on google earth engine

var START_YEAR = 2002;   // CHIRTS-daily in Earth Engine ends 2016-12-31
var END_YEAR = 2016;

// Target grid: WEST=32.9, NORTH=14.9, CELL=1/120, 1812 x 1380
var WEST = 32.9, NORTH = 14.9, CELL = 1 / 120, N_COLS = 1812, N_ROWS = 1380;
var EAST = WEST + N_COLS * CELL;   // 48.0
var SOUTH = NORTH - N_ROWS * CELL; // 3.4
var region = ee.Geometry.Rectangle([WEST, SOUTH, EAST, NORTH], 'EPSG:4326', false);
var crsTransform = [CELL, 0, WEST, 0, -CELL, NORTH];

var col = ee.ImageCollection('UCSB-CHG/CHIRTS/DAILY');

function monthlyStack(band, prefix) {
  var years = ee.List.sequence(START_YEAR, END_YEAR);
  var months = ee.List.sequence(1, 12);
  var imgs = years.map(function (y) {
    return months.map(function (m) {
      var start = ee.Date.fromYMD(y, m, 1);
      var name = ee.String(prefix).cat('_')
        .cat(ee.Number(y).format('%d')).cat('_')
        .cat(ee.Number(m).format('%02d'));
      return col.filterDate(start, start.advance(1, 'month'))
        .select(band)
        .map(function (i) { return i.resample('bilinear'); })  // 0.05 deg -> 1/120 deg
        .mean()
        .rename(name);
    });
  }).flatten();
  var stack = ee.ImageCollection.fromImages(imgs).toBands();
  // toBands prefixes names with the image index ("0_tmax_2002_01"); strip it
  return stack.rename(stack.bandNames().map(function (n) {
    return ee.String(n).replace('^[0-9]+_', '');
  })).toFloat();
}

var tmax = monthlyStack('maximum_temperature', 'tmax');
var tmin = monthlyStack('minimum_temperature', 'tmin');

print('tmax bands', tmax.bandNames().size(), tmax.bandNames().slice(0, 3));
Map.addLayer(tmax.select(0), {min: 15, max: 40}, 'tmax 2002-01');
Map.centerObject(region, 6);

function exportStack(img, name) {
  Export.image.toDrive({
    image: img,
    description: name,
    folder: 'GEE_chirts',
    fileNamePrefix: name,
    region: region,
    crs: 'EPSG:4326',
    crsTransform: crsTransform,
    maxPixels: 1e10,
    fileFormat: 'GeoTIFF'
  });
}

exportStack(tmax, 'chirts_tmax_monthly_eth_' + START_YEAR + '_' + END_YEAR);
exportStack(tmin, 'chirts_tmin_monthly_eth_' + START_YEAR + '_' + END_YEAR);