# -*- coding: utf-8 -*-
"""
LAYOUT PREMIUM - INDICE GLI (QGIS 3.x)
Rodar em: Complementos > Terminal Python > Mostrar Editor > Abrir este arquivo > Executar.

O script:
  - encontra a camada do indice (nome comecando com "GLI") e a ortofoto ("ORTO");
  - calcula area mapeada, GLI medio e % de cada classe de vigor;
  - monta um layout A3 escuro com mapa, grade de coordenadas, norte, escala,
    cards de indicadores, grafico de barras por classe, escala de cores,
    mini-mapa da ortofoto RGB e rodape;
  - abre o layout no editor para voce ajustar e exportar (PDF/PNG).
"""
import math
import datetime
import numpy as np
from osgeo import gdal
from qgis.core import (
    QgsProject, QgsPrintLayout, QgsLayoutItemPage, QgsLayoutItemMap,
    QgsLayoutItemMapGrid, QgsLayoutItemLabel, QgsLayoutItemShape,
    QgsLayoutItemPicture, QgsLayoutItemScaleBar, QgsLayoutPoint,
    QgsLayoutSize, QgsLayoutMeasurement, QgsUnitTypes, QgsFillSymbol,
    QgsTextFormat, QgsRectangle, QgsRasterLayer,
)
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtCore import Qt
from qgis.utils import iface

# =================== CONFIGURE AQUI ===================
PREFIXO_INDICE = "GLI"      # nome da camada do indice comeca com...
PREFIXO_ORTO = "ORTO"       # nome da ortofoto comeca com...
TITULO = "Índice de Vegetação GLI"
KICKER = "MONITORAMENTO DE VEGETAÇÃO  ·  DRONE RGB"
AREA_NOME = "Área de exemplo"
DATA_VOO = "DD/MM/AAAA"
EMPRESA = "Nome da Empresa"
AUTOR = "Elaborado por: Seu Nome  ·  Assistente de Geoprocessamento"
NOME_LAYOUT = "GLI Premium"
FONTE = "Segoe UI"
CLASSES = ["Solo exposto", "Baixo vigor", "Vigor moderado",
           "Alto vigor", "Muito alto vigor"]

# Paleta (tema escuro)
BG = "#0d1611"
PANEL = "#14221a"
STROKE = "#24382b"
ACCENT = "#6fcf7f"
MUTED = "#93a89a"
WHITE = "#f2f5f3"
LINHA = "255,255,255,45"
# ======================================================

MM = QgsUnitTypes.LayoutMillimeters


def achar(prefixo):
    for lyr in QgsProject.instance().mapLayers().values():
        if isinstance(lyr, QgsRasterLayer) and lyr.name().upper().startswith(prefixo.upper()):
            return lyr
    return None


def br(x, d=2):
    s = f"{x:,.{d}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


gli = achar(PREFIXO_INDICE)
orto = achar(PREFIXO_ORTO)
if gli is None:
    raise Exception(f"Camada que começa com '{PREFIXO_INDICE}' não encontrada no projeto.")

# ---------------- ESTATISTICAS ----------------
ds = gdal.Open(gli.source())
banda = ds.GetRasterBand(1)
xs, ys = ds.RasterXSize, ds.RasterYSize
fator = max(1.0, max(xs, ys) / 3000.0)          # le reduzido p/ nao pesar
bx, by = max(1, int(xs / fator)), max(1, int(ys / fator))
arr = banda.ReadAsArray(0, 0, xs, ys, bx, by).astype("float64")
nd = banda.GetNoDataValue()
valido = np.isfinite(arr) & (np.abs(arr) <= 1.0)
if nd is not None:
    valido &= arr != nd
vals = arr[valido]
gt = ds.GetGeoTransform()
ds = None
if vals.size == 0:
    raise Exception("Nenhum pixel válido encontrado no índice.")

geografico = gli.crs().isGeographic()
area_ha = valido.mean() * xs * ys * abs(gt[1] * gt[5]) / 10000.0
media = float(np.mean(vals))

# Limites e cores vindos da simbologia atual da camada
fn = None
try:
    fn = gli.renderer().shader().rasterShaderFunction()
    vmin, vmax = fn.minimumValue(), fn.maximumValue()
except Exception:
    vmin, vmax = np.percentile(vals, [2, 98])
if vmax <= vmin:
    vmin, vmax = float(vals.min()), float(vals.max()) + 1e-9

PAL = ["#d7191c", "#fdae61", "#ffffbf", "#a6d96a", "#1a9641"]


def cor(v):
    if fn is not None:
        try:
            r = fn.shade(float(v))
            if r[0]:
                return QColor(r[1], r[2], r[3]).name()
        except Exception:
            pass
    t = (v - vmin) / (vmax - vmin)
    return PAL[int(min(4, max(0, t * 5)))]


idx = np.clip(np.floor((vals - vmin) / (vmax - vmin) * 5), 0, 4).astype(int)
pct = [100.0 * np.sum(idx == i) / vals.size for i in range(5)]

# ---------------- LAYOUT ----------------
proj = QgsProject.instance()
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


# Fundo
ret(0, 0, 420, 297, BG)

# Cabecalho
texto(KICKER, 18, 9, 250, 5, 7.5, ACCENT, True)
texto(TITULO, 18, 15, 260, 13, 22, WHITE, True)
texto(f"VOO  {DATA_VOO}", 282, 12, 120, 6, 10, WHITE, True, Qt.AlignRight)
texto(f"{AREA_NOME}  ·  {EMPRESA}", 282, 19, 120, 6, 8, MUTED, False, Qt.AlignRight)
ret(18, 31.6, 28, 0.9, ACCENT)
ret(46, 32, 356, 0.2, LINHA)

# Mapa principal (ajusta ao formato da area)
ext = QgsRectangle(gli.extent())
ext.scale(1.04)
RX, RY, RW, RH = 26, 40, 376, 152
a = ext.width() / ext.height()
if a >= RW / RH:
    mw, mh = RW, RW / a
else:
    mh, mw = RH, RH * a
mx, my = RX + (RW - mw) / 2, RY + (RH - mh) / 2
m = mapa(mx, my, mw, mh, [gli], ext)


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
    g.setAnnotationPrecision(4 if geografico else 0)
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

# Norte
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

# Escala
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

# Col 1 - cards de indicadores
kpis = [
    ("ÁREA MAPEADA", "n/d" if geografico else f"{br(area_ha, 2)} ha"),
    ("GLI MÉDIO", br(media, 3)),
    ("ALTO + MUITO ALTO VIGOR", f"{br(pct[3] + pct[4], 1)} %"),
]
th = (H0 - 2 * 3) / 3
for i, (rot, val) in enumerate(kpis):
    ty = Y0 + i * (th + 3)
    ret(18, ty, 86, th, PANEL, STROKE, 1.5)
    ret(18, ty + 3, 1.2, th - 6, ACCENT)
    texto(rot, 23, ty + 2.5, 78, 4, 6.5, MUTED, True)
    texto(val, 23, ty + 7, 78, 10, 16, WHITE, True)

# Col 2 - distribuicao por classe
ret(108, Y0, 122, H0, PANEL, STROKE, 1.5)
texto("DISTRIBUIÇÃO POR CLASSE", 112, Y0 + 3, 110, 5, 7, ACCENT, True)
maxp = max(pct) if max(pct) > 0 else 1
for i in range(5):
    yy = Y0 + 11 + i * 9.6
    c = cor(vmin + (i + 0.5) * (vmax - vmin) / 5)
    ret(112, yy + 1.5, 3.5, 3.5, c, None, 0.8)
    texto(CLASSES[i], 118, yy, 40, 6.5, 8, WHITE)
    ret(158, yy + 2, 50, 2.5, "255,255,255,25", None, 1.2)
    ret(158, yy + 2, max(0.6, 50 * pct[i] / maxp), 2.5, c, None, 1.2)
    texto(f"{br(pct[i], 1)}%", 210, yy, 16, 6.5, 8, WHITE, True, Qt.AlignRight)

# Col 3 - escala de cores + metodo
ret(234, Y0, 78, H0, PANEL, STROKE, 1.5)
texto("ESCALA DO ÍNDICE", 238, Y0 + 3, 70, 5, 7, ACCENT, True)
n = 50
for i in range(n):
    v = vmin + (i + 0.5) * (vmax - vmin) / n
    ret(238 + i * 70 / n, Y0 + 11, 70 / n + 0.05, 4, cor(v))
texto(br(vmin, 2), 238, Y0 + 16, 35, 5, 7, MUTED)
texto(br(vmax, 2), 273, Y0 + 16, 35, 5, 7, MUTED, False, Qt.AlignRight)
texto("MÉTODO", 238, Y0 + 24, 70, 5, 7, ACCENT, True)
texto("GLI = (2G − R − B) / (2G + R + B)\n"
      "Valores altos = mais vegetação verde.\n"
      "Sombras de nuvem podem reduzir o índice.",
      238, Y0 + 30, 70, 30, 7, WHITE, False, Qt.AlignLeft, Qt.AlignTop)

# Col 4 - mini-mapa da ortofoto
ret(316, Y0, 86, H0, PANEL, STROKE, 1.5)
texto("REFERÊNCIA  ·  ORTOMOSAICO RGB", 320, Y0 + 3, 78, 5, 7, ACCENT, True)
if orto is not None:
    mapa(320, Y0 + 9, 78, H0 - 13, [orto], ext)
else:
    texto("Ortofoto não encontrada no projeto", 320, Y0 + 25, 78, 8, 8, MUTED,
          False, Qt.AlignHCenter)

# Rodape
ret(18, 274, 384, 0.2, LINHA)
texto(AUTOR, 18, 277, 150, 6, 7.5, MUTED)
texto(f"SRC: {gli.crs().authid()}  ·  Fonte: ortomosaico de drone",
      150, 277, 120, 6, 7.5, MUTED, False, Qt.AlignHCenter)
texto("Gerado em " + datetime.date.today().strftime("%d/%m/%Y"),
      282, 277, 120, 6, 7.5, MUTED, False, Qt.AlignRight)

layout.refresh()
iface.openLayoutDesigner(layout)
print(f"Layout '{NOME_LAYOUT}' criado. Área: {br(area_ha, 2)} ha | GLI médio: {br(media, 3)}")
