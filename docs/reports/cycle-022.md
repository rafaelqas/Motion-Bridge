# Relatório do ciclo 22: o corpo como sliders, e quanto custa animar com e sem o plugin (versão 0.22.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## O teste de custo, rodada 1
Uma caminhada de corpo inteiro do Mimic (uns 4 passos), feita quatro vezes:
- **1:** Claude Opus 5.5 sem o plugin;
- **2:** Claude Opus 5.5 com o plugin;
- **3:** Codex com GPT-6.2-Sol sem o plugin;
- **4:** Codex com GPT-6.2-Sol com o plugin.

**Como foi medido:** mesmo pedido em texto, mesma cópia limpa do Mimic, cada um numa sessão nova e sem janela, com a
instrução de fazer em uma passada e sem microcorreções. Os scripts e os resultados brutos estão em
`docs/reports/cycle-022/`.

**O que a rodada mostrou:**
- **Tempo:** com o plugin, os dois modelos ficaram umas 4 vezes mais rápidos.
- **Pernas:** os pés ficaram perfeitos, com passos de verdade. Sem o plugin, os dois andaram agachados, com passos de
  um quarto de perna.
- **Braços:** as duas versões com plugin deixaram os braços abertos em T. O `walk` girava o braço a partir da pose de
  repouso do rig, e nenhum agente percebeu.
- **Passo e tronco:** o passo largo e o tronco reto davam a impressão de pernas se esticando à frente do corpo.

Isso levou ao [ADR-025](../ADR/ADR-025-corpo-como-sliders.md).

## O que mudou
- **`pose_joints` e `read_joints`:** o corpo inteiro como sliders, medidos a partir de um corpo neutro (braços e
  pernas pendurados). Têm contatos declarados que prendem os pés, e cada amostra é verificada, com recusa e correções
  prontas para:
  - contato que escorrega e perna que não alcança;
  - pé abaixo do chão e joelho invertido;
  - quadril fora do apoio;
  - membro dentro do corpo;
  - 30° por quadro;
  - limites das juntas.
- **O `walk`:**
  - o balanço dos braços sai da pose que a IA definiu;
  - a resposta devolve os contatos, para revisar a caminhada com sliders;
  - avisa quando os braços começam erguidos (`ARMS_RAISED`);
  - o passo padrão caiu de 0,8 para 0,65 perna;
  - o tronco inclina 4° em torno do quadril, e o corpo segue os pés um pouco à frente.

## O teste, rodada 2
Rodei de novo as versões com plugin da caminhada para a frente. As versões sem plugin não dependem do código que
mudou, então seguem os números da rodada 1. Também rodei as quatro versões de um andar fora do pronto: 4 passos
cautelosos para a esquerda, como numa beirada, com joelhos dobrados, corpo baixo e braços um pouco abertos.

### Custo

| Versão | Tempo do agente | Consumo |
|---|---|---|
| Caminhada, 1. Claude sem plugin | 4 min 57 s | US$ 0,76 (preço de API), 16 mil tokens de saída |
| Caminhada, 2. Claude com plugin | 1 min 8 s | US$ 0,57, 3,7 mil de saída |
| Caminhada, 3. Codex sem plugin | 4 min 23 s | 617 mil de entrada (567 mil em cache), 7,2 mil de saída |
| Caminhada, 4. Codex com plugin | 1 min 15 s | 396 mil de entrada (363 mil em cache), 1,7 mil de saída |
| De lado, 1. Claude sem plugin | 5 min 1 s | US$ 0,65, 13,5 mil de saída |
| De lado, 2. Claude com plugin | 1 min 12 s | US$ 0,57, 3,7 mil de saída |
| De lado, 3. Codex sem plugin | 2 min 21 s | 221 mil de entrada (199 mil em cache), 3,9 mil de saída |
| De lado, 4. Codex com plugin | 1 min 24 s | 574 mil de entrada (530 mil em cache), 2,1 mil de saída |

- **Fora do tempo do agente:** abrir o Blender com a ponte leva de 5 a 50 s (na primeira abertura depois de ligar o
  computador). Quem usa o plugin já está com o Blender aberto.
- **Limites dos planos** (em pontos inteiros, então grosseiros):
  - Claude, 5 h: de 13% para 19% nas três execuções da rodada 2;
  - Codex, 5 h: +1 ponto na caminhada com plugin, +5 no de lado sem plugin, +4 no de lado com plugin.
- **No Codex, a entrada é dominada pelas descrições das ferramentas do plugin**, que vão inteiras em toda chamada.
  Mesmo mais rápido, o de lado com plugin gastou mais tokens de entrada que sem plugin. Encurtar essas descrições é
  a próxima economia.

### Qualidade (mesmo medidor em todas)

| Versão | Pés deslizando (estrito) | Joelho invertido | Estalos | Braços (graus de pendurado) | Observação |
|---|---|---|---|---|---|
| Caminhada, 1. Claude sem plugin | 0,013 perna | 0 | 0 | 16 | passos de 0,26 perna, agachado |
| Caminhada, 2. Claude com plugin | 0 | 0 | **1 quadro (joelho, 34,2°)** | **90 (em T)** | passos reais; o agente não usou os sliders |
| Caminhada, 3. Codex sem plugin | 0 | 0 | 0 | 19 | passos de 0,36 perna, agachado |
| Caminhada, 4. Codex com plugin | 0 | 0 | **1 quadro (joelho, 30,7°)** | 15 | passos reais (andou menos: 1,25 perna), braços baixados e balançando |
| De lado, 1. Claude sem plugin | 0 | 0 | 0 | 49 | corpo baixo o tempo todo (0,13 a 0,15 perna) |
| De lado, 2. Claude com plugin | 0 | 0 | 0 | 46 | começa no T e sai dele em 0,4 s |
| De lado, 3. Codex sem plugin | 0 | 0 | 0 | 25 | corpo baixo o tempo todo |
| De lado, 4. Codex com plugin | 0 | 0 | 0 | 35 | termina em pé, menor deslocamento (0,76 perna) |

**Sobre a medida dos pés:** na primeira medida, que contava como apoiado o pé a menos de 0,02 perna do chão, os
passos de lado com plugin pareciam deslizar até 0,065 perna. Eram os quadros em que o pé já está saindo do chão
(esses passos levantam pouco o pé). Com o critério estrito (0,003 perna), o deslizamento é zero.

## O que os testes ensinaram
1. **No andar fora do pronto, a vantagem do plugin é o tempo, não a qualidade.** Os quatro saíram sem defeito medido.
   O cuidado do pedido (pés que não deslizam, joelhos dobrados) os modelos conseguiram sozinhos, em mais tempo.
2. **Um agente só usa o controle que sabe que precisa.** O Claude com plugin repetiu o braço em T, porque o pedido não
   falava dos braços e nada o avisava. Agora o `walk` avisa (`ARMS_RAISED`) e diz como abaixá-los.
3. **Medir errado parece defeito.** O deslizamento das versões com plugin era o critério do medidor nos quadros de
   saída do pé.
4. **O tronco "atrasado" não estava atrás:** o quadril ficava no meio dos pés. Era o passo longo, o tronco reto e o
   joelho esticado no pouso. Agora o quadril fica 0,03 perna à frente do meio dos pés, em média, nos dois apoios.

## O joelho que estalava (corrigido depois da rodada 2)
Nas duas caminhadas com plugin, o joelho do Mimic girou 34,2° e 30,7° num quadro, acima dos 30° prometidos.
- **O que acontecia:** quadro a quadro, no pouso de cada pé o joelho ia de 34° dobrado a 0° num quadro. No quadro
  seguinte, a ponta da canela ficava 1,2 unidade longe do alvo do IK: a perna não alcançava, e o IK esticava tudo.
- **As causas:**
  - o alcance de uma perna de IK era medido até a cabeça do pé, mas o IK leva a ponta da canela ao alvo, e no Mimic
    ela fica 1,2 unidade (5% da perna) longe da cabeça do pé;
  - a perna podia ficar tão reta quanto de pé parado.
- **A correção:**
  - o alcance é o comprimento dos ossos;
  - no meio da caminhada a perna estica no máximo 97,5%;
  - o `walk` mede o giro do joelho por quadro e recusa acima de 30° (`knee_too_fast`).

  Corrida e pulo têm limite de 45°: ali a perna dobra rápido e contínuo, sem estalo (no correr humano, o joelho chega
  a uns 40° por quadro a 24 fps).
- **Medido de novo, por fora do plugin:**
  - o joelho gira no máximo 14,9° por quadro;
  - no meio da caminhada o joelho fica dobrado pelo menos 20°;
  - zero estalos e zero deslizamento dos pés.

## Testes
`python scripts/run_all_tests.py`: 136 unitários, 115 de contrato, 251 do core no Python do Blender, 90 de integração
e 24 verificações MCP de ponta a ponta, todos **PASS**. O benchmark de pernas (36 casos de caminhada, corrida e pulo,
no Mimic e na Miku) passa inteiro com o limite novo do joelho. Os testes novos:
- `tests/contracts/test_joint_contracts.py`;
- `tests/integration_blender/test_joints.py`.

## Limitações reais
- **Checagem do corpo nos sliders:** usa cápsulas da pele e confirma na malha só quando elas se aproximam.
- **Chão dos sliders:** plano, na altura de repouso dos pés. Escadas continuam com o `walk`.
- **Joelho no IK:** é o rig quem decide. O plugin confere o pé e o lado do joelho, não a posição exata.
- **Custo de tokens no Codex:** as descrições das ferramentas pesam.
- **Amostra pequena:** uma execução por versão. A variação entre execuções não foi medida.
