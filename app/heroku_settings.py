import os

from osgeo import gdal, osr

from .settings import *

GDAL_LIBRARY_PATH = os.environ["GDAL_LIBRARY_PATH"]
GEOS_LIBRARY_PATH = os.environ["GEOS_LIBRARY_PATH"]

gdal.SetConfigOption("GDAL_DATA", os.environ["NATIVE_GDAL_DATA"])
osr.SetPROJSearchPaths([os.environ["NATIVE_PROJ_DATA"]])
