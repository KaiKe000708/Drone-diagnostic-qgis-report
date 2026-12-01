# -*- coding: utf-8 -*-
"""
RELATORIO DE DIAGNOSTICO DE AREA POR DRONE (QGIS 3.x) - 7 PAGINAS A3
Rodar em: Complementos > Terminal Python > Mostrar Editor > Abrir > Executar.

Precisa no projeto: a ortofoto (ORTO...) e o indice GLI (GLI...).

Gera, sozinho:
  - COBERTURA_SOLO.tif (agora com classe "Sombra / indeterminado")
  - DIAGNOSTICO_AREA.gpkg (hexagonos, celulas prioritarias, zonas, pontos)
  - PONTOS_AMOSTRAGEM.csv (com coordenadas UTM e lat/lon)
  - Layout "Relatorio Diagnostico" com 7 paginas, exportado em PDF:
      1 Capa | 2 Resumo executivo | 3 Indice de vegetacao | 4 Cobertura do solo
      5 Grade hexagonal | 6 Zonas de manejo e amostragem | 7 Metodologia
Tudo e salvo na mesma pasta da ortofoto.
"""
import os
import math
import datetime
import numpy as np
from osgeo import gdal, ogr, osr
from qgis.core import (
    QgsProject, QgsPrintLayout, QgsLayoutItemPage, QgsLayoutItemMap,
    QgsLayoutItemMapGrid, QgsLayoutItemLabel, QgsLayoutItemShape,
    QgsLayoutItemPicture, QgsLayoutItemScaleBar, QgsLayoutPoint,
    QgsLayoutSize, QgsLayoutMeasurement, QgsUnitTypes, QgsFillSymbol,
    QgsMarkerSymbol, QgsTextFormat, QgsRectangle, QgsRasterLayer,
    QgsVectorLayer, QgsCategorizedSymbolRenderer, QgsRendererCategory,
    QgsSingleSymbolRenderer, QgsPalLayerSettings, QgsVectorLayerSimpleLabeling,
    QgsTextBufferSettings, QgsPalettedRasterRenderer, QgsLayoutExporter,
)
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtCore import Qt
from qgis.utils import iface

# =================== CONFIGURE AQUI ===================
PREFIXO_ORTO = "ORTO"
PREFIXO_GLI = "GLI"

AREA_NOME = "Área de exemplo"
DATA_VOO = "DD/MM/AAAA"
EMPRESA = "Nome da Empresa"
AUTOR = "Seu Nome"
CARGO = "Assistente de Geoprocessamento"
NOME_LAYOUT = "Relatório Diagnóstico"
FONTE = "Segoe UI"

# Classificacao
RESOLUCAO = 0.5          # m/pixel
JANELA = 3               # suavizacao fina (pixels)
LIMIAR_SOLO = 0.00       # GLI < isso = solo (ou sombra)
LIMIAR_ARVORE = 0.10     # GLI >= isso = arborea
JANELA_NUVEM = 41        # janela (pixels) para detectar sombra de nuvem (~20 m)
FATOR_NUVEM = 0.80       # brilho regional < 80% da mediana = sombra de nuvem
FATOR_ESCURO = 0.60      # brilho local < 60% da mediana = sombra de arvore

# Grade e zonas
HEX = 25.0               # largura do hexagono (m)
MIN_COBERTURA = 0.40     # descarta celulas de borda com pouca imagem
LIMIAR_CRITICO = 30.0    # % de solo para celula critica
BORDA_ANEIS = 2          # aneis de celulas da borda fora do ranking/amostragem
TOP_N = 5
SUAVIZAR_ZONAS = 2       # passadas de suavizacao das zonas

# Amostragem
HA_POR_PONTO = 3.0
MIN_PONTOS_ZONA = 5
MAX_PONTOS = 28

CLASSES = [  # (valor, nome, cor)
    (1, "Solo exposto", "#c8794a"),
    (2, "Vegetação rasteira", "#e2cf73"),
    (3, "Vegetação arbórea", "#2e8b3e"),
    (4, "Sombra / indeterminado", "#5d6875"),
]
VIGOR = ["Muito baixo", "Baixo", "Médio", "Alto", "Muito alto"]
PAL = ["#d7191c", "#fdae61", "#ffffbf", "#a6d96a", "#1a9641"]
ZONAS = [(1, "Zona 1 · Baixo vigor", "#e07a5f"),
         (2, "Zona 2 · Vigor médio", "#f2cc8f"),
         (3, "Zona 3 · Alto vigor", "#81b29a")]

BG = "#0d1611"
PANEL = "#14221a"
STROKE = "#24382b"
ACCENT = "#6fcf7f"
MUTED = "#93a89a"
WHITE = "#f2f5f3"
LINHA = "255,255,255,45"
# ======================================================

VIZ = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, -1), (-1, 1)]


def br(x, d=2):
    s = f"{x:,.{d}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def media_movel(a, k):
    """Media movel k x k ignorando NaN."""
    if k <= 1:
        return a
    p = k // 2
    v = np.pad(np.nan_to_num(a).astype("float64"), p)
    c = np.pad((~np.isnan(a)).astype("float64"), p)

    def caixa(x):
        s = np.pad(x.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        return s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k]

    return (caixa(v) / np.maximum(caixa(c), 1)).astype("float32")


def classificar(R, G, B, valido):
    den = 2 * G + R + B
    gli = np.full(R.shape, np.nan, dtype="float32")
    gli[valido] = (2 * G[valido] - R[valido] - B[valido]) / den[valido]
    bri = np.where(valido, (R + G + B) / 3.0, np.nan).astype("float32")
    gs = media_movel(gli, JANELA)
    med_b = float(np.nanmedian(bri))
    nuvem = valido & (media_movel(bri, JANELA_NUVEM) < FATOR_NUVEM * med_b)
    escuro = valido & (media_movel(bri, JANELA) < FATOR_ESCURO * med_b)
    baixo = valido & (gs < LIMIAR_SOLO)
    cls = np.zeros(R.shape, dtype="uint8")
    cls[baixo & ~(nuvem | escuro)] = 1
    cls[baixo & (nuvem | escuro)] = 4
    cls[valido & (gs >= LIMIAR_SOLO) & (gs < LIMIAR_ARVORE)] = 2
    cls[valido & (gs >= LIMIAR_ARVORE)] = 3
    return cls, gli, nuvem


def calcular_hex(cls, gli, nuvem, gt):
    """Estatisticas por hexagono. Retorna dict com arrays por celula mantida."""
    H, W = cls.shape
    xmin, ymax = gt[0], gt[3]
    ymin = ymax + H * gt[5]
    px_area = abs(gt[1] * gt[5])
    rr, cc = np.nonzero(cls > 0)
    px = xmin + (cc + 0.5) * gt[1]
    py = ymax + (rr + 0.5) * gt[5]
    s = HEX / math.sqrt(3)
    qf = (math.sqrt(3) / 3 * (px - xmin) - (py - ymin) / 3) / s
    rf = (2.0 / 3 * (py - ymin)) / s
    cx_, cz_ = qf, rf
    cy_ = -cx_ - cz_
    rx, ry, rz = np.round(cx_), np.round(cy_), np.round(cz_)
    dx, dy, dz = np.abs(rx - cx_), np.abs(ry - cy_), np.abs(rz - cz_)
    m1 = (dx > dy) & (dx > dz)
    m3 = ~m1 & ~(dy > dz)
    rx[m1] = -ry[m1] - rz[m1]
    rz[m3] = -rx[m3] - ry[m3]
    q = rx.astype(np.int64)
    r = rz.astype(np.int64)
    chave = (q - q.min()) * (r.max() - r.min() + 1) + (r - r.min())
    uk, inv = np.unique(chave, return_inverse=True)
    nh = len(uk)
    c = cls[rr, cc]
    gv = gli[rr, cc]
    nv = nuvem[rr, cc]
    n_tot = np.bincount(inv, minlength=nh).astype(float)
    pct = {v: 100 * np.bincount(inv, weights=(c == v), minlength=nh) / n_tot for v in (1, 2, 3, 4)}
    ok = np.isfinite(gv)
    g_med = (np.bincount(inv, weights=np.where(ok, gv, 0), minlength=nh)
             / np.maximum(np.bincount(inv, weights=ok, minlength=nh), 1))
    f_nuvem = np.bincount(inv, weights=nv, minlength=nh) / n_tot
    _, prim = np.unique(inv, return_index=True)
    hq, hr = q[prim], r[prim]
    cobertura = n_tot * px_area / (1.5 * math.sqrt(3) * s * s)
    k = cobertura >= MIN_COBERTURA
    return {
        "q": hq[k].astype(int), "r": hr[k].astype(int),
        "cx": (xmin + s * math.sqrt(3) * (hq + hr / 2.0))[k],
        "cy": (ymin + s * 1.5 * hr)[k],
        "solo": pct[1][k], "rast": pct[2][k], "arb": pct[3][k], "somb": pct[4][k],
        "gli": g_med[k], "sombra": f_nuvem[k] > 0.5,
        "cob": cobertura[k], "ha": (n_tot * px_area / 10000.0)[k], "s": s,
    }


def vizinhanca(hx):
    pos = {(int(a), int(b)): i for i, (a, b) in enumerate(zip(hx["q"], hx["r"]))}
    return [[pos[(int(a) + da, int(b) + db)] for da, db in VIZ if (int(a) + da, int(b) + db) in pos]
            for a, b in zip(hx["q"], hx["r"])]


def aneis_borda(viz, n_aneis):
    anel = {i: 1 for i, v in enumerate(viz) if len(v) < 6}
    frente = list(anel)
    for d in range(2, n_aneis + 1):
        nova = []
        for i in frente:
            for j in viz[i]:
                if j not in anel:
                    anel[j] = d
                    nova.append(j)
        frente = nova
    return anel


def classes_vigor(g):
    lo, hi = np.percentile(g, [2, 98])
    bordas = np.linspace(lo, hi, 6)
    return np.clip(np.digitize(g, bordas[1:-1]), 0, 4) + 1, bordas


def zonas_manejo(g, sombra, viz):
    base = np.nonzero(~sombra)[0]
    x = g[base] if len(base) >= 3 else g
    c = np.percentile(x, [16.7, 50, 83.3]).astype(float)
    for _ in range(100):
        lab = np.argmin(np.abs(x[:, None] - c[None, :]), axis=1)
        novo = np.array([x[lab == k].mean() if np.any(lab == k) else c[k] for k in range(3)])
        if np.allclose(novo, c):
            break
        c = novo
    c = np.sort(c)
    zona = np.where(sombra, 0, np.argmin(np.abs(g[:, None] - c[None, :]), axis=1) + 1)
    for _ in range(100):  # preenche sombra pelos vizinhos
        faltam = np.nonzero(zona == 0)[0]
        if len(faltam) == 0:
            break
        mudou = False
        for i in faltam:
            vs = [zona[j] for j in viz[i] if zona[j] > 0]
            if vs:
                zona[i] = max(set(vs), key=vs.count)
                mudou = True
        if not mudou:
            zona[faltam] = 2
            break
    for _ in range(SUAVIZAR_ZONAS):
        novo = zona.copy()
        for i in range(len(zona)):
            vs = [zona[j] for j in viz[i]] + [zona[i]]
            cont = {z: vs.count(z) for z in set(vs)}
            mx = max(cont.values())
            melhores = [z for z, n in cont.items() if n == mx]
            novo[i] = zona[i] if zona[i] in melhores else melhores[0]
        zona = novo
    return zona, c


def pontos_amostragem(hx, zona, anel):
    n_z = {}
    cand_z = {}
    for z in (1, 2, 3):
        cand = [i for i in range(len(zona)) if zona[i] == z and not hx["sombra"][i]
                and i not in anel and hx["cob"][i] >= 0.95 and hx["solo"][i] < 40]
        if not cand:
            cand = [i for i in range(len(zona)) if zona[i] == z]
        cand_z[z] = cand
        a = float(hx["ha"][zona == z].sum())
        n_z[z] = min(len(cand), max(MIN_PONTOS_ZONA, int(round(a / HA_POR_PONTO))))
    tot = sum(n_z.values())
    if tot > MAX_PONTOS:
        for z in n_z:
            n_z[z] = min(len(cand_z[z]), max(3, int(round(n_z[z] * MAX_PONTOS / tot))))
    pts = []
    for z in (1, 2, 3):
        cand = cand_z[z]
        if not cand or n_z[z] == 0:
            continue
        P = np.array([[hx["cx"][i], hx["cy"][i]] for i in cand])
        cen = P.mean(0)
        sel = [int(np.argmin(((P - cen) ** 2).sum(1)))]
        dmin = np.hypot(*(P - P[sel[0]]).T)
        while len(sel) < n_z[z]:
            k = int(np.argmax(dmin))
            sel.append(k)
            dmin = np.minimum(dmin, np.hypot(*(P - P[k]).T))
        for k, sid in enumerate(sel, start=1):
            pts.append((f"Z{z}-{k:02d}", z, float(P[sid][0]), float(P[sid][1])))
    return pts


# ========================== MAIN ==========================
proj = QgsProject.instance()
MM = QgsUnitTypes.LayoutMillimeters


def achar(prefixo):
    for lyr in proj.mapLayers().values():
        if isinstance(lyr, QgsRasterLayer) and lyr.name().upper().startswith(prefixo.upper()):
            return lyr
    return None


orto = achar(PREFIXO_ORTO)
gli_l = achar(PREFIXO_GLI)
if orto is None or gli_l is None:
    raise Exception("Preciso das camadas ORTO... e GLI... abertas no projeto.")
if orto.crs().isGeographic():
    raise Exception("A ortofoto está em graus. Reprojete para SIRGAS 2000 / UTM.")

for nome in ("COBERTURA_SOLO", "HEX_DIAGNOSTICO", "HEX_PRIORITARIAS",
             "ZONAS_MANEJO", "PONTOS_AMOSTRAGEM"):
    for l in proj.mapLayersByName(nome):
        proj.removeMapLayer(l.id())

pasta = os.path.dirname(orto.source().split("|")[0])
print("Lendo e reamostrando a ortofoto...")

# ---------- 1. ORTOFOTO 0,5 m ----------
src = gdal.Open(orto.source().split("|")[0])
res = max(RESOLUCAO, abs(src.GetGeoTransform()[1]))
nb = src.RasterCount
nd_o = src.GetRasterBand(1).GetNoDataValue()
is_byte = src.GetRasterBand(1).DataType == gdal.GDT_Byte
src = None
tmp = "/vsimem/orto_relatorio.tif"
gdal.Translate(tmp, orto.source().split("|")[0], xRes=res, yRes=res, resampleAlg="average",
               bandList=[1, 2, 3, 4] if nb >= 4 else [1, 2, 3])
ds = gdal.Open(tmp)
gt = ds.GetGeoTransform()
wkt = ds.GetProjection()
R = ds.GetRasterBand(1).ReadAsArray().astype("float32")
G = ds.GetRasterBand(2).ReadAsArray().astype("float32")
B = ds.GetRasterBand(3).ReadAsArray().astype("float32")
valido = (2 * G + R + B) > 0
if nd_o is not None:
    valido &= R != nd_o
if nb >= 4:
    valido &= ds.GetRasterBand(4).ReadAsArray() > 127
if is_byte:
    valido &= ~((R >= 250) & (G >= 250) & (B >= 250))
ds = None
gdal.Unlink(tmp)

print("Classificando cobertura do solo...")
cls, gli_px, nuvem = classificar(R, G, B, valido)
del R, G, B

px_ha = abs(gt[1] * gt[5]) / 10000.0
ha_cls = {v: float(np.sum(cls == v)) * px_ha for v, _, _ in CLASSES}
area_total = sum(ha_cls.values())
pct_cls = {v: 100 * h / area_total for v, h in ha_cls.items()}
gv = gli_px[valido]
gli_media = float(np.mean(gv))
gli_p2, gli_p98 = [float(x) for x in np.percentile(gv, [2, 98])]

caminho_cob = os.path.join(pasta, "COBERTURA_SOLO.tif")
out = gdal.GetDriverByName("GTiff").Create(caminho_cob, cls.shape[1], cls.shape[0], 1,
                                           gdal.GDT_Byte, options=["COMPRESS=LZW"])
out.SetGeoTransform(gt)
out.SetProjection(wkt)
ob = out.GetRasterBand(1)
ob.WriteArray(cls)
ob.SetNoDataValue(0)
ob.FlushCache()
out = None

# ---------- 2. HEXAGONOS, ZONAS, PONTOS ----------
print("Calculando grade hexagonal, zonas e pontos...")
hx = calcular_hex(cls, gli_px, nuvem, gt)
del cls, gli_px, nuvem
n = len(hx["gli"])
viz = vizinhanca(hx)
anel = aneis_borda(viz, BORDA_ANEIS)
classe, bordas = classes_vigor(hx["gli"])
candidatos = [i for i in range(n) if not hx["sombra"][i] and i not in anel and hx["cob"][i] >= 0.8]
candidatos.sort(key=lambda i: (-hx["solo"][i], hx["gli"][i]))
top = candidatos[:TOP_N]
criticas = [i for i in range(n) if not hx["sombra"][i] and i not in anel
            and hx["solo"][i] >= LIMIAR_CRITICO]
ha_crit = float(sum(hx["ha"][i] for i in criticas))
n_sombra = int(hx["sombra"].sum())
area_hex = float(hx["ha"].sum())
ha_vig = [float(hx["ha"][classe == v].sum()) for v in range(1, 6)]
n_vig = [int((classe == v).sum()) for v in range(1, 6)]

zona, centros = zonas_manejo(hx["gli"], hx["sombra"], viz)
ha_z = {z: float(hx["ha"][zona == z].sum()) for z in (1, 2, 3)}
gli_z = {z: float(np.mean(hx["gli"][(zona == z) & ~hx["sombra"]]))
         if np.any((zona == z) & ~hx["sombra"]) else float("nan") for z in (1, 2, 3)}
pts = pontos_amostragem(hx, zona, anel)
npts_z = {z: sum(1 for p in pts if p[1] == z) for z in (1, 2, 3)}

# ---------- 3. SALVAR VETORES + CSV ----------
gpkg = os.path.join(pasta, "DIAGNOSTICO_AREA.gpkg")
if os.path.exists(gpkg):
    try:
        os.remove(gpkg)
    except OSError:
        gpkg = os.path.join(pasta, f"DIAGNOSTICO_AREA_{datetime.datetime.now():%H%M%S}.gpkg")
srs = osr.SpatialReference()
srs.ImportFromWkt(wkt)
wgs = osr.SpatialReference()
wgs.ImportFromEPSG(4326)
for sr_ in (srs, wgs):
    try:
        sr_.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    except Exception:
        pass
ct = osr.CoordinateTransformation(srs, wgs)
dsV = ogr.GetDriverByName("GPKG").CreateDataSource(gpkg)
s_hex = hx["s"]


def hexagono(cx, cy):
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for k in range(7):
        ang = math.radians(60 * (k % 6) - 30)
        ring.AddPoint_2D(cx + s_hex * math.cos(ang), cy + s_hex * math.sin(ang))
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    return poly


def criar(nome, geom, campos):
    lyr = dsV.CreateLayer(nome, srs, geom)
    for c_, t_ in campos:
        lyr.CreateField(ogr.FieldDefn(c_, t_))
    return lyr


I, R_, S_ = ogr.OFTInteger, ogr.OFTReal, ogr.OFTString
lh = criar("hexagonos", ogr.wkbPolygon,
           [("id", I), ("classe", I), ("vigor", S_), ("zona", I), ("gli_med", R_),
            ("pct_solo", R_), ("pct_rast", R_), ("pct_arb", R_), ("pct_sombra", R_),
            ("area_ha", R_), ("sombra", I), ("borda", I), ("este", R_), ("norte", R_)])
for i in range(n):
    f = ogr.Feature(lh.GetLayerDefn())
    vals = {"id": i + 1, "classe": int(classe[i]), "vigor": VIGOR[int(classe[i]) - 1],
            "zona": int(zona[i]), "gli_med": round(float(hx["gli"][i]), 4),
            "pct_solo": round(float(hx["solo"][i]), 1), "pct_rast": round(float(hx["rast"][i]), 1),
            "pct_arb": round(float(hx["arb"][i]), 1), "pct_sombra": round(float(hx["somb"][i]), 1),
            "area_ha": round(float(hx["ha"][i]), 4), "sombra": int(hx["sombra"][i]),
            "borda": int(i in anel), "este": round(float(hx["cx"][i]), 1),
            "norte": round(float(hx["cy"][i]), 1)}
    for k_, v_ in vals.items():
        f.SetField(k_, v_)
    f.SetGeometry(hexagono(hx["cx"][i], hx["cy"][i]))
    lh.CreateFeature(f)

lp = criar("prioritarias", ogr.wkbPolygon, [("rank", I), ("id", I), ("pct_solo", R_), ("gli_med", R_)])
for k, i in enumerate(top, start=1):
    f = ogr.Feature(lp.GetLayerDefn())
    f.SetField("rank", k)
    f.SetField("id", i + 1)
    f.SetField("pct_solo", round(float(hx["solo"][i]), 1))
    f.SetField("gli_med", round(float(hx["gli"][i]), 4))
    f.SetGeometry(hexagono(hx["cx"][i], hx["cy"][i]))
    lp.CreateFeature(f)

lpt = criar("pontos", ogr.wkbPoint, [("ponto", S_), ("zona", I), ("este", R_),
                                     ("norte", R_), ("lat", R_), ("lon", R_)])
linhas_csv = ["ponto;zona;este;norte;latitude;longitude"]
for pid, z, x, y in pts:
    lon, lat = ct.TransformPoint(x, y)[:2]
    f = ogr.Feature(lpt.GetLayerDefn())
    for k_, v_ in (("ponto", pid), ("zona", z), ("este", round(x, 1)), ("norte", round(y, 1)),
                   ("lat", round(lat, 7)), ("lon", round(lon, 7))):
        f.SetField(k_, v_)
    g_ = ogr.Geometry(ogr.wkbPoint)
    g_.AddPoint_2D(x, y)
    f.SetGeometry(g_)
    lpt.CreateFeature(f)
    linhas_csv.append(f"{pid};{z};{br(x, 1).replace('.', '')};{br(y, 1).replace('.', '')};"
                      f"{br(lat, 7)};{br(lon, 7)}")
dsV = None
csv_path = os.path.join(pasta, "PONTOS_AMOSTRAGEM.csv")
try:
    with open(csv_path, "w", encoding="utf-8-sig") as fcsv:
        fcsv.write("\n".join(linhas_csv))
except OSError as e:
    print("CSV não salvo (arquivo aberto no Excel?):", e)

# ---------- 4. CAMADAS NO PROJETO ----------
cobl = QgsRasterLayer(caminho_cob, "COBERTURA_SOLO")
cobl.setRenderer(QgsPalettedRasterRenderer(
    cobl.dataProvider(), 1, [QgsPalettedRasterRenderer.Class(v, QColor(c), nm) for v, nm, c in CLASSES]))


def cat_renderer(campo, itens, contorno_igual=False):
    cats = []
    for v, nm, c in itens:
        sym = QgsFillSymbol.createSimple({
            "color": c, "outline_color": c if contorno_igual else BG,
            "outline_width": "0.1" if contorno_igual else "0.25"})
        cats.append(QgsRendererCategory(v, sym, nm))
    return QgsCategorizedSymbolRenderer(campo, cats)


hexl = QgsVectorLayer(f"{gpkg}|layername=hexagonos", "HEX_DIAGNOSTICO", "ogr")
hexl.setRenderer(cat_renderer("classe", [(v, VIGOR[v - 1], PAL[v - 1]) for v in range(1, 6)]))
zonl = QgsVectorLayer(f"{gpkg}|layername=hexagonos", "ZONAS_MANEJO", "ogr")
zonl.setRenderer(cat_renderer("zona", ZONAS, contorno_igual=True))
prio = QgsVectorLayer(f"{gpkg}|layername=prioritarias", "HEX_PRIORITARIAS", "ogr")
prio.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
    {"color": "0,0,0,0", "outline_color": "#ffffff", "outline_width": "0.7"})))
ptsl = QgsVectorLayer(f"{gpkg}|layername=pontos", "PONTOS_AMOSTRAGEM", "ogr")
ptsl.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple(
    {"name": "circle", "color": "#ffffff", "outline_color": BG, "outline_width": "0.4", "size": "2.4"})))


def fmt_texto(tam, cor_hex, negrito=False):
    f = QFont(FONTE)
    f.setBold(negrito)
    tf = QgsTextFormat()
    tf.setFont(f)
    tf.setSize(tam)
    tf.setSizeUnit(QgsUnitTypes.RenderPoints)
    tf.setColor(QColor(cor_hex))
    return tf


def rotular(lyr, campo, tam):
    try:
        pal = QgsPalLayerSettings()
        pal.fieldName = campo
        pal.enabled = True
        tf = fmt_texto(tam, WHITE, True)
        buf = QgsTextBufferSettings()
        buf.setEnabled(True)
        buf.setSize(0.8)
        buf.setColor(QColor(BG))
        tf.setBuffer(buf)
        pal.setFormat(tf)
        if lyr.geometryType() == 2:
            try:
                pal.placement = QgsPalLayerSettings.OverPoint
            except Exception:
                pass
        lyr.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        lyr.setLabelsEnabled(True)
    except Exception as e:
        print("Rótulos não aplicados:", e)


rotular(prio, "rank", 9)
rotular(ptsl, "ponto", 6)
for lyr in (cobl, zonl, hexl, prio, ptsl):
    proj.addMapLayer(lyr)

# ---------- 5. LAYOUT DE 7 PAGINAS ----------
print("Montando o relatório...")
N_PAG = 7
mgr = proj.layoutManager()
antigo = mgr.layoutByName(NOME_LAYOUT)
if antigo:
    mgr.removeLayout(antigo)
layout = QgsPrintLayout(proj)
layout.initializeDefaults()
layout.setName(NOME_LAYOUT)
pc = layout.pageCollection()
pc.page(0).setPageSize("A3", QgsLayoutItemPage.Landscape)
for _ in range(N_PAG - 1):
    pg_ = QgsLayoutItemPage(layout)
    pg_.setPageSize("A3", QgsLayoutItemPage.Landscape)
    pc.addPage(pg_)
try:
    pc.setPageStyleSymbol(QgsFillSymbol.createSimple({"color": BG, "outline_style": "no"}))
except Exception:
    pass
mgr.addLayout(layout)

PG = 0


def pos(item, x, y, w, h):
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(x, y, MM), True, False, PG)
    item.attemptResize(QgsLayoutSize(w, h, MM))
    return item


def ret(x, y, w, h, fill, stroke=None, raio=0):
    sh = QgsLayoutItemShape(layout)
    sh.setShapeType(QgsLayoutItemShape.Rectangle)
    props = {"color": fill, "outline_style": "no"}
    if stroke:
        props = {"color": fill, "outline_color": stroke, "outline_width": "0.25", "outline_style": "solid"}
    sh.setSymbol(QgsFillSymbol.createSimple(props))
    if raio:
        sh.setCornerRadius(QgsLayoutMeasurement(raio, MM))
    return pos(sh, x, y, w, h)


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
    return pos(lb, x, y, w, h)


def paragrafo(html, x, y, w, h, tam=8, cor_hex=WHITE):
    lb = QgsLayoutItemLabel(layout)
    try:
        lb.setMode(QgsLayoutItemLabel.ModeHtml)
        lb.setText(f'<div style="font-family:\'{FONTE}\'; font-size:{tam}pt; color:{cor_hex}; '
                   f'line-height:140%; background:transparent;">{html}</div>')
    except Exception:
        import re
        lb.setText(re.sub("<[^>]+>", "", html.replace("<br>", "\n")))
        lb.setTextFormat(fmt_texto(tam, cor_hex))
    lb.setMargin(0)
    lb.setVAlign(Qt.AlignTop)
    return pos(lb, x, y, w, h)


def mapa(x, y, w, h, camadas, ext, grade=False):
    m = QgsLayoutItemMap(layout)
    pos(m, x, y, w, h)
    m.setCrs(camadas[-1].crs())
    m.setLayers(camadas)
    m.setKeepLayerSet(True)
    m.setBackgroundColor(QColor(BG))
    m.zoomToExtent(ext)
    m.setFrameEnabled(True)
    m.setFrameStrokeColor(QColor(255, 255, 255, 50))
    m.setFrameStrokeWidth(QgsLayoutMeasurement(0.3, MM))
    if grade:
        try:
            g = QgsLayoutItemMapGrid("Grade", m)
            m.grids().addGrid(g)
            g.setStyle(QgsLayoutItemMapGrid.Cross)
            g.setCrossLength(1.5)
            v = ext.width() / 6
            mag = 10 ** math.floor(math.log10(v))
            iv = next(k * mag for k in (1, 2, 2.5, 5, 10) if k * mag >= v)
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
    return m


def norte_escala(m, x, y, w, h):
    try:
        na = QgsLayoutItemPicture(layout)
        pos(na, x + w - 12, y + 3, 8, 12)
        na.setPicturePath(":/images/north_arrows/layout_default_north_arrow.svg")
        na.setSvgFillColor(QColor(WHITE))
        na.setSvgStrokeColor(QColor(WHITE))
        na.setLinkedMap(m)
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
        sb.attemptMove(QgsLayoutPoint(x + 4, y + 4, MM), True, False, PG)
    except Exception as e:
        print("Escala não aplicada:", e)


def texto_sobre(cor_hex):
    c = QColor(cor_hex)
    return BG if (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) > 150 else WHITE


def cabecalho(num, kicker, titulo):
    ret(0, 0, 420, 297, BG)
    texto(f"{num:02d}  ·  {kicker}", 18, 9, 250, 5, 7.5, ACCENT, True)
    texto(titulo, 18, 15, 260, 13, 22, WHITE, True)
    texto(f"VOO  {DATA_VOO}", 282, 12, 120, 6, 10, WHITE, True, Qt.AlignRight)
    texto(f"{AREA_NOME}  ·  {EMPRESA}", 222, 19, 180, 6, 8, MUTED, False, Qt.AlignRight)
    ret(18, 31.6, 28, 0.9, ACCENT)
    ret(46, 32, 356, 0.2, LINHA)


def rodape():
    ret(18, 274, 384, 0.2, LINHA)
    texto(f"Elaborado por: {AUTOR}  ·  {CARGO}", 18, 277, 170, 6, 7.5, MUTED)
    texto(f"SRC: {cobl.crs().authid()}  ·  Fonte: ortomosaico de drone RGB",
          150, 277, 120, 6, 7.5, MUTED, False, Qt.AlignHCenter)
    texto(f"Página {PG + 1} de {N_PAG}", 282, 277, 120, 6, 7.5, MUTED, False, Qt.AlignRight)


def area_mapa(ext, RX=26, RY=40, RW=376, RH=152):
    a = ext.width() / ext.height()
    if a >= RW / RH:
        mw, mh = RW, RW / a
    else:
        mh, mw = RH, RH * a
    return RX + (RW - mw) / 2, RY + (RH - mh) / 2, mw, mh


def mapa_principal(camadas):
    x, y, w, h = area_mapa(EXT)
    m = mapa(x, y, w, h, camadas, EXT, grade=True)
    norte_escala(m, x, y, w, h)
    return m


def card(x, y, w, h, rotulo, valor, sub, cor_):
    ret(x, y, w, h, PANEL, STROKE, 1.5)
    ret(x, y, w, 1.2, cor_)
    texto(rotulo, x + 4, y + 4, w - 8, 4, 6.5, MUTED, True)
    texto(valor, x + 4, y + 10, w - 8, 12, 17, WHITE, True)
    if sub:
        texto(sub, x + 4, y + 25, w - 8, 6, 7.5, cor_, True)


def painel(x, y, w, h, titulo):
    ret(x, y, w, h, PANEL, STROKE, 1.5)
    texto(titulo, x + 4, y + 3, w - 8, 5, 7, ACCENT, True)


def barra(x, y, w, itens):
    bx = x
    tot = sum(v for v, _ in itens) or 1
    for v, c in itens:
        ww = w * v / tot
        if ww > 0.05:
            ret(bx, y, ww, 7, c)
            if ww > 12:
                texto(f"{br(100 * v / tot, 0)}%", bx, y, ww, 7, 7, texto_sobre(c), True, Qt.AlignHCenter)
        bx += ww


EXT = QgsRectangle(cobl.extent())
EXT.scale(1.04)
Y0, H0 = 204, 64

# ----- cores do GLI a partir da simbologia atual -----
fn = None
try:
    fn = gli_l.renderer().shader().rasterShaderFunction()
    vmin, vmax = fn.minimumValue(), fn.maximumValue()
except Exception:
    vmin, vmax = gli_p2, gli_p98


def cor_gli(v):
    if fn is not None:
        try:
            r_ = fn.shade(float(v))
            if r_[0]:
                return QColor(r_[1], r_[2], r_[3]).name()
        except Exception:
            pass
    t = (v - vmin) / (vmax - vmin) if vmax > vmin else 0.5
    return PAL[int(min(4, max(0, t * 5)))]


# ===== PAGINA 1 - CAPA =====
PG = 0
ret(0, 0, 420, 297, BG)
texto("RELATÓRIO TÉCNICO  ·  GEOPROCESSAMENTO", 18, 24, 250, 6, 8, ACCENT, True)
texto("Diagnóstico de Área por Drone", 18, 31, 280, 18, 32, WHITE, True)
texto(f"{AREA_NOME}  ·  Levantamento aerofotogramétrico RGB", 18, 50, 280, 7, 11, MUTED)
ret(18, 61, 40, 1.2, ACCENT)
for k, (rot, val) in enumerate([("DATA DO VOO", DATA_VOO), ("EMPRESA", EMPRESA),
                                ("ELABORADO POR", f"{AUTOR}  ·  {CARGO}"),
                                ("EMISSÃO", datetime.date.today().strftime("%d/%m/%Y"))]):
    texto(rot, 262, 24 + k * 10, 140, 4, 6.5, MUTED, True, Qt.AlignRight)
    texto(val, 202, 28 + k * 10, 200, 5, 8.5, WHITE, False, Qt.AlignRight)
xm, ym, wm, hm = area_mapa(EXT, 18, 74, 384, 172)
mapa(xm, ym, wm, hm, [orto], EXT)
sumario = ["01 Capa", "02 Resumo executivo", "03 Índice de vegetação", "04 Cobertura do solo",
           "05 Grade hexagonal", "06 Zonas e amostragem", "07 Metodologia"]
ret(18, 252, 384, 0.2, LINHA)
for k, item in enumerate(sumario):
    texto(item, 18 + k * 54.9, 256, 54, 6, 7.5, WHITE if k else ACCENT, k == 0)
ret(18, 274, 384, 0.2, LINHA)
texto(f"{EMPRESA}  ·  Setor de Geoprocessamento", 18, 277, 200, 6, 7.5, MUTED)
texto(f"Página 1 de {N_PAG}", 282, 277, 120, 6, 7.5, MUTED, False, Qt.AlignRight)

# ===== PAGINA 2 - RESUMO EXECUTIVO =====
PG = 1
cabecalho(2, "RESUMO EXECUTIVO", "Principais números e constatações")
kpis = [
    ("ÁREA MAPEADA", f"{br(area_total)} ha", ACCENT),
    ("GLI MÉDIO", br(gli_media, 3), ACCENT),
    ("SOLO EXPOSTO", f"{br(ha_cls[1])} ha", CLASSES[0][2]),
    ("VEG. RASTEIRA", f"{br(ha_cls[2])} ha", CLASSES[1][2]),
    ("VEG. ARBÓREA", f"{br(ha_cls[3])} ha", CLASSES[2][2]),
    ("SOMBRA / INDET.", f"{br(ha_cls[4])} ha", CLASSES[3][2]),
    ("CÉLULAS CRÍTICAS", f"{len(criticas)}", PAL[0]),
    ("PONTOS DE SOLO", f"{len(pts)}", ACCENT),
]
kw, kh = (192 - 9) / 4, 27
for k, (rot, val, c) in enumerate(kpis):
    kx = 18 + (k % 4) * (kw + 3)
    ky = 40 + (k // 4) * (kh + 3)
    ret(kx, ky, kw, kh, PANEL, STROKE, 1.5)
    ret(kx, ky, kw, 1.2, c)
    texto(rot, kx + 3.5, ky + 4, kw - 7, 4, 6, MUTED, True)
    texto(val, kx + 3.5, ky + 10, kw - 7, 11, 14, WHITE, True)

z_baixo = ha_z[1]
achados = [
    f"A área mapeada soma <b>{br(area_total)} ha</b>, com predomínio de vegetação rasteira "
    f"(<b>{br(pct_cls[2], 1)}%</b>).",
    f"Foram identificados <b>{br(ha_cls[1])} ha de solo exposto</b> ({br(pct_cls[1], 1)}%), "
    f"incluindo estradas, carreadores e manchas internas.",
    f"A vegetação arbórea ocupa <b>{br(ha_cls[3])} ha</b> ({br(pct_cls[3], 1)}%), entre faixas "
    f"contínuas e árvores isoladas.",
    f"<b>{br(ha_cls[4])} ha</b> estão sob sombra (nuvem ou árvores) e foram tratados como "
    f"indeterminados, sem inflar o solo exposto.",
    f"A grade de {int(HEX)} m apontou <b>{len(criticas)} células críticas internas</b> "
    f"(≥ {int(LIMIAR_CRITICO)}% de solo), somando {br(ha_crit)} ha.",
    f"A zona de <b>baixo vigor</b> ocupa {br(z_baixo)} ha "
    f"({br(100 * z_baixo / area_hex, 1)}% da área em grade).",
]
recom = [
    "Vistoriar em campo as 5 células prioritárias (página 05).",
    f"Coletar solo nos <b>{len(pts)} pontos</b> georreferenciados, separando as amostras por zona "
    f"(página 06 e arquivo PONTOS_AMOSTRAGEM.csv).",
    "Vetorizar estradas, carreadores e vegetação nativa para calcular a área útil plantável.",
    "Verificar se o processamento do voo gerou MDS, para análises de declividade e erosão.",
    "Em novos voos, priorizar céu limpo ou sensor multiespectral (NDVI real).",
]
painel(18, 102, 192, 92, "PRINCIPAIS CONSTATAÇÕES")
paragrafo("<br>".join(f"• {a}" for a in achados), 22, 110, 184, 82, 8.5)
painel(18, 198, 192, 70, "RECOMENDAÇÕES")
paragrafo("<br>".join(f"{k}. {a}" for k, a in enumerate(recom, 1)), 22, 206, 184, 60, 8.5)

for k, (rot, camadas) in enumerate([("ÍNDICE GLI", [gli_l]), ("COBERTURA DO SOLO", [cobl]),
                                    ("ZONAS DE MANEJO", [ptsl, zonl])]):
    ty = 40 + k * 76.5
    ret(216, ty, 186, 73, PANEL, STROKE, 1.5)
    texto(rot, 220, ty + 3, 120, 5, 7, ACCENT, True)
    xm, ym, wm, hm = area_mapa(EXT, 220, ty + 9, 178, 61)
    mapa(xm, ym, wm, hm, camadas, EXT)
rodape()

# ===== PAGINA 3 - GLI =====
PG = 2
cabecalho(3, "ÍNDICE DE VEGETAÇÃO", "Índice de Vegetação GLI")
mapa_principal([gli_l])
cw = (190 - 8) / 3
card(18, Y0, cw, 38, "GLI MÉDIO", br(gli_media, 3), "média da área", ACCENT)
card(18 + cw + 4, Y0, cw, 38, "AMPLITUDE P2 – P98", f"{br(gli_p2, 2)} a {br(gli_p98, 2)}",
     "variação típica", ACCENT)
card(18 + 2 * (cw + 4), Y0, cw, 38, "ÁREA ANALISADA", f"{br(area_total)} ha", "pixels válidos", ACCENT)
texto("ESCALA DE CORES DO MAPA", 18, Y0 + 42, 190, 4, 6.5, MUTED, True)
for k in range(60):
    v = vmin + (k + 0.5) * (vmax - vmin) / 60
    ret(18 + k * 190 / 60, Y0 + 48, 190 / 60 + 0.05, 5, cor_gli(v))
texto(f"{br(vmin, 2)}  ·  menos verde", 18, Y0 + 55, 95, 5, 7, MUTED)
texto(f"mais verde  ·  {br(vmax, 2)}", 113, Y0 + 55, 95, 5, 7, MUTED, False, Qt.AlignRight)
painel(212, Y0, 100, H0, "COMO LER ESTE MAPA")
paragrafo("O <b>GLI</b> (Green Leaf Index) mede a proporção de verde na imagem RGB: "
          "<b>(2G − R − B) / (2G + R + B)</b>.<br>Tons verdes indicam vegetação verde e ativa; "
          "tons vermelhos indicam solo, palha seca ou sombra.<br>É um índice do visível: indica "
          "cobertura verde, não substitui o NDVI.", 216, Y0 + 10, 92, 52, 7.5)
painel(316, Y0, 86, H0, "REFERÊNCIA  ·  ORTOMOSAICO RGB")
xm, ym, wm, hm = area_mapa(EXT, 320, Y0 + 9, 78, H0 - 13)
mapa(xm, ym, wm, hm, [orto], EXT)
rodape()

# ===== PAGINA 4 - COBERTURA =====
PG = 3
cabecalho(4, "COBERTURA DO SOLO", "Cobertura do Solo")
mapa_principal([cobl])
cw = (190 - 9) / 4
for k, (v, nm, c) in enumerate(CLASSES):
    cx = 18 + k * (cw + 3)
    ret(cx, Y0, cw, 38, PANEL, STROKE, 1.5)
    ret(cx, Y0, cw, 1.2, c)
    texto(nm.upper(), cx + 3.5, Y0 + 4, cw - 7, 4, 5.8, MUTED, True)
    texto(f"{br(ha_cls[v])} ha", cx + 3.5, Y0 + 10, cw - 7, 12, 14, WHITE, True)
    texto(f"{br(pct_cls[v], 1)} % da área", cx + 3.5, Y0 + 25, cw - 7, 6, 7.5, c, True)
texto("PROPORÇÃO DA ÁREA", 18, Y0 + 42, 190, 4, 6.5, MUTED, True)
barra(18, Y0 + 48, 190, [(ha_cls[v], c) for v, _, c in CLASSES])
texto(f"Total mapeado: {br(area_total)} ha", 18, Y0 + 57, 190, 6, 7.5, WHITE)
painel(212, Y0, 100, H0, "QUADRO DE ÁREAS")
texto("Classe", 216, Y0 + 10, 50, 5, 6.5, MUTED, True)
texto("Área (ha)", 262, Y0 + 10, 22, 5, 6.5, MUTED, True, Qt.AlignRight)
texto("%", 290, Y0 + 10, 18, 5, 6.5, MUTED, True, Qt.AlignRight)
ret(216, Y0 + 16, 92, 0.2, LINHA)
for k, (v, nm, c) in enumerate(CLASSES):
    ry = Y0 + 18 + k * 7
    ret(216, ry + 1.5, 3, 3, c, None, 0.6)
    texto(nm, 221, ry, 45, 6, 7, WHITE)
    texto(br(ha_cls[v]), 262, ry, 22, 6, 7, WHITE, False, Qt.AlignRight)
    texto(br(pct_cls[v], 1), 290, ry, 18, 6, 7, WHITE, False, Qt.AlignRight)
ret(216, Y0 + 47, 92, 0.2, LINHA)
texto("Total", 216, Y0 + 48.5, 45, 6, 7, WHITE, True)
texto(br(area_total), 262, Y0 + 48.5, 22, 6, 7, WHITE, True, Qt.AlignRight)
texto("100,0", 290, Y0 + 48.5, 18, 6, 7, WHITE, True, Qt.AlignRight)
texto(f"Limiares GLI: solo < {br(LIMIAR_SOLO, 2)}; arbórea ≥ {br(LIMIAR_ARVORE, 2)}  ·  {br(res, 2)} m",
      216, Y0 + 56, 92, 5, 6, MUTED)
painel(316, Y0, 86, H0, "REFERÊNCIA  ·  ORTOMOSAICO RGB")
xm, ym, wm, hm = area_mapa(EXT, 320, Y0 + 9, 78, H0 - 13)
mapa(xm, ym, wm, hm, [orto], EXT)
rodape()

# ===== PAGINA 5 - HEXAGONAL =====
PG = 4
cabecalho(5, f"GRADE DE {int(HEX)} m", "Diagnóstico em Grade Hexagonal")
mapa_principal([prio, hexl])
cw = (190 - 8) / 3
card(18, Y0, cw, 38, "CÉLULAS ANALISADAS", f"{n}", f"hexágonos de {int(HEX)} m", ACCENT)
card(18 + cw + 4, Y0, cw, 38, "ÁREA EM GRADE", f"{br(area_hex)} ha",
     f"GLI médio {br(float(np.mean(hx['gli'])), 3)}", ACCENT)
card(18 + 2 * (cw + 4), Y0, cw, 38, "CÉLULAS CRÍTICAS", f"{len(criticas)}",
     f"{br(ha_crit)} ha internos ≥ {int(LIMIAR_CRITICO)}% solo", PAL[0])
texto("DISTRIBUIÇÃO DO VIGOR  ·  % DA ÁREA", 18, Y0 + 42, 190, 4, 6.5, MUTED, True)
barra(18, Y0 + 48, 190, [(ha_vig[v], PAL[v]) for v in range(5)])
texto(f"{n_sombra} células sob sombra de nuvem e as bordas ficam fora do ranking",
      18, Y0 + 57, 190, 6, 7, MUTED)
painel(212, Y0, 100, H0, "CLASSES DE VIGOR")
for t, dx_, w_, al in [("Classe", 4, 30, Qt.AlignLeft), ("GLI médio", 38, 28, Qt.AlignLeft),
                       ("Células", 64, 14, Qt.AlignRight), ("ha", 80, 16, Qt.AlignRight)]:
    texto(t, 212 + dx_, Y0 + 10, w_, 5, 6.5, MUTED, True, al)
ret(216, Y0 + 16, 92, 0.2, LINHA)
for v in range(5):
    ry = Y0 + 18 + v * 7.5
    faixa = ("< " + br(bordas[1], 3) if v == 0 else "≥ " + br(bordas[4], 3) if v == 4
             else f"{br(bordas[v], 3)} – {br(bordas[v + 1], 3)}")
    ret(216, ry + 1.6, 3, 3, PAL[v], None, 0.6)
    texto(VIGOR[v], 221, ry, 30, 6, 7, WHITE)
    texto(faixa, 250, ry, 28, 6, 6.5, MUTED)
    texto(str(n_vig[v]), 276, ry, 14, 6, 7, WHITE, False, Qt.AlignRight)
    texto(br(ha_vig[v]), 292, ry, 16, 6, 7, WHITE, False, Qt.AlignRight)
painel(316, Y0, 86, H0, "PRIORIDADE DE VISTORIA")
heads = [("#", 0, 5, Qt.AlignLeft), ("Este (m)", 6, 21, Qt.AlignRight),
         ("Norte (m)", 28, 24, Qt.AlignRight), ("Solo", 53, 12, Qt.AlignRight),
         ("GLI", 66, 12, Qt.AlignRight)]
for t, dx_, w_, al in heads:
    texto(t, 320 + dx_, Y0 + 10, w_, 5, 6.5, MUTED, True, al)
ret(320, Y0 + 16, 78, 0.2, LINHA)
for k, i in enumerate(top):
    ry = Y0 + 18 + k * 7.5
    vals = [str(k + 1), f"{hx['cx'][i]:.0f}", f"{hx['cy'][i]:.0f}",
            f"{br(hx['solo'][i], 0)}%", br(hx['gli'][i], 3)]
    for t, (_, dx_, w_, al) in zip(vals, heads):
        texto(t, 320 + dx_, ry, w_, 6, 7, WHITE, t == vals[0], al)
texto("Centro da célula  ·  destacadas no mapa", 320, Y0 + 57, 78, 5, 6, MUTED)
rodape()

# ===== PAGINA 6 - ZONAS E AMOSTRAGEM =====
PG = 5
cabecalho(6, "ZONAS DE MANEJO E AMOSTRAGEM", "Zonas de Manejo e Pontos de Solo")
mapa_principal([ptsl, zonl])
cw = (190 - 8) / 3
for k, (z, nm, c) in enumerate(ZONAS):
    cx = 18 + k * (cw + 4)
    ret(cx, Y0, cw, H0, PANEL, STROKE, 1.5)
    ret(cx, Y0, cw, 1.2, c)
    texto(nm.upper(), cx + 4, Y0 + 4, cw - 8, 4, 6.5, MUTED, True)
    texto(f"{br(ha_z[z])} ha", cx + 4, Y0 + 10, cw - 8, 12, 17, WHITE, True)
    texto(f"{br(100 * ha_z[z] / area_hex, 1)} % da área em grade", cx + 4, Y0 + 25, cw - 8, 6, 7.5, c, True)
    ret(cx + 4, Y0 + 34, cw - 8, 0.2, LINHA)
    texto("GLI médio", cx + 4, Y0 + 37, 30, 6, 7, MUTED)
    texto(br(gli_z[z], 3), cx + 30, Y0 + 37, cw - 34, 6, 7, WHITE, True, Qt.AlignRight)
    texto("Pontos de coleta", cx + 4, Y0 + 44, 30, 6, 7, MUTED)
    texto(str(npts_z[z]), cx + 30, Y0 + 44, cw - 34, 6, 7, WHITE, True, Qt.AlignRight)
    texto("Centro do grupo (GLI)", cx + 4, Y0 + 51, 34, 6, 7, MUTED)
    texto(br(centros[z - 1], 3), cx + 30, Y0 + 51, cw - 34, 6, 7, WHITE, True, Qt.AlignRight)
painel(212, Y0, 190, H0, "PONTOS DE AMOSTRAGEM DE SOLO  ·  UTM (m)")
LIN = 7
for b in range(4):
    bx_ = 216 + b * 46.5
    for t, dx_, w_, al in [("Ponto", 0, 12, Qt.AlignLeft), ("Este", 12, 15, Qt.AlignRight),
                           ("Norte", 28, 16, Qt.AlignRight)]:
        texto(t, bx_ + dx_, Y0 + 10, w_, 4, 6, MUTED, True, al)
ret(216, Y0 + 15, 182, 0.2, LINHA)
for k, (pid, z, x, y) in enumerate(pts[:LIN * 4]):
    b, l_ = divmod(k, LIN)
    bx_ = 216 + b * 46.5
    ry = Y0 + 16.5 + l_ * 5.6
    texto(pid, bx_, ry, 12, 5, 6.5, dict((zz, cc) for zz, _, cc in ZONAS)[z], True)
    texto(f"{x:.0f}", bx_ + 12, ry, 15, 5, 6.5, WHITE, False, Qt.AlignRight)
    texto(f"{y:.0f}", bx_ + 28, ry, 16, 5, 6.5, WHITE, False, Qt.AlignRight)
extra = "" if len(pts) <= LIN * 4 else f"  ·  +{len(pts) - LIN * 4} pontos no CSV"
texto(f"Lista completa com latitude/longitude em PONTOS_AMOSTRAGEM.csv{extra}",
      216, Y0 + 57, 182, 5, 6, MUTED)
rodape()

# ===== PAGINA 7 - METODOLOGIA =====
PG = 6
cabecalho(7, "METODOLOGIA", "Metodologia, limitações e próximas etapas")
blocos = [
    ("DADOS", f"Ortomosaico RGB de drone, voo em {DATA_VOO}. Processamento em QGIS com scripts "
              f"Python (GDAL/NumPy). Sistema de referência {cobl.crs().authid()}."),
    ("ÍNDICE GLI", "Green Leaf Index = (2G − R − B) / (2G + R + B), calculado na resolução original "
                   "para o mapa e reamostrado a " + br(res, 2) + " m para as estatísticas."),
    ("COBERTURA DO SOLO", f"GLI suavizado ({JANELA}×{JANELA} pixels). Solo: GLI &lt; {br(LIMIAR_SOLO, 2)}; "
                          f"arbórea: GLI ≥ {br(LIMIAR_ARVORE, 2)}; rasteira: intermediário. Pixels de "
                          f"GLI baixo em áreas escuras (sombra de nuvem ou de árvore) vão para "
                          f"'Sombra / indeterminado'."),
    ("GRADE HEXAGONAL", f"Hexágonos de {int(HEX)} m com GLI médio e % de cada classe. Vigor em 5 "
                        f"classes de intervalo igual entre P2 e P98. Células com menos de "
                        f"{int(MIN_COBERTURA * 100)}% de imagem foram descartadas."),
    ("ZONAS DE MANEJO", f"Agrupamento k-means (3 grupos) do GLI médio das células, com "
                        f"{SUAVIZAR_ZONAS} passadas de suavização pela vizinhança. Células sob sombra "
                        f"recebem a zona predominante das vizinhas."),
    ("AMOSTRAGEM DE SOLO", f"Cerca de 1 ponto a cada {br(HA_POR_PONTO, 1)} ha (mínimo "
                           f"{MIN_PONTOS_ZONA} por zona), distribuídos por máxima distância entre si, "
                           f"fora de bordas, estradas e sombras."),
    ("LIMITAÇÕES", "Índice do visível: não substitui o NDVI. Classificação por limiares: pode "
                   "confundir capim muito verde com arbustos. Sombras reduzem o GLI. Áreas são "
                   "estimativas da imagem e devem ser validadas em campo."),
    ("PRÓXIMAS ETAPAS", "Vetorizar estradas e vegetação nativa (área útil plantável); usar o MDS do "
                        "voo para declividade e erosão; classificação supervisionada com amostras de "
                        "campo; repetir o voo para comparação temporal."),
]
for k, (tit, corpo) in enumerate(blocos):
    col, lin = k % 2, k // 2
    bx_ = 18 + col * 194
    by_ = 40 + lin * 58
    painel(bx_, by_, 190, 54, tit)
    paragrafo(corpo, bx_ + 4, by_ + 10, 182, 42, 8.5)
rodape()

# ---------- 6. EXPORTAR PDF ----------
layout.refresh()
pdf = os.path.join(pasta, "Relatorio_Diagnostico_Area.pdf")
try:
    exp = QgsLayoutExporter(layout)
    r_ = exp.exportToPdf(pdf, QgsLayoutExporter.PdfExportSettings())
    print("PDF exportado:" if r_ == QgsLayoutExporter.Success else "Falha ao exportar PDF:", pdf)
except Exception as e:
    print("PDF não exportado (exporte pelo editor):", e)
iface.openLayoutDesigner(layout)

print("\n===== RESUMO =====")
for v, nm, _ in CLASSES:
    print(f"  {nm:<24} {br(ha_cls[v]):>8} ha  {br(pct_cls[v], 1):>5} %")
print(f"  Células: {n} | críticas internas: {len(criticas)} | sombra: {n_sombra}")
for z, nm, _ in ZONAS:
    print(f"  {nm:<24} {br(ha_z[z]):>8} ha  pontos: {npts_z[z]}")
print(f"Arquivos em: {pasta}")
