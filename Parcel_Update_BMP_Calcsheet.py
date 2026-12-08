r"""
Tahoe Regional Planning Agency Boundary - one-page map (8.5 x 11 portrait): the TRPA Boundary with the
same background layers and styling as the project map (hillshade, Lake Tahoe, major roads, county lines),
without the projects.

HOW TO RUN
  Run in ArcGIS Pro's Python (a notebook in Pro, Python Command Prompt or IDLE), signed in to ArcGIS.
  It builds into c:\temp\Tahoe_Important_Projects.aprx (the open project if you run it from a notebook
  inside that project) and writes the PDF to c:\temp\TRPA_Boundary.pdf.

  You get:
    - Map:     "TRPA Boundary"
    - Layout:  "TRPA Boundary Map"
    - Data:    BoundaryMap_* copies of the boundary, counties, lake and roads in the project's default
               geodatabase (copies don't print the services' "Sources" credit; the hillshade is a tiled
               service and can't be copied; its credit is hidden on the layout)
    - PDF:     c:\temp\TRPA_Boundary.pdf
  Re-running rebuilds all of these.
"""

import os

import arcpy

# =============================================================== SETTINGS
WORK_DIR = r"c:\temp"
APRX_PATH = os.path.join(WORK_DIR, "Tahoe_Important_Projects.aprx")
OUTPUT_PDF = os.path.join(WORK_DIR, "TRPA_Boundary.pdf")
BOUNDARY_URL = "https://maps.trpa.org/server/rest/services/Datadownloader_PlanningandJurisdictions/MapServer/0"
COUNTIES_URL = "https://maps.trpa.org/server/rest/services/Datadownloader_PlanningandJurisdictions/MapServer/16"
ROADS_URL = "https://maps.trpa.org/server/rest/services/DataDownloader_Transportation/MapServer/0"
LAKE_URL = "https://maps.trpa.org/server/rest/services/DataDownloader_SoilsandHydro/MapServer/1"
HILLSHADE_URL = "https://maps.trpa.org/server/rest/services/Tahoe_Hillshade_Cached/MapServer"   # None = no hillshade
LAKE_LABEL_SIZE = 16

TITLE = "Tahoe Regional Planning Agency Boundary"
MAP_PADDING = 0.04            # space around the boundary inside the map frame (4% of its size)

FONT = "Segoe UI"
NAVY = [11, 31, 65]           # #0b1f41
GRAY = [90, 102, 112]
ROAD_GRAY = [165, 170, 175]
WHITE = [255, 255, 255]
# =========================================================================

arcpy.env.overwriteOutput = True
SR = arcpy.SpatialReference(26910)  # NAD83 / UTM zone 10N, same as the TRPA services


def log(msg):
    print(msg)
    try:
        arcpy.AddMessage(msg)
    except Exception:
        pass


def open_project():
    """Use the project open in Pro if it is APRX_PATH (running in a Pro notebook); otherwise open the file."""
    try:
        cur = arcpy.mp.ArcGISProject("CURRENT")
        if os.path.normcase(os.path.abspath(cur.filePath)) == os.path.normcase(os.path.abspath(APRX_PATH)):
            return cur
    except Exception:
        pass
    return arcpy.mp.ArcGISProject(APRX_PATH)


# ------------------------------------------------------------- CIM helpers
def cim(class_name):
    return arcpy.cim.CreateCIMObjectFromClassName(class_name, "V3")


def rgb(values, alpha=100):
    c = cim("CIMRGBColor")
    c.values = list(values) + [alpha]
    return c


def stroke(color, width, dash=None):
    s = cim("CIMSolidStroke")
    s.enable = True
    s.color = rgb(color)
    s.width = width
    s.capStyle = "Round"
    s.joinStyle = "Round"
    s.miterLimit = 10
    if dash:
        d = cim("CIMGeometricEffectDashes")
        d.dashTemplate = dash
        d.lineDashEnding = "NoConstraint"
        s.effects = [d]
    return s


def fill(color, alpha=100):
    f = cim("CIMSolidFill")
    f.enable = True
    f.color = rgb(color, alpha)
    return f


def poly_symbol(fill_color=None, outline=None, width=0.75, fill_alpha=100, dash=None):
    sym = cim("CIMPolygonSymbol")
    layers = []
    if outline:
        layers.append(stroke(outline, width, dash))
    if fill_color:
        layers.append(fill(fill_color, fill_alpha))
    sym.symbolLayers = layers
    return sym


def line_symbol(color, width):
    sym = cim("CIMLineSymbol")
    sym.symbolLayers = [stroke(color, width)]
    return sym


def set_layer_symbol(lyr, sym):
    try:
        d = lyr.getDefinition("V3")
        ref = cim("CIMSymbolReference")
        ref.symbol = sym
        if d.renderer is None or type(d.renderer).__name__ != "CIMSimpleRenderer":
            d.renderer = cim("CIMSimpleRenderer")
        d.renderer.symbol = ref
        lyr.setDefinition(d)
    except Exception as e:
        log("  (could not style %s: %s)" % (lyr.name, e))


def label_layer(lyr, arcade, size, color, italic=False):
    try:
        d = lyr.getDefinition("V3")
        if not d.labelClasses:
            lyr.showLabels = True
            d = lyr.getDefinition("V3")
        lc = d.labelClasses[0]
        lc.expressionEngine = "Arcade"
        lc.expression = arcade
        ts = lc.textSymbol.symbol
        ts.height = size
        ts.fontFamilyName = FONT
        ts.fontStyleName = "Italic" if italic else "Regular"
        ts.symbol.symbolLayers[0].color = rgb(color)
        lc.visibility = True
        d.labelVisibility = True
        lyr.setDefinition(d)
        lyr.showLabels = True
    except Exception as e:
        log("  (could not label %s: %s)" % (lyr.name, e))


def copy_layer(url, name):
    """Copy a TRPA service layer into the project geodatabase (copies print no 'Sources' credit)."""
    out = os.path.join(gdb, name)
    if arcpy.Exists(out):
        arcpy.management.Delete(out)
    arcpy.conversion.ExportFeatures(url, out)
    return out


def add_layer(m, path, name, transparency=None):
    lyr = m.addDataFromPath(path)
    lyr.name = name
    if transparency is not None:
        try:
            lyr.transparency = transparency
        except Exception:
            pass
    return lyr


def text(lyt, x, y, s, size, color, style="Regular", name=None, align="left"):
    """Point text. (x, y) is the left baseline; align='right' makes x the right edge."""
    elm = aprx.createTextElement(lyt, arcpy.Point(x, y), "POINT", s, size, FONT, style, name=name)
    try:
        d = elm.getDefinition("V3")
        d.graphic.symbol.symbol.symbol.symbolLayers[0].color = rgb(color)
        d.anchor = "BottomLeftCorner"
        elm.setDefinition(d)
    except Exception:
        pass
    if align == "right":
        elm.elementPositionX = x - elm.elementWidth
    return elm


def hline(lyt, x1, x2, y, color, width, name=None):
    elm = aprx.createGraphicElement(lyt, arcpy.Polyline(arcpy.Array([arcpy.Point(x1, y), arcpy.Point(x2, y)])),
                                    name=name)
    try:
        d = elm.getDefinition("V3")
        ref = cim("CIMSymbolReference")
        ref.symbol = line_symbol(color, width)
        d.graphic.symbol = ref
        elm.setDefinition(d)
    except Exception:
        pass
    return elm


# =============================================================== BUILD
aprx = open_project()
gdb = aprx.defaultGeodatabase

log("1/3  Copying the TRPA layers...")
for m in aprx.listMaps("TRPA Boundary"):
    aprx.deleteItem(m)
for l in aprx.listLayouts("TRPA Boundary Map"):
    aprx.deleteItem(l)
arcpy.env.outputCoordinateSystem = SR
boundary_fc = copy_layer(BOUNDARY_URL, "BoundaryMap_TRPA_Boundary")
counties_fc = copy_layer(COUNTIES_URL, "BoundaryMap_Counties")
lake_fc = copy_layer(LAKE_URL, "BoundaryMap_Lake_Tahoe")
roads_fc = copy_layer(ROADS_URL, "BoundaryMap_Major_Roads")

log("2/3  Building the map and layout...")
m = aprx.createMap("TRPA Boundary", "MAP")
m.spatialReference = SR
for lyr in m.listLayers():          # drop any default basemap
    m.removeLayer(lyr)
try:
    md = m.getDefinition("V3")
    md.backgroundColor = rgb(WHITE)
    m.setDefinition(md)
except Exception:
    pass
# same layers, order and styling as the project map's overview (bottom to top), minus the projects
if HILLSHADE_URL:
    try:
        add_layer(m, HILLSHADE_URL, "Hillshade", transparency=70)
    except Exception as e:
        log("  (hillshade skipped: %s)" % e)
lyr = add_layer(m, boundary_fc, "TRPA boundary")
set_layer_symbol(lyr, poly_symbol([230, 226, 214], [138, 148, 155], 1.5, fill_alpha=55, dash=[6, 4]))
lyr = add_layer(m, counties_fc, "County boundary")
set_layer_symbol(lyr, poly_symbol(None, GRAY, 0.75, dash=[1, 3]))
lyr = add_layer(m, lake_fc, "Lake Tahoe")
set_layer_symbol(lyr, poly_symbol([191, 214, 227], [143, 180, 201], 1))
label_layer(lyr, '"Lake Tahoe"', LAKE_LABEL_SIZE, [78, 122, 147], italic=True)
lyr = add_layer(m, roads_fc, "Major highway")
set_layer_symbol(lyr, line_symbol(ROAD_GRAY, 2))

W, H, M = 8.5, 11.0, 0.3
lyt = aprx.createLayout(W, H, "INCH", "TRPA Boundary Map")
text(lyt, M, 10.36, TITLE, 22, NAVY, "Bold", "Title")
hline(lyt, M, W - M, 10.18, NAVY, 2.5, "Header rule")

mf = lyt.createMapFrame(arcpy.Extent(M, M, W - M, 10.0), m, "Map Frame")
try:
    d = mf.getDefinition("V3")
    d.graphicFrame.borderSymbol.symbol = line_symbol(NAVY, 1.25)
    mf.setDefinition(d)
except Exception:
    pass
ext = arcpy.Describe(boundary_fc).extent
pad = max(ext.width, ext.height) * MAP_PADDING
mf.camera.setExtent(arcpy.Extent(ext.XMin - pad, ext.YMin - pad, ext.XMax + pad, ext.YMax + pad,
                                 spatial_reference=SR))

# Hide the service credit ("Tahoe Regional Planning Agency") that Pro prints at the bottom of the map for
# the hillshade: a Service Layer Credits text element on the layout takes the credits over from the map
# frame, and it is then set invisible (Esri's workaround, BUG-000124500).
try:
    credits = text(lyt, M + 0.1, M + 0.1,
                   '<dyn type="layout" name="%s" property="serviceLayerCredits"/>' % lyt.name,
                   6, GRAY, name="Service layer credits (hidden)")
    credits.visible = False
except Exception as e:
    log("  (could not hide the service credit: %s)" % e)

log("3/3  Exporting the PDF...")
if os.path.exists(OUTPUT_PDF):
    os.remove(OUTPUT_PDF)
lyt.exportToPDF(OUTPUT_PDF, resolution=300)
try:
    aprx.save()
except Exception:
    log("  NOTE: the PDF is finished, but %s couldn't be saved - it's probably open in Pro.\n"
        "        Run this from a notebook inside that project to keep the map and layout in it." % APRX_PATH)
log("Done. PDF: %s" % OUTPUT_PDF)
