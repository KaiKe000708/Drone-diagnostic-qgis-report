# Metodologia

## 1. Índice de vegetação: GLI

O **Green Leaf Index** usa só as bandas do visível:

```
GLI = (2G − R − B) / (2G + R + B)
```

- Varia de −1 a 1. Valores altos indicam mais verde (vegetação ativa); valores baixos indicam solo, palha seca ou sombra.
- Foi escolhido em vez do VARI porque é mais estável (o denominador raramente se aproxima de zero).
- **Não é NDVI.** O NDVI precisa da banda do infravermelho próximo, que câmeras RGB não têm.

O mapa usa o GLI na resolução original. Para as estatísticas, a ortofoto é **reamostrada para 0,5 m** pela média dos pixels, o que deixa o cálculo leve e não altera de forma relevante as áreas em hectares.

## 2. Cobertura do solo

1. GLI calculado a 0,5 m e suavizado com média móvel 3×3 (1,5 m), para reduzir ruído.
2. Classes por limiar:
   - `GLI < LIMIAR_SOLO` → **solo exposto**
   - `LIMIAR_SOLO ≤ GLI < LIMIAR_ARVORE` → **vegetação rasteira**
   - `GLI ≥ LIMIAR_ARVORE` → **vegetação arbórea**
3. **Tratamento de sombra** (só no script 04):
   - *Sombra de nuvem:* brilho médio numa janela de ~20 m abaixo de `FATOR_NUVEM` × mediana da área.
   - *Sombra de árvore:* brilho local (1,5 m) abaixo de `FATOR_ESCURO` × mediana.
   - Pixels com GLI baixo **e** em sombra vão para **"Sombra / indeterminado"**, em vez de solo exposto.
4. Área de cada classe = número de pixels × área do pixel.

## 3. Grade hexagonal

- Hexágonos de largura `HEX` (padrão 25 m), calculados em coordenadas axiais. Cada pixel é atribuído ao hexágono mais próximo por arredondamento cúbico, sem precisar criar a grade antes.
- Por célula: GLI médio, % de cada classe de cobertura, área e fração sob sombra de nuvem.
- Células com menos de `MIN_COBERTURA` de imagem (bordas) são descartadas.
- **Vigor:** 5 classes de intervalo igual entre os percentis 2 e 98 do GLI médio das células.
- **Células críticas:** % de solo ≥ `LIMIAR_CRITICO`, fora de sombra e fora das bordas.
- **Ranking de vistoria:** células críticas ordenadas por % de solo, excluindo os `BORDA_ANEIS` anéis de células junto ao limite da área (onde normalmente estão as estradas).

## 4. Zonas de manejo

- **k-means com 3 grupos** sobre o GLI médio das células que não estão sob sombra.
- Células sob sombra recebem a zona predominante entre as vizinhas.
- Suavização por vizinhança (`SUAVIZAR_ZONAS` passadas): cada célula assume a zona mais comum entre ela e as 6 vizinhas. Isso gera zonas contínuas, mais práticas para manejo.
- As zonas são ordenadas pelo centro do grupo: Zona 1 = menor vigor, Zona 3 = maior.

## 5. Pontos de amostragem de solo

1. **Quantidade por zona:** área da zona ÷ `HA_POR_PONTO`, com mínimo `MIN_PONTOS_ZONA` e máximo total `MAX_PONTOS`.
2. **Células candidatas:** dentro da zona, fora de sombra, fora das bordas, com ≥ 95% de imagem e < 40% de solo exposto (para não cair em estradas).
3. **Distribuição por máxima distância** (*farthest point sampling*):
   - 1º ponto: a candidata mais próxima do centro da zona;
   - cada ponto seguinte: a candidata mais distante de todos os pontos já escolhidos.
4. O ponto fica no centro do hexágono escolhido. O resultado é **determinístico**: os mesmos dados sempre geram os mesmos pontos.

Por que não grade regular nem sorteio: a grade ignora as zonas e cai em estradas; o sorteio pode agrupar pontos e muda a cada execução.

> O protocolo de coleta (número de subamostras, profundidade, amostra composta por zona ou por ponto) deve ser definido pelo agrônomo responsável.

## 6. Layouts

Os layouts são montados por código (PyQGIS): tamanho A3 paisagem, tema escuro, grade de coordenadas, norte, escala e painéis com estatísticas. O script 04 exporta o PDF automaticamente com `QgsLayoutExporter`.
