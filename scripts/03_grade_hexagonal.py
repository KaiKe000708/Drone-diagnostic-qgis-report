# -*- coding: utf-8 -*-
"""
DIAGNOSTICO EM GRADE HEXAGONAL + LAYOUT PREMIUM (QGIS 3.x)
Rodar em: Complementos > Terminal Python > Mostrar Editor > Abrir > Executar.

Precisa no projeto: COBERTURA_SOLO (do script anterior), a camada GLI e a ORTO.

O script:
  1. divide a area em hexagonos (padrao 25 m);
  2. calcula por hexagono: GLI medio, % solo exposto, % rasteira, % arborea e brilho;
  3. marca celulas com possivel sombra de nuvem (muito mais escuras que a media);
  4. classifica o vigor em 5 classes e ranqueia as celulas prioritarias para vistoria;
  5. salva HEX_DIAGNOSTICO.gpkg na pasta da ortofoto e adiciona ao projeto;
  6. monta um layout A3 com mapa hexagonal, cards, distribuicao, tabela de
     classes e tabela de coordenadas das celulas prioritarias.
"""
import os
import math
import uuid
import datetime
import numpy as np
from osgeo import gdal, ogr, osr
from qgis.core import (
    QgsProject, QgsPrintLayout, QgsLayoutItemPage, QgsLayoutItemMap,
    QgsLayoutItemMapGrid, QgsLayoutItemLabel, QgsLayoutItemShape,
    QgsLayoutItemPicture, QgsLayoutItemScaleBar, QgsLayoutPoint,
    QgsLayoutSize, QgsLayoutMeasurement, QgsUnitTypes, QgsFillSymbol,
    QgsTextFormat, QgsRectangle, QgsRasterLayer, QgsVectorLayer,
    QgsCategorizedSymbolRenderer, QgsRendererCategory, QgsSingleSymbolRenderer,
    QgsPalLayerSettings, QgsVectorLayerSimpleLabeling, QgsTextBufferSettings,
)
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtCore import Qt
from qgis.utils import iface

# =================== CONFIGURE AQUI ===================
PREFIXO_COB = "COBERTURA"
PREFIXO_GLI = "GLI"
PREFIXO_ORTO = "ORTO"
HEX = 25.0                 # largura do hexagono (lado a lado), em metros
MIN_COBERTURA = 0.40       # descarta celulas de borda com menos de 40% de imagem
LIMIAR_CRITICO = 30.0      # % de solo exposto para a celula ser "critica"
FATOR_SOMBRA = 0.80        # brilho < 80% da mediana = possivel sombra
TOP_N = 5                  # celulas prioritarias na tabela

TITULO = "Diagnóstico em Grade Hexagonal"
KICKER = f"DIAGNÓSTICO PARA PLANTIO  ·  GRADE DE {int(HEX)} m"
AREA_NOME = "Área de exemplo"
DATA_VOO = "DD/MM/AAAA"
EMPRESA = "Nome da Empresa"
AUTOR = "Elaborado por: Seu Nome  ·  Assistente de Geoprocessamento"
NOME_LAYOUT = "Diagnóstico Hexagonal"
FONTE = "Segoe UI"

VIGOR = ["Muito baixo", "Baixo", "Médio", "Alto", "Muito alto"]
PAL = ["#d7191c", "#fdae61", "#ffffbf", "#a6d96a", "#1a9641"]

BG = "#0d1611"
PANEL = "#14221a"
STROKE = "#24382b"
ACCENT = "#6fcf7f"
MUTED = "#93a89a"
WHITE = "#f2f5f3"
LINHA = "255,255,255,45"
# ======================================================

MM = QgsUnitTypes.LayoutMillimeters
proj = QgsProject.instance()


def achar(prefixo, tipo=QgsRasterLayer):
    for lyr in proj.mapLayers().values():
        if isinstance(lyr, tipo) and lyr.name().upper().startswith(prefixo.upper()):
            return lyr
    return None


def br(x, d=2):
    s = f"{x:,.{d}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


cob = achar(PREFIXO_COB)
gli_l = achar(PREFIXO_GLI)
orto = achar(PREFIXO_ORTO)
if cob is None:
    raise Exception("Camada COBERTURA_SOLO não encontrada. Rode antes o script de cobertura.")
if gli_l is None or orto is None:
    raise Exception("Camadas GLI e/ou ORTO não encontradas no projeto.")

# remove resultados anteriores
for nome in ("HEX_DIAGNOSTICO", "HEX_PRIORITARIAS"):
    for l in proj.mapLayersByName(nome):
        proj.removeMapLayer(l.id())

# ---------------- 1. LER RASTERS NA MESMA GRADE ----------------
dsC = gdal.Open(cob.source())
gt = dsC.GetGeoTransform()
W, H = dsC.RasterXSize, dsC.RasterYSize
wkt = dsC.GetProjection()
C = dsC.GetRasterBand(1).ReadAsArray()
dsC = None
xmin, ymax = gt[0], gt[3]
xmax, ymin = xmin + W * gt[1], ymax + H * gt[5]
px_area = abs(gt[1] * gt[5])


def alinhado(caminho):
    tmp = f"/vsimem/{uuid.uuid4().hex}.tif"
    gdal.Warp(tmp, caminho, outputBounds=(xmin, ymin, xmax, ymax),
              width=W, height=H, resampleAlg="average", dstSRS=wkt)
    ds = gdal.Open(tmp)
    arrs = []
    for i in range(1, ds.RasterCount + 1):
        b = ds.GetRasterBand(i)
        a = b.ReadAsArray().astype("float32")
        nd = b.GetNoDataValue()
        if nd is not None:
            a[a == nd] = np.nan
        arrs.append(a)
    ds = None
    gdal.Unlink(tmp)
    return arrs


Gv = alinhado(gli_l.source().split("|")[0])[0]
O = alinhado(orto.source().split("|")[0])
BRI = (O[0] + O[1] + O[2]) / 3.0
del O

# ---------------- 2. INDICE HEXAGONAL DE CADA PIXEL ----------------
rr, cc = np.nonzero(C > 0)
px = xmin + (cc + 0.5) * gt[1]
py = ymax + (rr + 0.5) * gt[5]
s = HEX / math.sqrt(3)            # raio (centro -> vertice)
qf = (math.sqrt(3) / 3 * (px - xmin) - (py - ymin) / 3) / s
rf = (2.0 / 3 * (py - ymin)) / s
cx_, cz_ = qf, rf
cy_ = -cx_ - cz_
rx, ry, rz = np.round(cx_), np.round(cy_), np.round(cz_)
dx, dy, dz = np.abs(rx - cx_), np.abs(ry - cy_), np.abs(rz - cz_)
m1 = (dx > dy) & (dx > dz)
m2 = ~m1 & (dy > dz)
m3 = ~m1 & ~m2
rx[m1] = -ry[m1] - rz[m1]
rz[m3] = -rx[m3] - ry[m3]
q = rx.astype(np.int64)
r = rz.astype(np.int64)
chave = (q - q.min()) * (r.max() - r.min() + 1) + (r - r.min())
uk, inv = np.unique(chave, return_inverse=True)
nh = len(uk)

cls = C[rr, cc]
gv = Gv[rr, cc]
bv = BRI[rr, cc]
del C, Gv, BRI

n_tot = np.bincount(inv, minlength=nh).astype(float)
n_solo = np.bincount(inv, weights=(cls == 1), minlength=nh)
n_rast = np.bincount(inv, weights=(cls == 2), minlength=nh)
n_arb = np.bincount(inv, weights=(cls == 3), minlength=nh)
ok_g = np.isfinite(gv)
g_med = (np.bincount(inv, weights=np.where(ok_g, gv, 0), minlength=nh)
         / np.maximum(np.bincount(inv, weights=ok_g, minlength=nh), 1))
ok_b = np.isfinite(bv)
b_med = (np.bincount(inv, weights=np.where(ok_b, bv, 0), minlength=nh)
         / np.maximum(np.bincount(inv, weights=ok_b, minlength=nh), 1))

# q, r de cada hexagono
_, primeiro = np.unique(inv, return_index=True)
hq, hr = q[primeiro], r[primeiro]
hcx = xmin + s * math.sqrt(3) * (hq + hr / 2.0)
hcy = ymin + s * 1.5 * hr

area_hex = 1.5 * math.sqrt(3) * s * s
cobertura = n_tot * px_area / area_hex
manter = cobertura >= MIN_COBERTURA

idx = np.nonzero(manter)[0]
pct_solo = 100 * n_solo / n_tot
pct_rast = 100 * n_rast / n_tot
pct_arb = 100 * n_arb / n_tot
area_ha = n_tot * px_area / 10000.0

# Classes de vigor: intervalos iguais entre P2 e P98 do GLI medio
lo, hi = np.percentile(g_med[idx], [2, 98])
bordas = np.linspace(lo, hi, 6)
classe = np.clip(np.digitize(g_med, bordas[1:-1]), 0, 4) + 1

# Sombra e ranking
mediana_b = np.median(b_med[idx])
sombra = b_med < FATOR_SOMBRA * mediana_b
candidatos = [i for i in idx if not sombra[i] and cobertura[i] >= 0.8]
candidatos.sort(key=lambda i: (-pct_solo[i], g_med[i]))
top = candidatos[:TOP_N]
criticas = [i for i in idx if not sombra[i] and pct_solo[i] >= LIMIAR_CRITICO]

# ---------------- 3. SALVAR GEOPACKAGE ----------------
pasta = os.path.dirname(orto.source().split("|")[0])
gpkg = os.path.join(pasta, "HEX_DIAGNOSTICO.gpkg")
if os.path.exists(gpkg):
    try:
        os.remove(gpkg)
    except OSError:
        gpkg = os.path.join(pasta, f"HEX_DIAGNOSTICO_{datetime.datetime.now():%H%M%S}.gpkg")

srs = osr.SpatialReference()
srs.ImportFromWkt(wkt)
try:
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
except Exception:
    pass
dsV = ogr.GetDriverByName("GPKG").CreateDataSource(gpkg)


def hexagono(cx, cy):
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for k in range(7):
        ang = math.radians(60 * (k % 6) - 30)
        ring.AddPoint_2D(cx + s * math.cos(ang), cy + s * math.sin(ang))
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    return poly


lh = dsV.CreateLayer("hexagonos", srs, ogr.wkbPolygon)
campos = [("id", ogr.OFTInteger), ("classe", ogr.OFTInteger), ("vigor", ogr.OFTString),
          ("gli_med", ogr.OFTReal), ("pct_solo", ogr.OFTReal), ("pct_rast", ogr.OFTReal),
          ("pct_arb", ogr.OFTReal), ("area_ha", ogr.OFTReal), ("sombra", ogr.OFTInteger),
          ("este", ogr.OFTReal), ("norte", ogr.OFTReal)]
for nome, tipo in campos:
    lh.CreateField(ogr.FieldDefn(nome, tipo))
id_de = {}
for n, i in enumerate(idx, start=1):
    id_de[i] = n
    f = ogr.Feature(lh.GetLayerDefn())
    f.SetField("id", n)
    f.SetField("classe", int(classe[i]))
    f.SetField("vigor", VIGOR[int(classe[i]) - 1])
    f.SetField("gli_med", round(float(g_med[i]), 4))
    f.SetField("pct_solo", round(float(pct_solo[i]), 1))
    f.SetField("pct_rast", round(float(pct_rast[i]), 1))
    f.SetField("pct_arb", round(float(pct_arb[i]), 1))
    f.SetField("area_ha", round(float(area_ha[i]), 4))
    f.SetField("sombra", int(sombra[i]))
    f.SetField("este", round(float(hcx[i]), 1))
    f.SetField("norte", round(float(hcy[i]), 1))
    f.SetGeometry(hexagono(hcx[i], hcy[i]))
    lh.CreateFeature(f)

lp = dsV.CreateLayer("prioritarias", srs, ogr.wkbPolygon)
for nome, tipo in [("rank", ogr.OFTInteger), ("id", ogr.OFTInteger),
                   ("pct_solo", ogr.OFTReal), ("gli_med", ogr.OFTReal)]:
    lp.CreateField(ogr.FieldDefn(nome, tipo))
for k, i in enumerate(top, start=1):
    f = ogr.Feature(lp.GetLayerDefn())
    f.SetField("rank", k)
    f.SetField("id", id_de[i])
    f.SetField("pct_solo", round(float(pct_solo[i]), 1))
    f.SetField("gli_med", round(float(g_med[i]), 4))
    f.SetGeometry(hexagono(hcx[i], hcy[i]))
    lp.CreateFeature(f)
dsV = None

hexl = QgsVectorLayer(f"{gpkg}|layername=hexagonos", "HEX_DIAGNOSTICO", "ogr")
cats = []
for v in range(1, 6):
    sym = QgsFillSymbol.createSimple({"color": PAL[v - 1], "outline_color": BG,
                                      "outline_width": "0.25"})
    cats.append(QgsRendererCategory(v, sym, VIGOR[v - 1]))
hexl.setRenderer(QgsCategorizedSymbolRenderer("classe", cats))
proj.addMapLayer(hexl)

prio = QgsVectorLayer(f"{gpkg}|layername=prioritarias", "HEX_PRIORITARIAS", "ogr")
prio.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
    {"color": "0,0,0,0", "outline_color": "#ffffff", "outline_width": "0.7"})))


def fmt_texto(tam, cor_hex, negrito=False):
    f = QFont(FONTE)
    f.setBold(negrito)
    tf = QgsTextFormat()
    tf.setFont(f)
    tf.setSize(tam)
    tf.setSizeUnit(QgsUnitTypes.RenderPoints)
    tf.setColor(QColor(cor_hex))
    return tf


try:
    pal = QgsPalLayerSettings()
    pal.fieldName = "rank"
    pal.enabled = True
    tf = fmt_texto(9, WHITE, True)
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(0.9)
    buf.setColor(QColor(BG))
    tf.setBuffer(buf)
    pal.setFormat(tf)
    try:
        pal.placement = QgsPalLayerSettings.OverPoint
    except Exception:
        pass
    prio.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    prio.setLabelsEnabled(True)
except Exception as e:
    print("Rótulos não aplicados:", e)
proj.addMapLayer(prio)

# ---------------- RESUMO NO TERMINAL ----------------
area_total = float(area_ha[idx].sum())
area_cls = [float(area_ha[[i for i in idx if classe[i] == v]].sum()) for v in range(1, 6)]
n_cls = [int(sum(1 for i in idx if classe[i] == v)) for v in range(1, 6)]
n_sombra = int(sum(1 for i in idx if sombra[i]))
ha_crit = float(sum(area_ha[i] for i in criticas))
print(f"Hexágonos: {len(idx)}  |  Área: {br(area_total)} ha  |  "
      f"Críticos: {len(criticas)} ({br(ha_crit)} ha)  |  Sombra: {n_sombra}")
for k, i in enumerate(top, start=1):
    print(f"  #{k}  E {hcx[i]:.0f}  N {hcy[i]:.0f}  solo {pct_solo[i]:.1f}%  GLI {g_med[i]:.3f}")

# ---------------- 4. LAYOUT ----------------
mgr = proj.layoutManager()
antigo = mgr.layoutByName(NOME_LAYOUT)
if antigo:
    mgr.removeLayout(antigo)
layout = QgsPrintLayout(proj)
layout.initializeDefaults()
layout.setName(NOME_LAYOUT)
layout.pageCollection().page(0).setPageSize("A3", QgsLayoutItemPage.Landscape)
try:
    layout.pageCollection().setPageStyleSymbol(
        QgsFillSymbol.createSimple({"color": BG, "outline_style": "no"}))
except Exception:
    pass
mgr.addLayout(layout)


def ret(x, y, w, h, fill, stroke=None, raio=0):
    sh = QgsLayoutItemShape(layout)
    sh.setShapeType(QgsLayoutItemShape.Rectangle)
    props = {"color": fill, "outline_style": "no"}
    if stroke:
        props = {"color": fill, "outline_color": stroke,
                 "outline_width": "0.25", "outline_style": "solid"}
    sh.setSymbol(QgsFillSymbol.createSimple(props))
    if raio:
        sh.setCornerRadius(QgsLayoutMeasurement(raio, MM))
    layout.addLayoutItem(sh)
    sh.attemptMove(QgsLayoutPoint(x, y, MM))
    sh.attemptResize(QgsLayoutSize(w, h, MM))
    return sh


def texto(t, x, y, w, h, tam=9, cor_hex=WHITE, negrito=False,
          alinh=Qt.AlignLeft, valign=Qt.AlignVCenter):
    lb = QgsLayoutItemLabel(layout)
    lb.setText(t)
    try:
        lb.setTextFormat(fmt_texto(tam, cor_hex, negrito))
    except AttributeError:
        f = QFont(FONTE)
        f.setBold(negrito)
        f.setPointSizeF(tam)
        lb.setFont(f)
        lb.setFontColor(QColor(cor_hex))
    lb.setHAlign(alinh)
    lb.setVAlign(valign)
    lb.setMargin(0)
    layout.addLayoutItem(lb)
    lb.attemptMove(QgsLayoutPoint(x, y, MM))
    lb.attemptResize(QgsLayoutSize(w, h, MM))
    return lb


def texto_sobre(cor_hex):
    c = QColor(cor_hex)
    return BG if (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) > 150 else WHITE


ret(0, 0, 420, 297, BG)
texto(KICKER, 18, 9, 250, 5, 7.5, ACCENT, True)
texto(TITULO, 18, 15, 260, 13, 22, WHITE, True)
texto(f"VOO  {DATA_VOO}", 282, 12, 120, 6, 10, WHITE, True, Qt.AlignRight)
texto(f"{AREA_NOME}  ·  {EMPRESA}", 282, 19, 120, 6, 8, MUTED, False, Qt.AlignRight)
ret(18, 31.6, 28, 0.9, ACCENT)
ret(46, 32, 356, 0.2, LINHA)

# Mapa
ext = QgsRectangle(hexl.extent())
ext.scale(1.04)
RX, RY, RW, RH = 26, 40, 376, 152
a = ext.width() / ext.height()
if a >= RW / RH:
    mw, mh = RW, RW / a
else:
    mh, mw = RH, RH * a
mx, my = RX + (RW - mw) / 2, RY + (RH - mh) / 2
m = QgsLayoutItemMap(layout)
layout.addLayoutItem(m)
m.attemptMove(QgsLayoutPoint(mx, my, MM))
m.attemptResize(QgsLayoutSize(mw, mh, MM))
m.setCrs(hexl.crs())
m.setLayers([prio, hexl])
m.setKeepLayerSet(True)
m.setBackgroundColor(QColor(BG))
m.zoomToExtent(ext)
m.setFrameEnabled(True)
m.setFrameStrokeColor(QColor(255, 255, 255, 50))
m.setFrameStrokeWidth(QgsLayoutMeasurement(0.3, MM))


def intervalo_bonito(v):
    mag = 10 ** math.floor(math.log10(v))
    for k in (1, 2, 2.5, 5, 10):
        if k * mag >= v:
            return k * mag
    return 10 * mag


try:
    g = QgsLayoutItemMapGrid("Grade", m)
    m.grids().addGrid(g)
    g.setStyle(QgsLayoutItemMapGrid.Cross)
    g.setCrossLength(1.5)
    iv = intervalo_bonito(ext.width() / 6)
    g.setIntervalX(iv)
    g.setIntervalY(iv)
    g.setGridLineColor(QColor(255, 255, 255, 110))
    g.setGridLineWidth(0.15)
    g.setAnnotationEnabled(True)
    g.setAnnotationPrecision(0)
    try:
        g.setAnnotationTextFormat(fmt_texto(6, MUTED))
    except AttributeError:
        pass
    for lado in (QgsLayoutItemMapGrid.Top, QgsLayoutItemMapGrid.Right):
        g.setAnnotationDisplay(QgsLayoutItemMapGrid.HideAll, lado)
    g.setAnnotationDirection(QgsLayoutItemMapGrid.Vertical, QgsLayoutItemMapGrid.Left)
    g.setAnnotationFrameDistance(1.5)
    g.setFrameStyle(QgsLayoutItemMapGrid.NoFrame)
    m.updateBoundingRect()
except Exception as e:
    print("Grade não aplicada:", e)

try:
    na = QgsLayoutItemPicture(layout)
    layout.addLayoutItem(na)
    na.setPicturePath(":/images/north_arrows/layout_default_north_arrow.svg")
    na.setSvgFillColor(QColor(WHITE))
    na.setSvgStrokeColor(QColor(WHITE))
    na.setLinkedMap(m)
    na.attemptMove(QgsLayoutPoint(mx + mw - 12, my + 3, MM))
    na.attemptResize(QgsLayoutSize(8, 12, MM))
except Exception as e:
    print("Norte não aplicado:", e)

try:
    sb = QgsLayoutItemScaleBar(layout)
    sb.setStyle("Single Box")
    layout.addLayoutItem(sb)
    sb.setLinkedMap(m)
    sb.applyDefaultSize(QgsUnitTypes.DistanceMeters)
    sb.setUnitLabel("m")
    sb.setNumberOfSegmentsLeft(0)
    sb.setNumberOfSegments(4)
    try:
        sb.setTextFormat(fmt_texto(6.5, WHITE))
    except AttributeError:
        pass
    try:
        sb.setFillColor(QColor(WHITE))
        sb.setFillColor2(QColor(BG))
        sb.setLineColor(QColor(WHITE))
    except Exception:
        pass
    sb.setBackgroundEnabled(False)
    sb.attemptMove(QgsLayoutPoint(mx + 4, my + 4, MM))   # canto superior esquerdo
except Exception as e:
    print("Escala não aplicada:", e)

Y0, H0 = 204, 64

# A) Cards + distribuicao
AX, AW = 18, 190
cw = (AW - 8) / 3
cards = [
    ("CÉLULAS ANALISADAS", f"{len(idx)}", f"hexágonos de {int(HEX)} m", ACCENT),
    ("ÁREA ANALISADA", f"{br(area_total, 2)} ha", f"GLI médio {br(float(np.mean(g_med[idx])), 3)}", ACCENT),
    ("CÉLULAS CRÍTICAS", f"{len(criticas)}",
     f"{br(ha_crit, 2)} ha com ≥ {int(LIMIAR_CRITICO)}% de solo", PAL[0]),
]
for k, (rot, val, sub, c) in enumerate(cards):
    cx = AX + k * (cw + 4)
    ret(cx, Y0, cw, 38, PANEL, STROKE, 1.5)
    ret(cx, Y0, cw, 1.2, c)
    texto(rot, cx + 4, Y0 + 4, cw - 8, 4, 6.5, MUTED, True)
    texto(val, cx + 4, Y0 + 10, cw - 8, 12, 17, WHITE, True)
    texto(sub, cx + 4, Y0 + 25, cw - 8, 6, 7.5, c, True)

texto("DISTRIBUIÇÃO DO VIGOR  ·  % DA ÁREA", AX, Y0 + 42, AW, 4, 6.5, MUTED, True)
bx = AX
for v in range(5):
    p = 100 * area_cls[v] / area_total if area_total else 0
    w = AW * p / 100
    if w > 0.05:
        ret(bx, Y0 + 48, w, 7, PAL[v])
        if w > 12:
            texto(f"{br(p, 0)}%", bx, Y0 + 48, w, 7, 7, texto_sobre(PAL[v]), True, Qt.AlignHCenter)
    bx += w
texto(f"{n_sombra} células com possível sombra de nuvem (fora do ranking de prioridade)",
      AX, Y0 + 57, AW, 6, 7, MUTED)

# B) Tabela de classes
TX, TW = 212, 100
ret(TX, Y0, TW, H0, PANEL, STROKE, 1.5)
texto("CLASSES DE VIGOR", TX + 4, Y0 + 3, TW - 8, 5, 7, ACCENT, True)
texto("Classe", TX + 4, Y0 + 10, 30, 5, 6.5, MUTED, True)
texto("GLI médio", TX + 38, Y0 + 10, 28, 5, 6.5, MUTED, True)
texto("Células", TX + 64, Y0 + 10, 14, 5, 6.5, MUTED, True, Qt.AlignRight)
texto("ha", TX + 80, Y0 + 10, 16, 5, 6.5, MUTED, True, Qt.AlignRight)
ret(TX + 4, Y0 + 16, TW - 8, 0.2, LINHA)
for v in range(5):
    ry = Y0 + 18 + v * 7.5
    a_ = "< " + br(bordas[1], 3) if v == 0 else ("≥ " + br(bordas[4], 3) if v == 4
                                                else f"{br(bordas[v], 3)} – {br(bordas[v + 1], 3)}")
    ret(TX + 4, ry + 1.6, 3, 3, PAL[v], None, 0.6)
    texto(VIGOR[v], TX + 9, ry, 30, 6, 7, WHITE)
    texto(a_, TX + 38, ry, 28, 6, 6.5, MUTED)
    texto(str(n_cls[v]), TX + 64, ry, 14, 6, 7, WHITE, False, Qt.AlignRight)
    texto(br(area_cls[v], 2), TX + 80, ry, 16, 6, 7, WHITE, False, Qt.AlignRight)
texto("Intervalos iguais entre P2 e P98 do GLI médio por célula",
      TX + 4, Y0 + 57, TW - 8, 5, 6, MUTED)

# C) Celulas prioritarias
PX, PW = 316, 86
ret(PX, Y0, PW, H0, PANEL, STROKE, 1.5)
texto("PRIORIDADE DE VISTORIA", PX + 4, Y0 + 3, PW - 8, 5, 7, ACCENT, True)
heads = [("#", 0, 5, Qt.AlignLeft), ("Este (m)", 6, 21, Qt.AlignRight),
         ("Norte (m)", 28, 24, Qt.AlignRight), ("Solo", 53, 12, Qt.AlignRight),
         ("GLI", 66, 12, Qt.AlignRight)]
for t, dxh, wh, al in heads:
    texto(t, PX + 4 + dxh, Y0 + 10, wh, 5, 6.5, MUTED, True, al)
ret(PX + 4, Y0 + 16, PW - 8, 0.2, LINHA)
for k, i in enumerate(top):
    ry = Y0 + 18 + k * 7.5
    vals = [(str(k + 1), True), (f"{hcx[i]:.0f}", False), (f"{hcy[i]:.0f}", False),
            (f"{br(pct_solo[i], 0)}%", False), (br(g_med[i], 3), False)]
    for (t, bold), (_, dxh, wh, al) in zip(vals, heads):
        texto(t, PX + 4 + dxh, ry, wh, 6, 7, WHITE, bold, al)
texto("Centro da célula  ·  células destacadas no mapa",
      PX + 4, Y0 + 57, PW - 8, 5, 6, MUTED)

# Rodape
ret(18, 274, 384, 0.2, LINHA)
texto(AUTOR, 18, 277, 150, 6, 7.5, MUTED)
texto(f"SRC: {hexl.crs().authid()}  ·  Fonte: ortomosaico de drone",
      150, 277, 120, 6, 7.5, MUTED, False, Qt.AlignHCenter)
texto("Gerado em " + datetime.date.today().strftime("%d/%m/%Y"),
      282, 277, 120, 6, 7.5, MUTED, False, Qt.AlignRight)

layout.refresh()
iface.openLayoutDesigner(layout)
print(f"Layout '{NOME_LAYOUT}' criado. Vetor salvo em: {gpkg}")
