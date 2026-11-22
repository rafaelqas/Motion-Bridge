# Relatório do ciclo 13: controle do braço (`move_arm`, versão 0.13.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
A análise do show do Mimic, feito por IA, mostrou que os braços são o centro da cena (a pose "SHOW", os golpes e o
"YEAH") e também onde estão os piores defeitos: estalos de até 152° num único quadro. Faltava ao agente um controle
geral de braço. Veja o [ADR-018](../ADR/ADR-018-controle-do-braco.md).

## Resultado

Quatro casos no Mimic, todos aprovados:

| Caso | Comando | Pulso onde pedido (máx.) | Maior giro por quadro | Cotovelo (giro máx. por quadro) | Atravessa o corpo |
|---|---|---|---|---|---|
| Pose "SHOW" | direito aberto para o lado, palma para cima, cotovelo para baixo; esquerdo reto para cima, palma para a frente; `hold` | 0,00003 | 21,2° | 14,3° | nunca |
| Golpes ("stabs") | 4 chaves: à frente, ao lado, em cima e para baixo, em 0,3 a 0,45 s cada | 0,00003 | 20,6° | 19,0° | nunca |
| "YEAH" | os dois braços abrem passando por uma chave (`pass_through`) e sobem | 0,00004 | 29,6° | 29,3° | nunca |
| Pose "SHOW" sobre a animação da IA | os dois braços de 2,0 s a 6,0 s, com 0,5 s de entrada e 0,4 s de saída | 0,00003 | 18,1° na janela* | 18,5° | nunca |

O braço mede 18 unidades do mundo. O limite por quadro é 30°, medido em relação ao osso pai, como no
`validate_animation`.

\* O benchmark mede até um quadro depois da janela e acusa 29,0° no quadro 194. Esse quadro já é a animação da IA, no
começo dos golpes dela.

Em todos os casos:
- o cotovelo aponta para onde foi pedido, com 0° de erro;
- a torção do antebraço fica dentro de ±100° a partir do polegar para cima (90° na palma para cima);
- as validações do plano e da animação gravada passam sem nada novo;
- nada muda antes da janela;
- as chaves do animador ficam iguais.

Frente e lado em cada chave. As linhas são a pose "SHOW", os golpes, o "YEAH" e a pose sobre o show, com o chapéu na mão:

![poses do braço](cycle-013/arm_poses.png)

## Recusas
Testadas no Blender (`tests/integration_blender/test_arm.py`), com nada gravado:

| Pedido | `reason` |
|---|---|
| Pulso a 1,13 braço do ombro | `hand_out_of_reach` |
| Pulso quase no ombro | `elbow_overfolded` |
| Braço à frente, cotovelo para baixo, palma para fora | `forearm_twisted` |
| Braço reto à frente, palma para a frente | `palm_along_forearm` |
| Pulso reto para trás | `shoulder_beyond_range` |
| Braço aberto para o lado com o cotovelo "para fora" | `elbow_along_arm` |
| Do braço caído ao braço erguido em 0,04 s | `too_fast` |

No Mimic, as recusas também apontaram pedidos ruins meus. Cada uma veio com o motivo e o que mudar:
- a primeira versão dos golpes descia em 0,3 s (38° por quadro);
- a pose sobre o show tinha 0,3 s de entrada.

## O que os testes ensinaram
Foram sete correções de desenho, todas achadas pelo benchmark ou por uma recusa.

1. **Cotovelo por ângulo confunde.** Com o braço erguido, "baixo" vira "trás", e +90° apontava o cotovelo para a
   cabeça. Agora é uma direção no referencial do peito.
2. **Linha reta passa pelo ombro.** Interpolar o pulso em linha reta levava o cotovelo para dentro do tronco. Agora o
   pulso anda em arco.
3. **O blend da camada não é controlado.** Entre a animação da IA e a pose, ele passava a palma por dentro do corpo.
   Agora a entrada e a saída são chaves lidas da animação, com as mesmas checagens, e as bordas são exatamente a
   animação.
4. **"Ponto dentro do corpo" não funciona em robô.** O teste pela normal da face mais próxima acusou o Mimic parado:
   são muitas peças que se cruzam. Agora a checagem usa interseção de superfícies, relativa à animação, e pistões não
   contam como corpo.
5. **O resolvedor antigo virava.** Girando a partir da pose da animação, ele virou o braço 91° num quadro quando
   animação e alvo eram opostos. O novo `HingeArm` constrói a dobradiça a partir dos três pontos, e o rolamento de cada
   osso vem da animação nas bordas e vai até a dobradiça nas chaves.
6. **A torção mora no antebraço.** Com a torção no punho, a mão girava 36° por quadro em relação ao antebraço. E a
   mão interpolada no referencial do peito girava no sentido contrário ao cotovelo: 274° de antebraço para ir da palma
   para baixo à palma para cima. Agora a mão é interpolada em relação ao antebraço, e a torção fica no antebraço.
7. **O tranco do tronco não é do braço.** Medida no mundo, a velocidade culpava o braço pelo agachamento brusco da IA.
   Agora é medida em relação ao osso pai, como no `validate_animation`.

## Testes

`python scripts/run_all_tests.py --ui`: 123 unitários, 94 de contrato, 217 do core no Python do Blender, 72 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais
- **Limites humanos médios:** 150° de dobra, ±100° de torção e 35° do ombro para trás.
- **A mão não é checada contra o corpo:** ela pode encostar nele.
- **Ombro:** a clavícula não se move. Para encolher os ombros, use `body_gesture`.
- **Custo:** a checagem do corpo avalia a malha duas vezes por quadro. No Mimic, uma pose leva de 1 a 3 minutos.
