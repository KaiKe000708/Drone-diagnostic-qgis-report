# 🛰️ Relatório de diagnóstico de área a partir de ortofoto de drone (QGIS + Python)

Scripts para o **Terminal Python do QGIS** que transformam uma **ortofoto RGB de drone** em um **relatório técnico de 7 páginas**, com índice de vegetação, cobertura do solo em hectares, grade hexagonal de diagnóstico, zonas de manejo e pontos de amostragem de solo georreferenciados. Tudo em poucos minutos, sem clicar em ferramenta por ferramenta.

![QGIS](https://img.shields.io/badge/QGIS-3.x-589632?logo=qgis&logoColor=white)
![Python](https://img.shields.io/badge/PyQGIS-Python%203-3776AB?logo=python&logoColor=white)
![GDAL](https://img.shields.io/badge/GDAL-NumPy-5CAE58)
![Licença](https://img.shields.io/badge/licen%C3%A7a-MIT-blue)

![Páginas do relatório](images/06_relatorio_paginas.jpg)

---

## Resumo

| | |
|---|---|
| **Problema** | Ortofotos de drone geram muito dado visual, mas a gestão agrícola precisa de **números e locais**: quantos hectares de solo exposto, onde estão as áreas críticas, onde coletar solo. Fazer isso manualmente no QGIS leva horas e não é reproduzível. |
| **Abordagem** | Índice de vegetação do visível (GLI), classificação por limiares com **tratamento de sombra**, agregação em **hexágonos**, **k-means** para zonas de manejo e **amostragem por máxima distância** para os pontos de solo. Layouts gerados por código. |
| **Resultado** | Um PDF A3 de 7 páginas, mais GeoPackage, GeoTIFF e CSV de pontos, a partir de uma única ortofoto RGB. |
| **Ferramentas** | QGIS 3.x · PyQGIS · GDAL/OGR · NumPy |

---

## 1. O que cada script faz

| Script | Entrada | Saída |
|---|---|---|
| `01_layout_gli.py` | camada GLI + ortofoto | layout A3 do índice GLI com estatísticas e classes de vigor |
| `02_cobertura_solo.py` | ortofoto | `COBERTURA_SOLO.tif` + layout com hectares por classe |
| `03_grade_hexagonal.py` | cobertura + GLI + ortofoto | `HEX_DIAGNOSTICO.gpkg` + layout com células prioritárias |
| `04_relatorio_completo.py` | GLI + ortofoto | **relatório completo de 7 páginas em PDF** + GPKG + CSV |

O `04` é independente: refaz a cobertura (com correção de sombra), a grade, as zonas e os pontos, e monta o relatório inteiro.

### Páginas do relatório

1. **Capa**: título, ortofoto, data do voo, responsável e sumário
2. **Resumo executivo**: 8 indicadores, constatações e recomendações geradas a partir dos números
3. **Índice de vegetação (GLI)**: mapa, estatísticas e escala de cores
4. **Cobertura do solo**: solo exposto, vegetação rasteira, vegetação arbórea e sombra/indeterminado
5. **Grade hexagonal**: vigor por célula e ranking de células para vistoria
6. **Zonas de manejo e amostragem**: 3 zonas e pontos de coleta de solo com coordenadas
7. **Metodologia**: métodos, limitações e próximas etapas

---

## 2. Resultados de exemplo

| Índice GLI | Cobertura do solo |
|---|---|
| ![GLI](images/02_gli.jpg) | ![Cobertura](images/03_cobertura.jpg) |

| Grade hexagonal | Zonas e pontos de solo |
|---|---|
| ![Hexagonal](images/04_hexagonal.jpg) | ![Zonas](images/05_zonas_pontos.jpg) |

### O problema da sombra

A primeira versão da classificação usava só o GLI. Sombras de nuvem e de árvores reduzem o índice e eram classificadas como **solo exposto**, superestimando a área. A versão final mede o **brilho regional** (janela de ~20 m) para detectar sombra de nuvem e o **brilho local** para sombra de árvores, e manda esses pixels para uma classe própria, **"Sombra / indeterminado"**.

| Ortofoto (sombras de nuvem) | Antes: só GLI | Depois: GLI + brilho |
|---|---|---|
| ![Ortofoto](images/07_sombra_ortofoto.jpg) | ![Antes](images/07_sombra_antes.jpg) | ![Depois](images/08_sombra_depois.jpg) |
| duas manchas escuras de sombra | a sombra vira **solo exposto** (laranja) | o núcleo da sombra vai para **sombra / indeterminado** (cinza) |

> As imagens deste README são de uma área de exemplo, sem coordenadas, e servem apenas para ilustrar o resultado. Nenhum dado de propriedade privada é publicado.

---

## 3. Como usar

### Requisitos
- QGIS 3.x (testado em Windows). GDAL, OGR e NumPy já vêm com o QGIS.
- Uma ortofoto RGB em **SRC projetado em metros** (ex.: SIRGAS 2000 / UTM).

### Passo a passo
1. Abra a ortofoto no QGIS. O nome da camada deve começar com `ORTO` (ou ajuste `PREFIXO_ORTO`).
2. Calcule o GLI na **Calculadora Raster**, com o nome da camada começando com `GLI`:
   ```
   (2 * "ORTO@2" - "ORTO@1" - "ORTO@3") / (2 * "ORTO@2" + "ORTO@1" + "ORTO@3")
   ```
3. Ajuste a simbologia do GLI (falsa-cor, RdYlGn, corte cumulativo 2–98%). Os scripts usam essas cores.
4. Abra **Complementos → Terminal Python → Mostrar Editor** e abra o script.
5. Edite o bloco `CONFIGURE AQUI` no topo (nomes, data do voo, limiares).
6. Clique em **Executar**.

Os resultados são salvos **na mesma pasta da ortofoto**, nunca na pasta do repositório.

Os parâmetros e como calibrá-los estão em [`docs/parametros.md`](docs/parametros.md). A explicação dos métodos está em [`docs/metodologia.md`](docs/metodologia.md).

---

## 4. Lições aprendidas

- **O GLI não separa solo de sombra.** Sem tratar a sombra, a área de solo exposto sai superestimada.
- **Estrada também é solo exposto.** Sem excluir as bordas, o ranking de "áreas críticas" aponta para as estradas.
- **Hexágonos comunicam melhor que pixels.** O raster em alta resolução parece ruído para quem não é da área; a grade mostra padrões.
- **Limiar fixo exige calibração.** Os valores padrão são um ponto de partida e devem ser conferidos contra a ortofoto.
- **Layout por código é reproduzível.** O próximo voo gera o mesmo relatório, com o mesmo padrão, em minutos.

## 5. Limitações

- **Índice do visível:** o GLI indica cobertura verde, mas não substitui o NDVI (que precisa da banda do infravermelho).
- **Classificação por limiares:** pode confundir capim muito verde com arbustos, e arbustos escuros com capim.
- **Detecção de sombra por brilho:** solo muito escuro pode ser marcado como sombra.
- **Estradas internas:** a exclusão de bordas tira as estradas do contorno, mas células ao longo de estradas internas ainda podem entrar no ranking de vistoria. A vetorização das estradas (próximo passo) resolve isso.
- **Áreas são estimativas da imagem** e devem ser validadas em campo.
- **Pontos de amostragem** são uma proposta de distribuição espacial; o protocolo de coleta (profundidade, subamostras) deve ser definido pelo agrônomo responsável.

## 6. Próximos passos

- Página de **área útil plantável** a partir de estradas e vegetação nativa vetorizadas
- Análises de **relevo** (declividade, erosão) a partir do MDS do voo
- Classificação **supervisionada** com amostras
- Comparação **temporal** entre voos
- Transformar os scripts em um **plugin do QGIS**

---

## Estrutura do repositório

```
├── README.md
├── LICENSE
├── .gitignore
├── docs/
│   ├── metodologia.md      # GLI, classificação, sombra, hexágonos, zonas, amostragem
│   └── parametros.md       # o que cada parâmetro faz e como calibrar
├── images/                 # figuras deste README (área de exemplo, sem coordenadas)
└── scripts/
    ├── 01_layout_gli.py
    ├── 02_cobertura_solo.py
    ├── 03_grade_hexagonal.py
    └── 04_relatorio_completo.py
```

## Licença

[MIT](LICENSE): uso livre, inclusive comercial, mantendo o crédito.

## Autor

**Kaike Garcia Oliveira**
Assistente de Geoprocessamento.

> **Sobre o desenvolvimento:** os scripts foram desenvolvidos a partir de um problema real de trabalho, com apoio de referências da internet, fóruns e ferramentas de inteligência artificial. A definição do problema, a escolha dos métodos, a calibração, os testes com dados reais e a validação dos resultados foram feitos por mim.
