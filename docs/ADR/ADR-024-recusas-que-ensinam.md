# ADR-024: recusas que ensinam e malha só onde precisa

**Status:** aceito (ciclo 21, M5)

## Contexto
Refazer o show do Mimic (ciclo 20) levou muito mais tempo do que animar direto. A qualidade ficou boa, mas a conta
não fechava, por três motivos que pertencem ao plugin:
1. **Uma recusa mostrava só o primeiro problema e não dizia a solução.** "Giraria 66° num quadro" não dizia qual
   tempo funciona, e "giraria 133°" não dizia que era o cotovelo virando. O agente adivinhava, mandava de novo e
   achava o próximo problema. Foram umas dez voltas, cada uma com o cálculo inteiro.
2. **O `move_arm` conferia a malha em todos os quadros**, até com o braço longe do corpo. Uma janela longa levava
   oito minutos.
3. **O chapéu teleportava.** A animação do próprio show entregava o chapéu à mão no quadro 32, mas o plugin pegava
   no 36. Nesses quatro quadros, o chapéu seguia a mão com o deslocamento antigo.

## Decisão

### Recusar, mas com a correção pronta
- **Corrigir em silêncio continua fora.** O agente pediu um golpe na batida da música: mais tempo, outra pose ou
  outro cotovelo são correções diferentes, e só quem pediu sabe qual serve.
- **Todos os problemas de uma vez:** as checagens de chave rodam em todas as chaves antes de qualquer cálculo
  pesado, e as de velocidade em todos os trechos. A recusa lista tudo em `details.problems`. O primeiro problema
  continua no topo, como antes.
- **Cada problema traz `fixes`, mudanças no payload:**

  | Problema | Correção |
  |---|---|
  | `forearm_twisted`, `palm_along_forearm` | as palmas que cabem na torção, calculadas na geometria da chave e ordenadas pela torção |
  | `elbow_along_arm` | os cotovelos que ficam de través |
  | `hand_out_of_reach`, `elbow_overfolded` | o pulso na mesma direção, dentro do alcance |
  | `too_fast`, trecho rápido | mais tempo onde houver espaço (entrada, saída, uma chave depois ou antes, as chaves seguintes), escalado pelo excesso com folga de 35% (com a suavização, o pico de velocidade fica acima da média) |
  | `too_fast`, virada de um quadro (um quadro acima de 45° e mais de 3 vezes o típico de um trecho com 4 amostras ou mais) | outro cotovelo numa chave vizinha; o tempo vem depois |
  | duas poses opostas (mais de 150° entre elas) | uma chave no meio, com o braço passando pelo lado, porque o arco entre direções opostas não é definido |
  | `arm_into_body` | o cotovelo para fora ou para trás |
  | `object_handed_off_early` | pegar no momento da troca |

- **Correções verificadas:** o motor aplica as correções e resolve de novo, até 8 rodadas. Numa rodada, só vão
  juntas as mudanças de tempo que mexem em chaves diferentes, porque duas calculadas sobre os mesmos tempos antigos
  se desfaziam. Uma mudança que empurraria a janela para cima de outra operação do mesmo braço não é aplicada.
  - No modo padrão, a recusa traz as mudanças que passaram (`suggested_changes`, `verified: true`).
  - Com `on_impossible: "adjust"`, elas são aplicadas e relatadas (`report.adjusted`, aviso `ADJUSTED`).
- **O tempo de cada volta é atribuído ao trecho entre as duas amostras**, não ao trecho seguinte. Um movimento que
  chega numa chave é desse movimento, não do próximo.

### Malha só onde o braço chega perto
- No início, cada osso com pele recebe um raio: o percentil 90 da distância dos seus vértices ao osso.
- Em cada amostra, o braço (do antebraço até 30% do braço, deixando de fora a junta do ombro, que sempre encosta
  no peito) e os ossos do corpo são cápsulas. Só nas amostras em que alguma cápsula chega perto (a soma dos raios
  mais 5% do braço), o plugin aplica a pose e cruza as malhas.
- As checagens leves vêm primeiro: com uma recusa de velocidade, a malha nem é calculada.

### A checagem cega e o que entra como corpo
- **O erro:** um osso com constraint era tratado como peça mecânica (pistão) e saía da checagem. A camada
  `MB_reach`, que o próprio plugin cria, é uma constraint. Depois da primeira operação no braço, o braço inteiro
  deixava de ser checado. O benchmark usava a mesma regra, por isso dizia "zero quadros dentro do corpo" sem olhar.
  Foi o vídeo, com o braço atravessando o corpo, que mostrou o erro.
- **Correção:** as constraints `MB_*` não contam. O detector independente usa a mesma regra corrigida, e o teste de
  integração `test_the_arm_never_goes_into_the_body` cobre um braço já com camada.
- **A peça do ombro:** o que pende da clavícula (a barra de ombro do Mimic) conta como corpo a mais de 30% do alcance
  da junta do ombro. Perto da junta, o braço sempre encosta.

### O chapéu
- `attach.plan` procura, entre o começo do alcance e um quadro antes da pegada, uma mudança na animação do próprio
  objeto. Se houver, o `grasp_object` recusa (`object_handed_off_early`) com a correção "pegar na troca".
- **O caminho do braço até o objeto** é conferido contra o corpo (linhas dos ossos, descontando o que o braço já cruza
  como animado). Quando o caminho reto cruza, procura-se uma pose no meio que contorna o corpo, para fora do peito e
  depois para cima, usada na ida e na volta. Sem essa pose, a recusa é `arm_through_body`.
- **Velocidade:** um giro acima de 30° num quadro é recusado. O pico é estimado em 1,5 vez a média por quadro, e a
  correção vem em `reach_seconds` ou `return_seconds`.
- **A frente é preferida**, mas só entre as pegadas que passam nas checagens dos dedos. O lado escolhido sai em
  `report.hand_side`.

## Alternativas descartadas
- **Corrigir automaticamente por padrão:** o agente receberia outra coisa sem saber, e o golpe sairia da batida.
- **Só sugerir, sem verificar:** uma sugestão errada custa uma volta inteira ao agente. Verificar custa um cálculo
  a mais, sem gastar a vez do agente.
- **Tirar a checagem da malha:** perderia a garantia de que o braço não atravessa o corpo. A cápsula decide onde
  olhar, e a malha decide.

## Consequências
- Nos testes, uma pose impossível passa a ter resposta numa única chamada, e o agente não precisa adivinhar.
- No benchmark, com a checagem do corpo funcionando, o `move_arm` ficou de 1,6 a 12 vezes mais rápido. Num braço com
  muitas chaves perto do corpo, o ganho é pequeno: o braço do SHOW, no show, levou 114 s.
- **Limitações:**
  - as correções cobrem `move_arm` e `grasp_object`, não `walk`, `run` nem `jump`;
  - a correção de tempo é uma estimativa e às vezes precisa de duas ou três rodadas;
  - uma pose pode passar e ainda assim não ser a melhor escolha artística.

## Validação
- `tests/contracts/test_arm_contracts.py`: a recusa traz todos os problemas e a mudança verificada; o `adjust`
  aplica e relata.
- `tests/integration_blender/test_arm.py`:
  - duas chaves com problemas diferentes saem na mesma recusa, com correções verificadas;
  - o `adjust` resolve um braço que iria de reto para baixo a reto para cima em 0,04 s, inserindo uma chave e dando
    tempo.
- `tests/integration_blender/test_grasp.py`: uma troca antecipada é recusada com a correção, e o `adjust` pega na
  troca.
- `scripts/bench_arm.py` (com a regra dos ajudantes corrigida): os quatro casos passam, com zero quadros do braço
  dentro do corpo no detector independente.
- O show refeito a partir das primeiras poses escritas, com `adjust` (veja `docs/reports/cycle-021.md`).
