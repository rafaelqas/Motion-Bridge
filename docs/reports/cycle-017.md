# Relatório do ciclo 17: corrida de impulso em curva, pouso num pé e altura exata (versão 0.17.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
O ciclo 16 terminou com duas limitações:
- a corrida de impulso ia reta;
- o pouso era sempre com os dois pés.

Os relatórios também mostravam o quadril abaixo da altura pedida, de 76% a 95%. Veja o
[ADR-022](../ADR/ADR-022-curva-pouso-e-altura.md).

## Resultado

Trinta casos, todos aprovados: três novos e os 27 do ciclo 16. A verificação de altura agora exige 95%.

| Caso | Comando | Pouso | Altura alcançada | Quadros no ar |
|---|---|---|---|---|
| Miku: pulo com corrida em curva | `run_up_steps` 5, `run_up_direction_deg` −60, `land_on` `left` | esquerdo, e o direito 0,16 s depois | 99,9% | 42 |
| Mimic: pulo com corrida em curva | `run_up_steps` 5, `run_up_direction_deg` 50, `land_on` `right` | direito, e o esquerdo 0,16 s depois | 99,1% | 43 |
| Miku: pulo parado num pé | `distance` 0,6, `land_on` `right` | direito, e o esquerdo 0,16 s depois | 100% | 12 |

- **A curva da Miku:** o corpo vira −30°, −50,5°, −32,9°, −12,6° e −0,6° nas passadas, e no impulso está virado para o
  pulo. Do pé do impulso ao pouso, a distância é a pedida, 1,0.

Altura alcançada nos dez pulos, antes e depois:

| Pulo | Ciclo 16 | Ciclo 17 |
|---|---|---|
| Miku para a caixa | 95% | 99,6% |
| Mimic para baixo | 79% | 96,7% |
| Miku com corrida | 91% | 99,2% |
| Mimic com corrida | 76% | 99,1% |
| Miku para a frente | 91% | 99,3% |
| Mimic no lugar | 93% | 100% |
| Miku com meio giro | 93% | 100% |

Em todos os 30 casos:
- nenhum joelho dobra para trás;
- a perna alcança o pé;
- o pé plantado não escorrega;
- o personagem chega e fica;
- nada muda antes;
- as chaves do animador ficam iguais.

Nos casos com piso, nenhum vértice dos pés entra no chão: no máximo 4,7 mm na Miku e 0 no Mimic.

De cima para baixo: o pulo com corrida em curva da Miku, o mesmo com o Mimic e o pulo parado da Miku num pé.

![corrida em curva e pouso num pé](cycle-017/overview.png)

## Recusas
`run_up_too_short` é testada sem Blender (`tests/unit/test_gait.py`): duas passadas não viram o corpo de −120° para a
frente.

## O que os testes ensinaram
1. **Medir antes de explicar.** Por dois ciclos, a altura que faltava foi atribuída à decolagem. Com o quadril
   medido no topo do voo (`hips_drop_at_top`), a falta deu exatamente 0,02 perna em todos os casos: o agachamento do
   andar valendo também no ar.
2. **Quem corre não corre de lado.** Na primeira corrida em curva, os pés seguiam o corpo e o caminho seguia a
   direção pedida. As canelas da Miku se atravessaram, e a checagem na malha recusou. Agora o caminho sai de para
   onde o corpo está virado.
3. **O banco de testes precisa de chão onde o personagem vai.** A primeira corrida em curva saiu do piso estreito do
   teste (`no_ground_under_foot`). O piso desses casos agora tem quatro pernas de largura.

## Testes

`python scripts/run_all_tests.py --ui`: 133 unitários, 101 de contrato, 234 do core no Python do Blender, 80 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

Na primeira rodada, o teste de integração novo falhou por uma premissa errada do próprio teste: a primeira pegada é
o pé esquerdo, que já fica um pouco à esquerda pela postura, e a curva só começa ali. O teste passou a comparar o mesmo
pé duas passadas depois e a conferir para onde o corpo vira.

## Limitações reais
- **Impulso:** é sempre com um pé, saindo da corrida, ou com os dois, parado.
