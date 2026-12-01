# Parâmetros e calibração

Todos os parâmetros ficam no bloco `CONFIGURE AQUI`, no topo de cada script.

## Identificação

| Parâmetro | Exemplo | Uso |
|---|---|---|
| `PREFIXO_ORTO` | `"ORTO"` | o nome da camada da ortofoto começa com isso |
| `PREFIXO_GLI` / `PREFIXO_INDICE` | `"GLI"` | o nome da camada do índice começa com isso |
| `AREA_NOME`, `DATA_VOO`, `EMPRESA`, `AUTOR`, `CARGO` | — | textos do cabeçalho e do rodapé |
| `FONTE` | `"Segoe UI"` | fonte dos layouts |

## Classificação da cobertura

| Parâmetro | Padrão | Efeito | Como calibrar |
|---|---|---|---|
| `RESOLUCAO` | `0.5` | m/pixel usados nas estatísticas | 0,25 dá mais detalhe e é mais lento |
| `JANELA` | `3` | suavização fina (pixels) | 1 = sem suavização |
| `LIMIAR_SOLO` | `0.00` | GLI abaixo = solo | estrada aparecendo como rasteira → **aumente** |
| `LIMIAR_ARVORE` | `0.10` | GLI acima = arbórea | capim como árvore → **aumente**; árvores perdidas → **diminua** |
| `JANELA_NUVEM` | `41` | janela (pixels) da sombra de nuvem | ~20 m a 0,5 m/pixel |
| `FATOR_NUVEM` | `0.80` | brilho regional relativo | pouca sombra detectada → **aumente** (0,85); demais → **diminua** (0,75) |
| `FATOR_ESCURO` | `0.60` | brilho local relativo (sombra de árvore) | mesma lógica |

**Dica:** use a ferramenta *Identificar feições* na camada GLI e clique numa estrada, no capim e numa árvore para ver os valores reais da sua imagem.

## Grade hexagonal

| Parâmetro | Padrão | Efeito |
|---|---|---|
| `HEX` | `25.0` | largura do hexágono em metros (15 = mais detalhe; 50 = visão geral) |
| `MIN_COBERTURA` | `0.40` | fração mínima de imagem para manter uma célula de borda |
| `LIMIAR_CRITICO` | `30.0` | % de solo para a célula ser crítica |
| `BORDA_ANEIS` | `2` | anéis de células da borda fora do ranking e da amostragem |
| `TOP_N` | `5` | células na tabela de prioridade |

## Zonas e amostragem

| Parâmetro | Padrão | Efeito |
|---|---|---|
| `SUAVIZAR_ZONAS` | `2` | passadas de suavização (0 = zonas "picadas"; 3+ = mais contínuas) |
| `HA_POR_PONTO` | `3.0` | densidade de pontos (menor = mais pontos) |
| `MIN_PONTOS_ZONA` | `5` | mínimo de pontos por zona |
| `MAX_PONTOS` | `28` | máximo total (é o que cabe na tabela do relatório; o CSV traz todos) |

## Problemas comuns

| Sintoma | Causa provável | Solução |
|---|---|---|
| Mapa GLI todo amarelo | mín/máx voltou para Min/max | refazer o corte cumulativo 2–98% antes de rodar |
| "Camada não encontrada" | nome da camada diferente | ajustar os `PREFIXO_*` |
| "A ortofoto está em graus" | SRC geográfico | reprojetar para UTM |
| Arquivo não sobrescreve | camada ainda aberta (Windows) | o script remove a camada antes; se persistir, feche e reabra o projeto |
| Texto cortado no layout | fonte diferente da esperada | ajustar `FONTE` ou o tamanho no script |
