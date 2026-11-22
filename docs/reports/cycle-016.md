# Relatório do ciclo 16: pulo com corrida, pulo em superfícies, desvio com vários picos (versão 0.16.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
O ciclo 15 terminou com três limitações:
- o pulo só funcionava em chão plano;
- não havia pulo com corrida;
- o desvio tinha um pico só.

Veja o [ADR-021](../ADR/ADR-021-pulo-com-corrida-e-superficies.md).

## Resultado

Vinte e sete casos, todos aprovados: quatro novos e os 23 do ciclo 15, repetidos.

| Caso | Comando | Pouso | Topo pedido → subida do quadril medida | Quadros no ar | Chegou |
|---|---|---|---|---|---|
| Miku: pulo para a caixa | `jump`, `distance` 0,8, `height` 0,15, caixa de 0,25 perna | +0,177 | 0,283 → 0,269 (95%) | 24 | 0,8 de 0,8 |
| Mimic: pulo para baixo | `jump`, `distance` 25, `height` 0,1, piso 0,4 perna abaixo | −9,25 | 2,31 → 1,84 (79%) | 11 | 25 de 25 |
| Miku: pulo com corrida | `jump`, `distance` 1,2, `height` 0,25, `run_up_steps` 4 | 0 | 0,177 → 0,161 (91%) | 36 | 3,06 de 3,06 |
| Mimic: pulo com corrida | `jump`, `distance` 40, `height` 0,2, `run_up_steps` 5 | 0 | 4,63 → 3,54 (76%) | 43 | 128,5 de 128,5 |

- **Os pulos com corrida:** a corrida da Miku chega a 1,75 unidade/s (2,5 pernas/s), e a do Mimic, a 62,3 (2,7
  pernas/s). A distância do pé do impulso ao pouso é exatamente a pedida.
- **Subida do quadril:** a medida fica abaixo do topo pedido. Na decolagem, as pernas esticadas puxam o quadril um
  pouco para baixo para alcançar os pés, e o arco parte dessa altura. No Mimic, com pernas mais longas e mais
  retas, a perda é maior (76% a 79%).

Em todos os 27 casos:
- nenhum joelho dobra para trás;
- a perna alcança o pé;
- o pé plantado não escorrega (no máximo 0,00018 na Miku);
- o personagem chega e fica;
- nada muda antes;
- as chaves do animador ficam iguais.

Nos casos com chão de verdade, nenhum vértice dos pés entra no chão: no máximo 4,5 mm na Miku e 0 no Mimic.

**Desvio com vários picos:** no giro no lugar da Miku, os desvios ficam a 10% e a 90% do balanço. No balanço mais
difícil da passarela, quatro lombadas, entre 45% e 70%, formam um desvio largo.

De cima para baixo: o pulo da Miku para a caixa, o pulo do Mimic para baixo, o pulo com corrida da Miku e o do
Mimic. A câmera acompanha o personagem.

![pulos em superfícies e com corrida](cycle-016/overview.png)

## Recusas
Testadas no Blender, com nada gravado:

| Pedido | `reason` |
|---|---|
| Pulo de 0,5 perna para cima de uma caixa de 0,2 | `jump_too_high` (o topo seria 0,7 perna) |
| Pulo parado de 0,8 perna de altura | `jump_too_high` |
| Pulo parado de 2 pernas com 0,1 de altura | `takeoff_too_flat` |

Também testadas sem Blender: `drop_too_deep` e `jump_too_long` com corrida (12 pernas pediriam mais de 7,2
pernas/s).

## O que os testes ensinaram
1. **No ar, a média dos pés não serve.** A primeira versão do corpo do pulo com corrida usava a média dos pés, e no
   voo a velocidade caía de 5 para 3,4 pernas/s. Agora o corpo tem um só perfil de velocidade, e as pegadas seguem
   o corpo. O voo tem velocidade constante, e no impulso o corpo fica 0,22 perna à frente do pé.
2. **O teste precisa medir o chão também no plano.** Com um piso de verdade debaixo do pulo, a ponta do pé da Miku
   afundava 8,1 mm, e no andar, 6,9 mm. Antes, a verificação de chão só rodava com degraus. A causa não era o
   agachamento, que dava o mesmo resultado com metade da profundidade. Era o rolamento do calcanhar sobre uma ponta
   do pé pesada metade no pé e metade nos dedos.
3. **Medir a pele em vez de recusar.** O plugin calcula, nos pesos da malha, até onde o calcanhar rola sem a pele
   descer mais que 0,008 perna. A Miku ficou com 18,9° no lugar de 25° a 30°, e o Mimic com os 30° pedidos.

## Testes

`python scripts/run_all_tests.py --ui`: 131 unitários, 100 de contrato, 231 do core no Python do Blender, 79 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais
- **Corrida de impulso:** vai reta na direção do pulo, virando o corpo só nas primeiras passadas.
- **Pouso:** é sempre com os dois pés.
