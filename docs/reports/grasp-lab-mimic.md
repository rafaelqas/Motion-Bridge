# Laboratório de pegada no Mimic (2026-11-20)

Objetivo: antes de construir alcance e pegada, saber (1) se a calibração do Mimic está certa e (2) se, com a mão no
lugar, os gestos atuais fecham bem em volta de um objeto. Arquivos de trabalho em `build/models/mimic/` (cópias); os
originais em `E:\Modelos ps` não foram tocados. A medida é malha contra malha: vértices de cada dedo (por grupo de
vértices) contra a superfície do objeto.

## 1. Calibração do zero no Mimic limpo (`Mimic_com_chapeu.blend`)

- Detecção: polegar `medium` (direção de flexão estimada), indicador, médio e mínimo `high`; anelar ausente
  (`FINGER_NOT_MAPPED`, correto para essa mão de 4 dedos).
- Spread `high` nos três dedos longos; oposição do polegar `medium`; spread do polegar `low`.
- Por imagem: cada dedo fecha para a palma e a oposição cruza o polegar sobre a palma. **Calibração correta.**

![calibração](grasp-lab-mimic/calib_sheet.png)

## 2. Cilindro na palma (raio = 35 % do comprimento da palma, 1,12 unidades)

| Pose | Polegar | Indicador | Médio | Mínimo |
|---|---|---|---|---|
| aberta | **já dentro** (−0,06) | 0,32 | 0,38 | 0,44 |
| `grip` | dentro −1,05 | dentro −0,76 | dentro −0,72 | dentro −0,62 |
| `fist` | dentro −0,54 | dentro −0,70 | dentro −0,68 | dentro −0,82 |
| `pinch` | dentro −1,03 | 0,10 | 0,35 | 0,30 |
| 1º contato na varredura | (dentro desde 0) | curl 0,55 | curl 0,60 | curl 0,60 |

Valores: menor distância ao objeto; negativo = profundidade dentro dele. Os dedos longos **conseguem** encostar (curl
0,55–0,60), mas os gestos usam curvaturas fixas (`grip` = 0,7) e atravessam o cilindro em até 2/3 do raio. O polegar do
Mimic, na pose de repouso, já aponta para dentro do volume onde o objeto fica.

![cilindro](grasp-lab-mimic/cylinder_sheet.png)

## 3. Aba do chapéu na mão

Posicionei o chapéu por uma regra simples (aba paralela à palma, borda voltada para o pulso). A aba ficou à frente
das pontas dos dedos, e não entre o polegar e os dedos: nenhum gesto a segura. Como a aba é uma casca aberta, a
medida "dentro/fora" pelo sinal da normal também deixa de valer; um teste de pegada precisa detectar o cruzamento da
superfície entre um passo e outro.

![chapéu](grasp-lab-mimic/hat_sheet.png)

## Conclusões

1. A calibração não é o problema.
2. Os gestos não conhecem o objeto: com a mão no lugar certo, fecham demais e atravessam. Fechar cada dedo até o
   contato com a malha resolve os dedos longos (contato existe em curl 0,55–0,60).
3. O polegar e o encaixe do objeto na mão são o difícil: escolher onde a mão fica em relação ao objeto (ou o objeto
   em relação à mão) decide se a pegada é possível. Uma regra fixa falhou aqui, como o braço do show falhou no frame 31.
   Isso confirma que a pegada precisa incluir o posicionamento da mão.
