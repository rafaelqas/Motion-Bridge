# Relatório do ciclo 21: recusas que ensinam e a checagem do corpo que estava cega (versão 0.21.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
Refazer o show do Mimic no ciclo 20 levou muito mais tempo do que animar direto, e isso põe em xeque a viabilidade do
projeto. Medido o tempo, as causas eram três:
1. **Recusas que só apontavam o primeiro problema**, sem a solução. Foram umas dez voltas de tentativa e erro no
   braço, cada uma com a montagem inteira (de 10 a 15 minutos).
2. **A malha conferida em todos os quadros do braço.**
3. **O chapéu que teleportava.**

Veja o [ADR-024](../ADR/ADR-024-recusas-que-ensinam.md).

## A correção desta correção: a checagem estava cega
A primeira versão deste relatório dizia "zero quadros do braço dentro do corpo" e um braço 13 vezes mais rápido. O
vídeo dessa versão mostrava o contrário: o braço atravessava o corpo, e o chapéu era pego por trás.

**Diagnóstico:**
- **O braço atravessando o corpo:** o plugin trata como peça mecânica (pistão) todo osso com constraint, e tira esse
  osso da checagem do corpo. A camada `MB_reach`, que o próprio plugin cria na primeira operação de braço, é uma
  constraint. Por isso, da segunda operação em diante, o braço inteiro não era mais checado. O benchmark e o meu
  detector usavam a mesma regra e não viam nada. A rapidez vinha, em parte, de não checar.
- **A barra de ombro do robô** (pende da clavícula) não contava como corpo, e o braço podia passar por dentro dela.
- **O chapéu:** o `grasp_object` só conferia os dedos no chapéu, não o caminho do braço até lá. Neste ponto do show,
  as pegadas pela frente falham nos dedos, e a única que passa é por trás.

**Correções:**
- as constraints `MB_*` não contam como pistão (no plugin, no benchmark e no detector);
- a peça do ombro conta como corpo a mais de 30% do alcance da junta;
- o caminho do braço do `grasp_object` é conferido contra o corpo e, se preciso, contorna o corpo por uma pose no meio
  do caminho; sem saída, a recusa é `arm_through_body`;
- o giro do `grasp_object` acima de 30° por quadro é recusado, com a correção de tempo;
- as correções de tempo não empurram a janela para cima de outra operação do mesmo braço;
- a frente é preferida entre as pegadas válidas, e o lado escolhido sai em `report.hand_side`.

## O teste: o show a partir das primeiras poses
O show foi montado de novo com **as mesmas poses de braço escritas na primeira tentativa do ciclo 20**, as que foram
recusadas umas dez vezes. Desta vez, o `move_arm` e o `grasp_object` foram chamados com `on_impossible: "adjust"`
(`scripts/demo_mimic_show.py --naive`). As 25 operações passaram com uma chamada cada.

| Operação | Tempo | O que o plugin ajustou |
|---|---|---|
| Pegar o chapéu | 11,8 s | pegar no quadro em que o próprio show entrega o chapéu à mão; volta em 0,50 s |
| Braço direito do SHOW e golpes | 114,5 s | 14 ajustes: cotovelos casados, tempos de chaves, palma, entrada mais lenta |
| Braço esquerdo do SHOW e golpes | 12,9 s | entrada mais lenta; chave 8, 0,07 s depois; chave 10, 0,28 s depois |
| YEAH, braço direito | 88,9 s | palma, cotovelos e tempos |
| YEAH, braço esquerdo | 6,0 s | cotovelo e entrada mais lenta |

Com a checagem funcionando, os dois braços direitos ficaram caros: muitas chaves perto do corpo, cada rodada de
correção com a malha conferida. Continua sendo uma chamada por operação, contra umas dez no ciclo 20.

## Qualidade (medida quadro a quadro, com o detector corrigido)

| Defeito | Original (IA) | Ciclo 20 | Ciclo 21, das primeiras poses |
|---|---|---|---|
| Quadros com o braço dentro do corpo | não medido | não medido | 0 |
| Quadros com joelho invertido | 169 e 184 | 0 | 0 |
| Ponta do pé ou tornozelo dentro do degrau | 0,07 e 0,17 perna | 0 | 0 |
| Quadros com osso girando mais de 40° (no mundo) | 39 | 0 | 5 (máximo 47,8°: antebraço direito, q. 200 a 202; mão esquerda, q. 396) |
| Violações do `validate_animation` | 4 | 0 | 0 |
| Chapéu ao ser pego | movia o chapéu até os dedos | pulava 27 unidades | sem pulo, mas pego **por trás** da cabeça |

Os cinco quadros acima de 40° medem a rotação no mundo, somando o braço inteiro. Cada osso, em relação ao osso pai
(como o plugin e o `validate_animation` medem), fica dentro de 30° por quadro.

## O braço no benchmark
O `move_arm` só confere a malha nos quadros em que o braço chega perto do corpo, e as checagens leves vêm antes.
No benchmark de braço (`scripts/bench_arm.py`, o mesmo do ciclo 13, com a regra corrigida):

| Caso | Antes | Agora |
|---|---|---|
| Pose do SHOW | 45,6 s | 4,1 s |
| Golpes | 82,7 s | 50,0 s |
| YEAH | 58,7 s | 11,3 s |
| Janela longa sobre o show | 507,7 s | 41,2 s |

Os quatro casos passam com zero quadros do braço dentro do corpo, no detector independente.

## O que os testes ensinaram
1. **Um detector que divide a regra com o que ele confere não confere nada.** O benchmark copiava a regra dos
   pistões do plugin e herdou o mesmo ponto cego. Foi o vídeo, olhado quadro a quadro, que mostrou o erro.
2. **Um movimento que chega numa chave é desse movimento.** O giro entre duas amostras era atribuído ao trecho
   seguinte quando a amostra caía na chave.
3. **Duas correções de tempo na mesma rodada se desfazem** quando mexem na mesma chave.
4. **De reto para baixo a reto para cima não se resolve com tempo nem com cotovelo.** A correção é uma chave no meio.
5. **Arredondar segundos mudava o quadro.** 1,0333 s caía no quadro 31,999 em vez do 32.
6. **Uma correção de tempo pode invadir outra operação.** Alongar a volta do chapéu cobria o começo do braço do
   SHOW. As correções agora respeitam as janelas das outras operações do mesmo braço.

## Testes
`python scripts/run_all_tests.py`: 136 unitários, 104 de contrato, 240 do core no Python do Blender, 85 de integração
e 24 verificações MCP de ponta a ponta, todos **PASS**. Os testes novos:
- **Contrato:** recusa com todos os problemas e a mudança verificada; o `adjust` aplica e relata.
- **Blender:**
  - o braço nunca entra no corpo, num braço novo e num braço que já tem camada (o caso que estava cego);
  - duas chaves com problemas diferentes saem na mesma recusa, com correções verificadas;
  - o `adjust` resolve de reto para baixo a reto para cima;
  - uma troca antecipada do objeto é recusada com a correção, e o `adjust` pega no momento da troca.

## Limitações reais
- **O chapéu é pego por trás:** neste ponto do show, só essa pegada passa nas checagens dos dedos. O plugin informa
  `hand_side`. Pegar pela frente pede outro momento ou outra pose da cabeça.
- **Custo:** com a checagem real, braços com muitas chaves perto do corpo levam de um a dois minutos por chamada.
- **Alcance das correções:** cobrem `move_arm` e `grasp_object`, não `walk`, `run` nem `jump`.
- **Escolha artística:** o plugin garante que a pose é possível e sem estalos. Escolher bons movimentos continua
  sendo trabalho de quem anima.
