# Relatório do ciclo 14: pernas cruzadas e corrida (versão 0.14.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
São as duas etapas que faltavam do plano de limitações do ADR-016:
- o `walk` recusava qualquer pé cruzado, inclusive a passada de passarela, que é possível;
- não havia corrida.

Veja o [ADR-019](../ADR/ADR-019-cruzar-e-correr.md).

## Resultado

Vinte casos, todos aprovados: cinco novos e os quinze dos ciclos 11 e 12, repetidos.

| Caso | Comando | Passos | Voo (máx.) | Corpo no ar (máx.) | Quadros com os dois pés no ar | Desvios do balanço | Pé onde pedido (máx.) |
|---|---|---|---|---|---|---|---|
| Miku: corrida | `run`, `distance` 3 | 5 | 0,214 s | 0,047 (6,6% da perna) | 27 | 0 | — |
| Mimic: corrida | `run`, `distance` 90 | 4 | 0,214 s | 1,53 (6,6% da perna) | 21 | 0 | — |
| Miku: corrida por pegadas | `run`, 5 pegadas a 3 passos/s | 5 | 0,200 s | 0,041 | 25 | 0 | 0,0 |
| Miku: passarela | `walk`, 4 pegadas cruzando a linha do meio | 4 | — | — | — | 3 | 0,00003 |
| Mimic: passarela | `walk`, 4 pegadas cruzando | 4 | — | — | — | 2 | 0,00001 |

A perna da Miku mede 0,71 e a do Mimic, 23,1. O voo de 0,214 s fica bem abaixo do limite de 0,416 s.

Em todos os 20 casos:
- nenhum joelho dobra para trás;
- a perna alcança o pé;
- o pé plantado não escorrega (no máximo 0,00018 na Miku);
- o personagem chega ao destino;
- nada muda antes;
- as chaves do animador ficam iguais.

Os casos antigos dão os mesmos números de antes, com uma exceção. No giro no lugar e no giro pisando da Miku, o
cálculo passou a checar se as pernas se atravessam, e eles continuam aprovados.

Medidas por segmento de perna, na mediana da malha:
- Miku: coxa 0,052, canela 0,026;
- Mimic: coxa 1,09 e 0,94, canela 0,53 e 1,03. As peças do robô não são simétricas.

Passarela da Miku de frente, as duas corridas de lado e a passarela do Mimic de frente:

![pernas cruzadas e corrida](cycle-014/overview.png)

## Recusas
Testadas no Blender (`tests/integration_blender/test_walk.py`), com nada gravado:

| Pedido | `reason` |
|---|---|
| Pé esquerdo pousando 1,2 perna para a direita | `hip_too_closed` (cerca de 36°, o limite é 30°) |
| Corrida a 1 passo/s com 15% de contato (0,85 s no ar) | `flight_too_long` |

Também testadas sem Blender (`tests/unit/test_gait.py`): `stance_too_short` e, no andar, `both_feet_in_air`.

## O que os testes ensinaram
1. **O desvio tem de ir pelo lado certo.** Na passarela, o pé que balança sai do seu lado e o pé de apoio está no meio
   do caminho. Desviar "para a frente" não adianta, porque o caminho já vai para a frente. O balanço passa pelo lado
   de onde vem e cruza na frente no fim, então o plugin testa a frente e os dois lados e fica com o menor desvio.
2. **A perna inteira contorna, não só o tornozelo.** Com o desvio calculado só nos tornozelos, a canela que balançava
   passava a 5% de uma perna da coxa de apoio. Agora o desvio considera também a parte de baixo das pernas, com o
   quadril de cada instante tirado do movimento do corpo.
3. **Encostar não é atravessar.** As coxas da Miku roçam por desenho, e uma primeira regra (80% da distância inicial)
   acusava o giro no lugar. Coxa contra coxa saiu da checagem, e o resto só conta quando metade da grossura somada
   entra uma na outra. O raio virou a mediana, para a saia presa à coxa não engordar a coxa.
4. **Sem malha, não chute a grossura.** O boneco de teste não tem malha nas pernas. O raio estimado (15% do osso)
   recusava giros normais, então sem malha só se recusa o que quase se encontra.
5. **Na corrida o apoio é curto.** O calcanhar começava a subir meio passo antes de sair, que é mais tempo do que o pé
   fica no chão correndo (0,13 s). Ele subia antes do pouso, e o tornozelo ficava 4,8 mm fora do lugar. Agora o
   rolamento cabe em 60% do apoio, e o erro foi a zero.

## Testes

`python scripts/run_all_tests.py --ui`: 126 unitários, 96 de contrato, 222 do core no Python do Blender, 75 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais
- **Desvio do balanço:** tem forma fixa (uma senoide).
- **Checagem das pernas:** usa cápsulas, não a malha inteira.
- **Início e fim da corrida:** ela parte e para com um passo de fechamento, sem acelerar nem frear aos poucos.
- **Pulo:** não há pulo parado.
