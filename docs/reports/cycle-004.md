# Relatório do ciclo 4: pegar objetos (`grasp_object`, versão 0.4.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Benchmark proposto pelo mantenedor: o Mimic tira o próprio chapéu

O modelo é do mantenedor e foi usado em cópia, em `build/models/mimic/`, fora do repositório. A mão direita do Mimic
tem 4 dedos (sem anelar), proporções de robô e o polegar pendurado sob a palma. Antes de construir, o laboratório
([grasp-lab-mimic.md](grasp-lab-mimic.md)) mostrou dois pontos:
- a calibração estava certa;
- os gestos fixos atravessam o objeto, e sem posicionar a mão a aba fica fora do alcance dos dedos.

**Resultado com `grasp_object`:** um comando, com o chapéu na cabeça em T-pose. O braço sobe e a mão chega à aba.
O polegar fica por cima e os três dedos por baixo. O chapéu passa para a mão sem salto e o braço volta carregando-o.

![sequência](cycle-004/mimic_hat_sequence.png)

![pegada](cycle-004/mimic_hat_grasp_views.png)

| Verificação, na malha deformada depois do commit | Resultado |
|---|---|
| Contato com a aba: polegar / indicador / médio / mínimo | 0,009 / 0,031 / 0,034 / 0,033 (margem 0,062) |
| Polegar e dedos em lados opostos da aba | sim (polegar −1; dedos +1) |
| Nenhum dedo ou a palma dentro do corpo (cabeça) | sim (33 candidatos descartados por isso) |
| Salto do chapéu no frame da pegada | 0,000002 |
| Chapéu solto da mão até o fim | deriva máxima de 0,000035 |
| Plano validado (limites, continuidade, tempo) e curvas gravadas iguais ao plano | sim (dedos 1,56°, braço 0°) |
| Tempo de solução | 5,7 s (1.784 candidatos, 8 válidos) |

Relatório completo: [cycle-004/mimic_hat_report.json](cycle-004/mimic_hat_report.json). Para reproduzir:
`scripts/bench_grasp.py`.

## O que o benchmark ensinou (cada item virou código ou teste)

1. **Unidades:** o chapéu está em unidades do mundo, e o esqueleto, em escala de 0,264. Tudo passou a ser medido em
   unidades da armature.
2. **Contato visto pelo modelo, mas não pela malha:** o critério de "polegar oposto" pela normal da face mais próxima
   falhava na borda da aba. Agora o lado é medido pela normal da própria parte segurada.
3. **Pegada pelo lado de dentro da copa:** a malha da copa é aberta em cima. Isso levou a preferir a borda mais
   externa e a checar colisão com o próprio corpo.
4. **Eixo de fechamento errado:** a linha entre as pontas abertas aponta ao longo dos dedos. O certo é a direção em
   que polegar e indicador se aproximam no contato. Achado no teste com um disco no rig A, onde nada era aceito.
5. **Polegar girando 44,7° por frame:** a pré-forma durante a aproximação resolveu (continuidade abaixo de 30°).
6. **Câmeras por marcador e compositor** atrapalhavam a captura de imagem. Agora são desligados e restaurados
   durante a captura, que também corta o que fica à frente da mão.

## Testes

`python scripts/run_all_tests.py --ui`: 91 unitários, 46 de contrato (9 da pegada), 137 do core no Python do
Blender, 40 de integração (5 da pegada), 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais

- Só `pinch` (uma borda fina entre polegar e dedos). Segurar um cabo na palma (`power`) ainda não existe.
- O braço não pode ter chaves próprias no intervalo da pegada. É o caso do `mimic_show.blend`, cujo corpo está todo
  animado: o MotionBridge recusa em vez de sobrescrever. Uma camada sobre a animação do corpo é o próximo passo.
- O objeto não pode ter animação nem constraints próprias (no show, o chapéu tem quatro Child Of).
- A mão esquerda em garra (3 dedos) ainda não foi testada como pegada.
- Contato medido com margem de 1,2 % do comprimento do dedo; não há física nem atrito.
