# Relatório do ciclo 11: pegadas controladas pelo agente (`walk.footfalls`, versão 0.11.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
O `walk` da 0.10.0 decidia sozinho onde e quando cada pé pisava, e isso estava mais perto de uma animação pronta do
que de controle. Agora o agente passa os valores que importam numa caminhada (pé, lugar, direção, momento), como já
fazia com os dedos. O plugin garante o resto e recusa o que um corpo não consegue fazer. O modo por intenção
continua, montado sobre o mesmo controle. Veja o [ADR-016](../ADR/ADR-016-pegadas.md).

## Resultado

Onze casos: os oito do ciclo 10, repetidos para provar que nada piorou, e três com pegadas dadas pelo agente.

| Caso | Comando | Passos | Tornozelo onde pedido (máx.) | Pé plantado escorrega (máx.) | Giro |
|---|---|---|---|---|---|
| Miku: pausa no meio | 4 pegadas, a 3ª pousa em 3,2 s com 0,5 s no ar | 4 | 0,00004 | 0,00018 | 0° |
| Miku: girar 90° pisando | 3 pegadas com `turn_deg` −45, −90, −90 | 3 | 0 | 0 | −90,0° |
| Mimic: base larga | 3 pegadas; a última abre o pé esquerdo para 9 | 3 | 0,00001 | 0,000003 | 0° |
| Miku: para a frente | `distance` 1,5 | 4 | — | 0,00018 | 0° |
| Miku: passo lateral | `distance` 0,6, `direction_deg` 90, `face` `keep` | 6 | — | 0 | 0° |
| Miku: virar no lugar | `turn_deg` 90 | 3 | — | 0 | 90,0° |
| Miku: até um alvo | `target` (1,2; −1,2; 0), `stop_distance` 0,3 | 4 | — | 0,00018 | 45,0° |
| Miku: de costas | `distance` 1,0, `direction_deg` 180, `face` `keep` | 4 | — | 0,00018 | 0° |
| Mimic: para a frente | `distance` 40 | 4 | — | 0,000008 | 0° |
| Mimic: de costas | `distance` 30, `direction_deg` 180, `face` `keep` | 4 | — | 0,000007 | 0° |
| Mimic: sobre o show | `distance` 40, a partir de 5,3 s | 4 | — | 0,000009 | 0° |

Unidades do mundo de cada cena: a perna da Miku mede 0,71 e a do Mimic, 23,1.

Em todos os casos:
- **nenhum joelho dobra para trás** em nenhum frame (medido na animação gravada, frame a frame);
- as validações do plano e da animação gravada passam;
- a perna alcança o pé;
- o personagem chega e continua no destino;
- nada muda antes do andar;
- as chaves do animador ficam iguais.

Os oito casos antigos dão os mesmos números do ciclo 10. A queda do quadril é a mesma (8,8% da perna na Miku andando
para a frente, 6,5% no Mimic), e o escorregamento também.

Pernas na pausa, ampliadas, quadro a quadro (a Miku olha para a direita; todos os joelhos dobram para o lado da ponta
do pé):

![pernas na pausa](cycle-011/miku_ff_pause_legs.png)

Girar 90° pisando e Mimic abrindo a base:

![girar pisando](cycle-011/miku_ff_pivot.png)

![base larga](cycle-011/mimic_ff_wide.png)

Para reproduzir um caso:

```bash
python scripts/dev_blender.py -- --background build/models/cat_miku/miku_clean.blend --python scripts/bench_walk.py -- --character Armature --payload '{"start_seconds": 1.0, "footfalls": [{"foot": "right", "at": {"forward": 0.03, "left": -0.07}, "turn_deg": -45}, {"foot": "left", "at": {"forward": 0.15, "left": -0.04}, "turn_deg": -90}, {"foot": "right", "at": {"forward": 0.05, "left": -0.05}, "turn_deg": -90}]}' --out dist/bench/walk_pivot
```

A verificação nova `footfalls_where_asked` mede o tornozelo na cena avaliada, no primeiro frame inteiro depois de cada
pouso, e compara com o `at` pedido a partir do quadril em `start_seconds`. Não usa o que o solver relata.

## Recusas
Testadas no Blender, na fixture com pernas (`tests/integration_blender/test_walk.py`). Cada uma devolve
`INVALID_PARAMETER` com `reason`, `footfall` e `field`, e nada é gravado:

| Pedido | `reason` |
|---|---|
| Pé esquerdo a 2 pernas de distância | `step_too_long` |
| Pé esquerdo pousando à direita do direito | `feet_crossed` |
| Pé direito pousando em cima do esquerdo | `feet_too_close` |
| Pé esquerdo virado 120° com o direito reto | `feet_twisted` |
| Segundo pé saindo do chão antes de o primeiro pousar | `both_feet_in_air` |

A recusa de tempo também pegou um erro meu: no primeiro rascunho do teste de integração, escrevi tempos que deixavam
os dois pés no ar, e o plugin recusou com `both_feet_in_air`. O erro estava no teste, não no plugin.

## O que os testes ensinaram
1. **Os padrões do schema chegam preenchidos.** A regra "não misture `footfalls` com `direction_deg`" recusava todo
   pedido, porque o schema preenche `direction_deg: 0`, `face: "travel"` etc. Agora só conta um valor diferente do
   padrão.
2. **A ordem das verificações importa para a mensagem.** Um pé pousando em cima do outro era relatado como
   `swing_hits_foot`, porque o balanço era verificado antes do pouso. Agora o pouso é verificado primeiro, e o motivo
   corresponde ao que o agente pediu.
3. **Ida e volta exata.** Um andar planejado por `distance`, reenviado com as pegadas que ele mesmo devolveu, dá as
   mesmas pegadas e o mesmo fim (teste de integração). O formato de saída é, de fato, o de entrada.

## Testes

`python scripts/run_all_tests.py --ui`: 116 unitários, 86 de contrato, 202 do core no Python do Blender, 64 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais
- **Chão plano:** a altura de `point` é ignorada.
- **Ponto de controle:** é o tornozelo, não a ponta nem o meio do pé.
- **Sem corrida:** os dois pés no ar são recusados.
- **Sem pernas cruzadas:** andar de passarela é recusado mesmo quando seria possível.
- **Vista do benchmark:** no giro, a vista lateral fica ambígua quando a personagem está de costas para a câmera. Ali
  vale a medida numérica do joelho em cada frame.
