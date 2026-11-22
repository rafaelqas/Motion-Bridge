# Relatório do ciclo 19: o passo de junta controlado (versão 0.19.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
O ciclo 18 terminou com uma limitação: os tempos do passo de junta eram fixos. O pé de trás descia 40% de um passo
depois da última passada, e os dois ficavam meio passo no chão. Veja o
[ADR-023](../ADR/ADR-023-pes-do-impulso.md), atualizado.

## Resultado

Trinta e seis casos, todos aprovados: dois novos e os 34 do ciclo 18.

| Caso | Pedido | Medido no plano | Altura alcançada |
|---|---|---|---|
| Miku: junta rápida, mantém 80% | `gather_seconds` 0,12, `gather_stance_seconds` 0,12, `gather_keep` 0,8 | o pé desce 0,12 s depois, e os dois empurram 0,12 s depois disso | 99,2% |
| Mimic: junta longa, freia a 35% | `gather_seconds` 0,30, `gather_stance_seconds` 0,35, `gather_keep` 0,35 | 0,30 s e 0,35 s | 99,8% |

Mantendo menos velocidade, a corrida precisa ser mais rápida: no Mimic, 40,5 unidades/s para 20 de distância.

Em todos os 36 casos:
- nenhum joelho dobra para trás;
- a perna alcança o pé;
- o pé plantado não escorrega;
- o personagem chega e fica;
- nada muda antes;
- as chaves do animador ficam iguais.

![passo de junta controlado](cycle-019/overview.png)

## Recusas
Testadas sem Blender (`tests/unit/test_gait.py`):

| Pedido | `reason` |
|---|---|
| Contato de 90% com o pé de trás descendo junto com a última passada | `gather_too_fast` (precisa de pelo menos 0,084 s; a resposta traz `min_gather_seconds`) |
| Dois pés no chão por 0,03 s | `stance_too_short` |

Com o contato padrão (40%), o pé de trás já está no ar quando a última passada pousa, então pode descer no mesmo
instante (`gather_seconds` 0). A recusa só vem quando o balanço não teria tempo.

## Testes

`python scripts/run_all_tests.py --ui`: 136 unitários, 101 de contrato, 237 do core no Python do Blender, 81 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais
Nenhuma das limitações registradas nos ciclos 14 a 18 sobrou para as pernas.
