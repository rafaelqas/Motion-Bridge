# Relatório do ciclo 23: menos tokens e o reparo numa chamada (versão 0.23.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Para onde iam os tokens
Uma execução foi medida passo a passo (andar de lado, Codex com plugin, ciclo 22): 13 passos e 574 mil tokens de
entrada, com cerca de 44 mil por passo.
- **As 29 ferramentas do plugin ocupavam cerca de 22 mil tokens** (87 mil caracteres, 88% em esquemas de parâmetros), e
  iam em todo passo.
- **As respostas também ficavam no contexto:** a listagem das ferramentas (41 mil caracteres) e o
  `get_capabilities` (13 mil) eram relidos nos passos seguintes.
- **A IA escreve pouco com o plugin:** 2 a 4 mil tokens de saída, contra 7 a 16 mil sem ele.

## O que mudou
- **Ferramentas enxutas, o novo padrão:**
  - `scene`: personagens, versões, pose inicial em sliders e tamanho da perna;
  - `guide`: o formato de uma operação, curto ou com `detail`;
  - `do` e `batch`: uma operação, ou várias numa chamada;
  - `read_joints`: compacto;
  - `capture_frame`.

  As definições caem para cerca de 1,2 mil tokens. `MOTIONBRIDGE_TOOLS=full` mantém o modo antigo.
- **`repair_animation`:** conserta pés que deslizam e estalos numa chamada, sobre qualquer animação, sem recusa e sem
  ida e volta.

## Medido de novo (mesmo teste do ciclo 22, versões com plugin)

| Versão | Modo completo | Enxuto |
|---|---|---|
| Caminhada, Claude | US$ 0,57 (568 mil lidos do cache) | US$ 0,43 (432 mil) |
| De lado, Claude | US$ 0,57 (403 mil) | US$ 0,52 (365 mil) |
| Caminhada, Codex | 574 mil e 396 mil de entrada | 446 mil e 437 mil |
| De lado, Codex | 574 mil | 314 mil e 453 mil |

- **Qualidade:** igual ou melhor. Zero estalos (com a correção do joelho), pés sem deslizar e braços abaixados.
- **O Claude baixou os braços do T sozinho na caminhada**, que na rodada anterior ele não tinha feito. O `scene` já
  mostra a pose inicial em sliders.
- **No Codex, a variação entre execuções iguais (314 mil contra 453 mil) é maior que o efeito.** Medido por passo, o
  primeiro pedido já custa uns 24 mil tokens, que são do próprio Codex (as instruções e as ferramentas dele). A fatia
  do plugin caiu de cerca de 22 mil para cerca de 1,2 mil. O que sobra é o número de passos (11 a 13), e ele depende de
  como o agente trabalha: ainda lista as ferramentas, lê vários guias e tenta o `walk` duas ou três vezes.

## O reparo
O teste de integração monta uma animação "feita à mão", com chaves nos ossos e sem o MotionBridge: o quadril anda
0,2 perna com as pernas paradas (os pés deslizam junto) e o braço gira 70° num quadro. Uma chamada de
`repair_animation`:
- acha os dois contatos;
- prende os pés (deslizamento depois: abaixo de 0,01 perna);
- mantém o corpo andando como estava animado;
- suaviza o braço para no máximo 30° por quadro, deixando-o igual ao animado longe do estalo;
- e `remove_animation` devolve a animação original.

## Testes
`python scripts/run_all_tests.py`: 139 unitários, 117 de contrato, 256 do core no Python do Blender, 91 de integração
e 29 verificações MCP de ponta a ponta, todos **PASS**. Os testes novos:
- unitários do modo enxuto (o padrão, o tamanho, o `guide`, as respostas compactas);
- contrato do reparo;
- integração do reparo;
- cinco verificações MCP de ponta a ponta do modo enxuto (29 no total).

## Limitações reais
- **O número de passos é do agente.** O plugin agora pesa pouco por passo, mas um agente que explora muito continua
  caro. Os próximos ganhos vêm de reduzir passos: respostas que já dizem o próximo passo, e operações compostas.
- **O reparo cobre pés e estalos.** Braço dentro do corpo e quadril fora do apoio aparecem em `remaining`, sem
  conserto automático.
- **Amostra pequena:** uma ou duas execuções por versão.
