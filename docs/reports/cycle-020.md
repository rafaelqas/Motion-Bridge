# Relatório do ciclo 20: o show do Mimic refeito com o MotionBridge (versão 0.20.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## O que foi feito
O show *Mimic Broadway* (474 quadros, 30 fps, com música) foi animado antes por uma IA, sem o plugin, e tinha
defeitos medidos no ciclo 13. Ele foi refeito numa cópia com o plugin, uma operação por batida da música
(`scripts/demo_mimic_show.py`). O vídeo é renderizado por `scripts/render_show_video.py`.

- **Base:** as chaves do Mimic deram lugar a uma base limpa, com a pose do primeiro quadro parada. A mandíbula do
  original foi mantida, porque o rosto é do M3.
- **Composição:** 26 operações, todas aceitas pelo plugin no fim:
  - virar para a plateia (`walk`) e pegar o chapéu pela aba (`grasp_object`);
  - o agachamento (`move_hips`) e a postura do SHOW (`walk` com pegadas);
  - os braços do SHOW e os sete golpes (`move_arm`), o olhar (`look_at`) e as mãos (`animate_gesture`);
  - a descida de três degraus reais da escada (`walk` com `ground: "surface"`);
  - o agachamento final, a postura e as batidas de pé (`move_hips`, `walk`), com o peito girando (`move_torso`);
  - o YEAH com o arremesso do chapéu (`move_arm`) e os olhos seguindo o chapéu no ar (`look_at`).
- **O chapéu:** mantém o mecanismo do próprio show (um `Child Of` para cada dono). O plugin o carrega enquanto a mão
  segura. O voo foi refeito como um arco, da mão nova até a cabeça nova, para nada pular. O voo é animação de
  objeto feita pelo script, não uma operação do plugin.

![o show refeito](cycle-020/show.png)

## Antes e depois (medido quadro a quadro, no mesmo script)

| Defeito | Original (IA) | MotionBridge |
|---|---|---|
| Quadros com o joelho dobrado para trás | 169 (esquerdo) e 184 (direito) | **0** |
| Perna esticada além do comprimento | até 1,195 perna | no máximo 0,994 |
| Pé solto da canela (IK sem alcançar) | até 0,21 perna | no máximo 0,008 |
| Ponta do pé dentro do degrau | 0,074 perna | **0** |
| Tornozelo abaixo da superfície | 0,167 perna | **0** |
| Quadros com algum osso girando mais de 40° num quadro | 39 (pior: a coxa gira 154° no q. 264, e a mão 152° no q. 402) | **0** (pior: 34°, a canela num passo da escada) |
| Violações do `validate_animation` | 4 | **0** |

As medidas completas estão em `cycle-020/medidas_original.json` e `cycle-020/medidas_motionbridge.json`.

Em cima, o original; embaixo, o MotionBridge, nos quadros com defeito no original:

![antes e depois](cycle-020/antes_depois.png)

## O que o plugin recusou (e por quê estava certo)
Cada recusa evitaria um defeito visível no vídeo:

| Pedido | Recusa |
|---|---|
| Braço direito entrando no SHOW em 0,2 s | `too_fast`: 63° num quadro |
| Golpe 4→5 com o cotovelo trocando de "baixo" para "fora" em 5 quadros | `too_fast`: 66° num quadro |
| Preparo do arremesso com a palma para cima | `forearm_twisted`: 170° de torção (o limite é 100°) |
| Braço esquerdo descendo do YEAH | `too_fast`: 133° num quadro (passaria pelo braço reto para cima) |
| Braço esquerdo subindo para o YEAH, por outra pose | `too_fast`: 104°, depois 35° e 33° |
| Mãos relaxadas sobre os dedos que o show antigo já tinha feito com o plugin | `CHANNEL_CONFLICT` (o script remove as operações antigas antes) |

## O que o show mostrou no plugin (e foi corrigido)
1. **Caminhadas em sequência eram recusadas.** Uma caminhada segurava o personagem no lugar para sempre, então a
   descida da escada não podia vir depois da postura do SHOW. Agora uma operação que começa depois que a caminhada
   terminou continua dela (contrato 1.17): é calculada sobre a camada e registra `continues_from`. Remover a
   anterior primeiro é recusado (`has_dependents`).
2. **A verificação dos pés contava a camada duas vezes** nesse caso e acusava erros de 4,8 e 48 unidades. Agora o
   erro medido é 0,001 a 0,002.
3. **A mensagem de conflito** dizia "grasp" para qualquer operação.

## O que aprendi no processo
1. **Um Blender por vez.** O EEVEE travou várias vezes, e eu concluí cedo demais que "o EEVEE em segundo plano não
   funciona nesta máquina". A causa era rodar duas ou três instâncias ao mesmo tempo (a montagem e os testes de
   render), disputando a placa de vídeo. Sozinho, o render em segundo plano funciona: 474 quadros em 10 minutos.
2. **Ponto de retomada desde o começo.** Cada montagem completa leva de 10 a 15 minutos, e eu acertei as poses dos
   braços refazendo tudo a cada recusa. Com o ponto salvo antes do YEAH, cada ajuste passou a levar de 2 a 3
   minutos.
3. **Chaves de braço com folga.** Poses vizinhas devem manter a direção do cotovelo, e as entradas precisam de 0,6
   a 1 s.

## Limitações reais
- **As poses dos braços foram escolhidas por mim.** O plugin garante que são possíveis e sem estalos, não que são
  as melhores para o show.
- **Contato na aba:** dois dos quatro dedos encostam no chapéu (indicador e médio, a menos de 0,02). O polegar fica
  a 0,35, e o mínimo, a 0,22.
- **Fim do show:** os braços ficam erguidos no YEAH até o fim, porque descer pelo braço reto para cima foi recusado.
- **Batidas de pé:** o padrão é mais simples que o do original (três batidas).
- **Fora do escopo do plugin:** a boca é a do original, e o voo do chapéu é animação de objeto.
- **Coro, câmeras e luzes:** não foram mexidos.

## Testes
`python scripts/run_all_tests.py --ui`: 136 unitários, 102 de contrato, 238 do core no Python do Blender, 81 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**. O teste de integração novo
(`test_later_operations_continue_from_the_travel`) confere no Blender quatro coisas: o `move_hips` depois de uma
caminhada agacha onde ela terminou, com os pés parados; uma segunda caminhada continua dali; remover a primeira é
recusado; e uma operação no meio da caminhada continua sendo conflito.
