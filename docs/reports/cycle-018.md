# Relatório do ciclo 18: com quais pés o pulo sai (versão 0.18.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
O ciclo 17 terminou com uma limitação: o impulso era sempre com os dois pés parado, ou com o pé da última passada
na corrida. Veja o [ADR-023](../ADR/ADR-023-pes-do-impulso.md).

## Resultado

Trinta e quatro casos, todos aprovados: quatro novos e os 30 do ciclo 17.

| Caso | Comando | Impulso | Altura alcançada | Quadros no ar |
|---|---|---|---|---|
| Miku: corrida, saindo com os dois pés | `run_up_steps` 4, `take_off` `both` | o esquerdo junta em 2,86 s, e os dois saem em 3,04 s | 99,9% | 36 |
| Mimic: corrida, saindo com os dois pés | `run_up_steps` 4, `take_off` `both` | igual | 99,9% | 38 |
| Miku: pulo parado num pé | `take_off` `right`, `land_on` `left` | o esquerdo sai em 1,12 s, e o direito empurra em 1,40 s | 98,3% | 11 |
| Mimic: corrida, saindo com o esquerdo | `run_up_steps` 4, `take_off` `left` | o esquerdo é o da última passada | 100% | 37 |

- **A distância** do pé do impulso ao pouso é a pedida em todos os casos.
- **Saindo com os dois pés,** o corpo freia à metade da velocidade, então a corrida precisa ser mais rápida: 1,81
  unidade/s na Miku (2,6 pernas/s) para 0,8.

Em todos os 34 casos:
- nenhum joelho dobra para trás;
- a perna alcança o pé;
- o pé plantado não escorrega;
- o personagem chega e fica;
- nada muda antes;
- as chaves do animador ficam iguais.

Nos casos com piso, nenhum vértice dos pés entra no chão: no máximo 4,2 mm na Miku.

De cima para baixo: a corrida da Miku saindo com os dois pés, a do Mimic e o pulo parado da Miku num pé.

![pés do impulso](cycle-018/overview.png)

## O que os testes ensinaram
1. **No passo de junta, o corpo freia.** Com a velocidade da corrida mantida nos 0,36 s de apoio duplo, o corpo
   passaria 1,4 perna à frente dos pés. Saindo com os dois pés, a velocidade vira altura, e o corpo voa à metade dela.
2. **Escolher o pé pela primeira passada, não pelo número de passadas.** O agente pede quantas passadas quer. O
   plugin escolhe qual pé começa, de modo que a última passada caia no pé pedido.

## Testes

`python scripts/run_all_tests.py --ui`: 135 unitários, 101 de contrato, 236 do core no Python do Blender, 81 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais
- **Passo de junta:** os tempos são fixos (o pé desce 40% de um passo depois, e os dois ficam meio passo no chão).
