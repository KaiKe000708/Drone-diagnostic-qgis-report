# -*- coding: utf-8 -*-
"""
COBERTURA DO SOLO + LAYOUT PREMIUM (QGIS 3.x)
Rodar em: Complementos > Terminal Python > Mostrar Editor > Abrir > Executar.

O script:
  1. reamostra a ortofoto RGB (padrao 0,5 m) e calcula o GLI suavizado;
  2. classifica em Solo exposto / Vegetacao rasteira / Vegetacao arborea
     usando dois limiares de GLI (ajustaveis abaixo);
  3. salva COBERTURA_SOLO.tif na mesma pasta da ortofoto e adiciona ao projeto;
  4. calcula hectares e % de cada classe;
  5. monta um layout A3 escuro com mapa, cards, barra de proporcao,
     quadro de areas e mini-mapa da ortofoto.

CALIBRAR: rode uma vez, ligue/desligue a camada COBERTURA_SOLO sobre a ortofoto
e veja se as classes batem. Se nao, ajuste LIMIAR_SOLO / LIMIAR_ARVORE e rode de novo
(o script sobrescreve o resultado anterior).
"""
import os
import math
import datetime
import numpy as np
from osgeo import gdal
from qgis.core import (
    QgsProject, QgsPrintLayout, QgsLayoutItemPage, QgsLayoutItemMap,
    QgsLayoutItemMapGrid, QgsLayoutItemLabel, QgsLayoutItemShape,
    QgsLayoutItemPicture, QgsLayoutItemScaleBar, QgsLayoutPoint,
    QgsLayoutSize, QgsLayoutMeasurement, QgsUnitTypes, QgsFillSymbol,
    QgsTextFormat, QgsRectangle, QgsRasterLayer, QgsPalettedRasterRenderer,
)
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtCore import Qt
from qgis.utils import iface

# =================== CONFIGURE AQUI ===================
PREFIXO_ORTO = "ORTO"        # nome da ortofoto comeca com...
RESOLUCAO = 0.5              # metros por pixel na classificacao
JANELA = 3                   # suavizacao (pixels). 3 x 0,5 m = 1,5 m
LIMIAR_SOLO = 0.00           # GLI abaixo disso = solo exposto
LIMIAR_ARVORE = 0.10         # GLI acima disso = vegetacao arborea
NOME_SAIDA = "COBERTURA_SOLO"

TITULO = "Cobertura do Solo"
KICKER = "DIAGNÓSTICO DA ÁREA  ·  DRONE RGB"
AREA_NOME = "Área de exemplo"
DATA_VOO = "DD/MM/AAAA"
EMPRESA = "Nome da Empresa"
AUTOR = "Elaborado por: Seu Nome  ·  Assistente de Geoprocessamento"
NOME_LAYOUT = "Cobertura do Solo"
FONTE = "Segoe UI"

CLASSES = [  # (valor, nome, cor)
    (1, "Solo exposto", "#c8794a"),
    (2, "Vegetação rasteira", "#e2cf73"),
    (3, "Vegetação arbórea", "#2e8b3e"),
]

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


def achar(prefixo):
    for lyr in proj.mapLayers().values():
        if isinstance(lyr, QgsRasterLayer) and lyr.name().upper().startswith(prefixo.upper()):
            return lyr
    return None


def br(x, d=2):
    s = f"{x:,.{d}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


orto = achar(PREFIXO_ORTO)
if orto is None:
    raise Exception(f"Ortofoto que começa com '{PREFIXO_ORTO}' não encontrada.")
if orto.crs().isGeographic():
    raise Exception("A ortofoto está em coordenadas geográficas (graus). "
                    "Reprojete para SIRGAS 2000 / UTM antes de rodar.")

# remove resultado anterior (libera o arquivo no Windows)
for l in proj.mapLayersByName(NOME_SAIDA):
    proj.removeMapLayer(l.id())

# ---------------- 1. REAMOSTRAGEM ----------------
src = gdal.Open(orto.source())
res = max(RESOLUCAO, abs(src.GetGeoTransform()[1]))
nb = src.RasterCount
nd_orto = src.GetRasterBand(1).GetNoDataValue()
is_byte = src.GetRasterBand(1).DataType == gdal.GDT_Byte
src = None

tmp = "/vsimem/orto_reamostrada.tif"
bandas = [1, 2, 3, 4] if nb >= 4 else [1, 2, 3]
gdal.Translate(tmp, orto.source(), xRes=res, yRes=res,
               resampleAlg="average", bandList=bandas)
ds = gdal.Open(tmp)
R = ds.GetRasterBand(1).ReadAsArray().astype("float32")
G = ds.GetRasterBand(2).ReadAsArray().astype("float32")
B = ds.GetRasterBand(3).ReadAsArray().astype("float32")

den = 2 * G + R + B
valido = den > 0
if nd_orto is not None:
    valido &= R != nd_orto
if nb >= 4:
    valido &= ds.GetRasterBand(4).ReadAsArray() > 127
if is_byte:
    valido &= ~((R >= 250) & (G >= 250) & (B >= 250))   # fundo branco

gli = np.full(R.shape, np.nan, dtype="float32")
gli[valido] = (2 * G[valido] - R[valido] - B[valido]) / den[valido]
del R, G, B, den


# ---------------- 2. SUAVIZACAO + CLASSIFICACAO ----------------
def media_movel(a, k):
    if k <= 1:
        return a
    p = k // 2
    v = np.pad(np.nan_to_num(a).astype("float64"), p)
    c = np.pad((~np.isnan(a)).astype("float64"), p)

    def caixa(x):
        s = np.pad(x.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        return s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k]

    return (caixa(v) / np.maximum(caixa(c), 1)).astype("float32")


gs = media_movel(gli, JANELA)
cls = np.zeros(gli.shape, dtype="uint8")
cls[valido & (gs < LIMIAR_SOLO)] = 1
cls[valido & (gs >= LIMIAR_SOLO) & (gs < LIMIAR_ARVORE)] = 2
cls[valido & (gs >= LIMIAR_ARVORE)] = 3

print("GLI (0,5 m) percentis 5/25/50/75/95:",
      [round(float(x), 3) for x in np.percentile(gli[valido], [5, 25, 50, 75, 95])])

# ---------------- 3. SALVAR ----------------
pasta = os.path.dirname(orto.source().split("|")[0])
caminho = os.path.join(pasta, NOME_SAIDA + ".tif")
gt = ds.GetGeoTransform()
out = gdal.GetDriverByName("GTiff").Create(
    caminho, cls.shape[1], cls.shape[0], 1, gdal.GDT_Byte, options=["COMPRESS=LZW"])
out.SetGeoTransform(gt)
out.SetProjection(ds.GetProjection())
ob = out.GetRasterBand(1)
ob.WriteArray(cls)
ob.SetNoDataValue(0)
ob.FlushCache()
out = None
ds = None
gdal.Unlink(tmp)

cob = QgsRasterLayer(caminho, NOME_SAIDA)
classes_r = [QgsPalettedRasterRenderer.Class(v, QColor(c), n) for v, n, c in CLASSES]
cob.setRenderer(QgsPalettedRasterRenderer(cob.dataProvider(), 1, classes_r))
proj.addMapLayer(cob)

# ---------------- 4. AREAS ----------------
px_ha = abs(gt[1] * gt[5]) / 10000.0
ha = [float(np.sum(cls == v)) * px_ha for v, _, _ in CLASSES]
total = sum(ha)
pct = [100.0 * h / total if total else 0 for h in ha]
print("\nQUADRO DE ÁREAS")
for (v, n, _), h, p in zip(CLASSES, ha, pct):
    print(f"  {n:<20} {br(h):>10} ha  {br(p, 1):>6} %")
print(f"  {'TOTAL':<20} {br(total):>10} ha")

# ---------------- 5. LAYOUT ----------------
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


def fmt_texto(tam, cor_hex, negrito=False):
    f = QFont(FONTE)
    f.setBold(negrito)
    tf = QgsTextFormat()
    tf.setFont(f)
    tf.setSize(tam)
    tf.setSizeUnit(QgsUnitTypes.RenderPoints)
    tf.setColor(QColor(cor_hex))
    return tf


def ret(x, y, w, h, fill, stroke=None, raio=0):
    s = QgsLayoutItemShape(layout)
    s.setShapeType(QgsLayoutItemShape.Rectangle)
    props = {"color": fill, "outline_style": "no"}
    if stroke:
        props = {"color": fill, "outline_color": stroke,
                 "outline_width": "0.25", "outline_style": "solid"}
    s.setSymbol(QgsFillSymbol.createSimple(props))
    if raio:
        s.setCornerRadius(QgsLayoutMeasurement(raio, MM))
    layout.addLayoutItem(s)
    s.attemptMove(QgsLayoutPoint(x, y, MM))
    s.attemptResize(QgsLayoutSize(w, h, MM))
    return s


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


def mapa(x, y, w, h, camadas, ext):
    m = QgsLayoutItemMap(layout)
    layout.addLayoutItem(m)
    m.attemptMove(QgsLayoutPoint(x, y, MM))
    m.attemptResize(QgsLayoutSize(w, h, MM))
    m.setCrs(camadas[0].crs())
    m.setLayers(camadas)
    m.setKeepLayerSet(True)
    m.setBackgroundColor(QColor(BG))
    m.zoomToExtent(ext)
    m.setFrameEnabled(True)
    m.setFrameStrokeColor(QColor(255, 255, 255, 50))
    m.setFrameStrokeWidth(QgsLayoutMeasurement(0.3, MM))
    return m


def texto_sobre(cor_hex):
    c = QColor(cor_hex)
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return BG if lum > 150 else WHITE


# Fundo + cabecalho
ret(0, 0, 420, 297, BG)
texto(KICKER, 18, 9, 250, 5, 7.5, ACCENT, True)
texto(TITULO, 18, 15, 260, 13, 22, WHITE, True)
texto(f"VOO  {DATA_VOO}", 282, 12, 120, 6, 10, WHITE, True, Qt.AlignRight)
texto(f"{AREA_NOME}  ·  {EMPRESA}", 282, 19, 120, 6, 8, MUTED, False, Qt.AlignRight)
ret(18, 31.6, 28, 0.9, ACCENT)
ret(46, 32, 356, 0.2, LINHA)

# Mapa principal
ext = QgsRectangle(cob.extent())
ext.scale(1.04)
RX, RY, RW, RH = 26, 40, 376, 152
a = ext.width() / ext.height()
if a >= RW / RH:
    mw, mh = RW, RW / a
else:
    mh, mw = RH, RH * a
mx, my = RX + (RW - mw) / 2, RY + (RH - mh) / 2
m = mapa(mx, my, mw, mh, [cob], ext)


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
    iv = intervalo_bonito(ext.width() / 5)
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
    sb.attemptMove(QgsLayoutPoint(mx + 4, my + mh - 12, MM))
except Exception as e:
    print("Escala não aplicada:", e)

# ---------------- FAIXA INFERIOR ----------------
Y0, H0 = 204, 64

# A) Cards por classe + barra de proporcao (x 18..208)
AX, AW = 18, 190
cw = (AW - 8) / 3
for i, ((v, nome, c), h, p) in enumerate(zip(CLASSES, ha, pct)):
    cx = AX + i * (cw + 4)
    ret(cx, Y0, cw, 38, PANEL, STROKE, 1.5)
    ret(cx, Y0, cw, 1.2, c)
    texto(nome.upper(), cx + 4, Y0 + 4, cw - 8, 4, 6.5, MUTED, True)
    texto(f"{br(h, 2)} ha", cx + 4, Y0 + 10, cw - 8, 12, 17, WHITE, True)
    texto(f"{br(p, 1)} % da área", cx + 4, Y0 + 25, cw - 8, 6, 8.5, c, True)

texto("PROPORÇÃO DA ÁREA", AX, Y0 + 42, AW, 4, 6.5, MUTED, True)
bx = AX
for (v, nome, c), p in zip(CLASSES, pct):
    w = AW * p / 100.0
    if w > 0.05:
        ret(bx, Y0 + 48, w, 7, c)
        if w > 14:
            texto(f"{br(p, 0)}%", bx, Y0 + 48, w, 7, 7, texto_sobre(c), True, Qt.AlignHCenter)
    bx += w
texto(f"Total mapeado: {br(total, 2)} ha", AX, Y0 + 57, AW, 6, 7.5, WHITE)

# B) Quadro de areas (x 212..312)
TX, TW = 212, 100
ret(TX, Y0, TW, H0, PANEL, STROKE, 1.5)
texto("QUADRO DE ÁREAS", TX + 4, Y0 + 3, TW - 8, 5, 7, ACCENT, True)
texto("Classe", TX + 4, Y0 + 10, 50, 5, 6.5, MUTED, True)
texto("Área (ha)", TX + 54, Y0 + 10, 22, 5, 6.5, MUTED, True, Qt.AlignRight)
texto("%", TX + 78, Y0 + 10, 18, 5, 6.5, MUTED, True, Qt.AlignRight)
ret(TX + 4, Y0 + 16, TW - 8, 0.2, LINHA)
for i, ((v, nome, c), h, p) in enumerate(zip(CLASSES, ha, pct)):
    ry = Y0 + 18 + i * 8
    ret(TX + 4, ry + 1.7, 3, 3, c, None, 0.6)
    texto(nome, TX + 9, ry, 45, 6.5, 7.5, WHITE)
    texto(br(h, 2), TX + 54, ry, 22, 6.5, 7.5, WHITE, False, Qt.AlignRight)
    texto(br(p, 1), TX + 78, ry, 18, 6.5, 7.5, WHITE, False, Qt.AlignRight)
ret(TX + 4, Y0 + 43, TW - 8, 0.2, LINHA)
texto("Total", TX + 4, Y0 + 44.5, 50, 6.5, 7.5, WHITE, True)
texto(br(total, 2), TX + 54, Y0 + 44.5, 22, 6.5, 7.5, WHITE, True, Qt.AlignRight)
texto("100,0", TX + 78, Y0 + 44.5, 18, 6.5, 7.5, WHITE, True, Qt.AlignRight)
texto(f"Método: limiares do índice GLI (solo < {br(LIMIAR_SOLO, 2)}; "
      f"arbórea ≥ {br(LIMIAR_ARVORE, 2)})  ·  resolução {br(res, 2)} m",
      TX + 4, Y0 + 53, TW - 8, 9, 6, MUTED, False, Qt.AlignLeft, Qt.AlignTop)

# C) Mini-mapa da ortofoto (x 316..402)
ret(316, Y0, 86, H0, PANEL, STROKE, 1.5)
texto("REFERÊNCIA  ·  ORTOMOSAICO RGB", 320, Y0 + 3, 78, 5, 7, ACCENT, True)
mapa(320, Y0 + 9, 78, H0 - 13, [orto], ext)

# Rodape
ret(18, 274, 384, 0.2, LINHA)
texto(AUTOR, 18, 277, 150, 6, 7.5, MUTED)
texto(f"SRC: {cob.crs().authid()}  ·  Fonte: ortomosaico de drone",
      150, 277, 120, 6, 7.5, MUTED, False, Qt.AlignHCenter)
texto("Gerado em " + datetime.date.today().strftime("%d/%m/%Y"),
      282, 277, 120, 6, 7.5, MUTED, False, Qt.AlignRight)

layout.refresh()
iface.openLayoutDesigner(layout)
print(f"\nLayout '{NOME_LAYOUT}' criado. Raster salvo em: {caminho}")
