# Relatório do ciclo 15: os limites das pernas (versão 0.15.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
O ciclo 14 terminou com quatro limitações. Este ciclo resolve as quatro:
- a curva do desvio tinha forma fixa;
- as pernas eram checadas com cápsulas;
- a corrida não acelerava nem freava;
- não havia pulo parado.

Veja o [ADR-020](../ADR/ADR-020-limites-das-pernas.md).

## Resultado

Vinte e três casos, todos aprovados: três pulos novos e os vinte do ciclo 14, repetidos com o planejamento novo.

| Caso | Comando | Voo | Subida pedida → medida | Quadros com os dois pés no ar | Observação |
|---|---|---|---|---|---|
| Miku: pulo para a frente | `jump`, `distance` 1, `height` 0,25 | 0,416 s | 0,177 → 0,162 | 13 | pousa a 0,98 da partida |
| Mimic: pulo no lugar | `jump`, `height` 0,3 | 0,456 s | 6,94 → 6,48 | 11 | |
| Miku: pulo com meio giro | `jump`, `height` 0,3, `turn_deg` 180 | 0,456 s | 0,212 → 0,198 | 11 | os pés giram com o corpo |
| Miku: corrida | `run`, `distance` 3 | 0,214 s | — | 28 | passadas 0,41, 0,64, 0,86, 0,64 e 0,43 |
| Mimic: corrida | `run`, `distance` 90 | 0,214 s | — | 28 | passadas 14,4, 19,3, 25,7, 19,3 e 12,9 |
| Miku: passarela | `walk`, 4 pegadas cruzando | — | — | — | 3 desvios, 21 quadros medidos na malha |
| Miku: giro no lugar | `walk`, `turn_deg` | — | — | — | 2 desvios, com o pico a 20% e a 80% do balanço |

A subida medida é a do quadril na cena. Ela fica entre 91% e 93% da pedida, porque o quadril abaixa um pouco quando
as pernas se esticam na decolagem.

Em todos os 23 casos:
- nenhum joelho dobra para trás;
- a perna alcança o pé;
- o pé plantado não escorrega (no máximo 0,00018 na Miku);
- o personagem chega e fica;
- nada muda antes;
- as chaves do animador ficam iguais.

As pernas de todos os casos foram checadas na malha (`legs_checked_on: "mesh"`). Só a passarela da Miku precisou
mudar de planejamento (veja abaixo). O resto deu os mesmos números de antes, menos as corridas, que agora aceleram.

De cima para baixo: o pulo da Miku, o pulo do Mimic, a corrida da Miku acelerando e freando, e a passarela da Miku de
frente.

![pulo, corrida com rampa e passarela](cycle-015/overview.png)

## Recusas
Testadas no Blender (`tests/integration_blender/test_walk.py`), com nada gravado:

| Pedido | `reason` |
|---|---|
| Pulo de 0,8 perna de altura | `jump_too_high` |
| Pulo de 2 pernas com 0,1 de altura | `takeoff_too_flat` |

Também testada sem Blender (`tests/unit/test_gait.py`): `jump_too_long`.

## O que os testes ensinaram
1. **No ar, os pés vão com o corpo.** No primeiro pulo com meio giro, cada pé ia em linha reta até a posição girada,
   e no meio do ar um pé atravessava o outro. A checagem na malha recusou (`foot.left` contra `foot.right`). Agora
   o corpo carrega os pés, e eles giram com ele.
2. **A malha achou o que as cápsulas não viam.** Na passarela da Miku, o pé direito que balançava afundava 14 mm na
   canela esquerda (o limite é 12,9 mm). As cápsulas não incluíam os pés, e o desvio tratava a perna de apoio como
   uma reta do quadril ao tornozelo. Agora o planejamento usa:
   - o joelho dobrado, pelo triângulo coxa–canela;
   - a subida do pé no balanço;
   - os pés.

   A mesma passarela passa com três desvios.
3. **O pico do desvio não fica sempre no meio.** No giro no lugar, o pé passa perto do outro no começo e no fim do
   balanço. Os desvios agora têm o pico a 20% e a 80%, e antes ficava sempre no meio.
4. **Acelerar mudando a passada, não a cadência.** Com o ritmo fixo, os tempos das pegadas continuam previsíveis
   para o agente. A velocidade cresce com a passada, e o voo cresce junto: 0,5 do voo cheio na primeira passada.

## Testes

`python scripts/run_all_tests.py --ui`: 129 unitários, 99 de contrato, 228 do core no Python do Blender, 77 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais
- **Pulo:** só em chão plano, e não há pulo com corrida de impulso.
- **Desvio:** a curva tem um pico só.
