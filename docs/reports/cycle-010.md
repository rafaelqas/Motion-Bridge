# Relatório do ciclo 10: andar (`walk`, versão 0.10.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Resultado

Oito casos, cada um com um único comando `walk`. A Miku tem pernas FK, resolvidas pelo MotionBridge. O Mimic tem
pernas IK do próprio rig, e nele o MotionBridge move os controles dos pés.

![tiras do andar](cycle-010/walk_strips.png)

![pegadas](cycle-010/footprints.png)

| Caso | Comando | Passos | Pé plantado escorrega (máx.) | Chegou | Giro |
|---|---|---|---|---|---|
| Miku: para a frente | `distance` 1,5 | 4 | 0,00018 (0,03% da perna) | 1,5 | 0° |
| Miku: passo lateral | `distance` 0,6, `direction_deg` 90, `face` `keep` | 6 | 0 | 0,6 | 0° |
| Miku: virar no lugar | `turn_deg` 90 | 3 | 0 | 0 | 90,0° |
| Miku: até um alvo | `target` (1,2; −1,2; 0), `stop_distance` 0,3 | 4 | 0,00018 | 1,397, parou a 0,300 | 45,0° |
| Mimic: para a frente | `distance` 40 | 4 | 0,000007 | 40 | 0° |
| Miku: de costas | `distance` 1,0, `direction_deg` 180, `face` `keep` | 4 | 0,00018 | 1,0 | 0° |
| Mimic: de costas | `distance` 30, `direction_deg` 180, `face` `keep` | 4 | 0,000007 | 30 | 0° |
| Mimic: sobre o show | `distance` 40, a partir de 5,3 s | 4 | 0,00001 | 40 | 0° |

Em todos os casos:
- **nenhum joelho dobra para trás** em nenhum frame do andar (medido na animação gravada, frame a frame);
- as duas validações passam (do plano e da animação gravada);
- a perna alcança o pé;
- o personagem continua no destino depois do andar;
- nada muda antes do andar;
- as chaves do animador ficam iguais (161 curvas no show).

Tempos de solução: de 0,7 s a 2,9 s. Relatórios em `cycle-010/*.json`. Para reproduzir um caso:

```bash
python scripts/dev_blender.py -- --background build/models/cat_miku/miku_clean.blend --python scripts/bench_walk.py -- --character Armature --payload '{"target": {"point": [1.2, -1.2, 0]}, "stop_distance": 0.3, "start_seconds": 1.0}' --out dist/bench/walk_miku_target
```

O benchmark mede tudo na animação gravada, frame a frame:
- **Pé plantado:** a ponta do pé, que é o ponto que fica no chão também enquanto o calcanhar sobe.
- **Chegada e giro:** a camada comparada com a animação do próprio personagem no mesmo frame. Por isso a medida vale
  também sobre o show.
- **Validação:** falhas que já existiam na cena antes do andar não contam. O show tem 4 transições rápidas de dedos
  no frame 31, nos gestos dele mesmo.

## O que os testes ensinaram (cada item virou código ou teste)

0. **O joelho da perna da frente dobrava para trás, e eu não vi.** Na primeira versão entregue, a Miku dobrava o
   joelho ao contrário em 31 frames (o usuário viu nos renders; eu tinha lido o quadro como "perna cruzando").
   - **Causa:** a direção do joelho vinha da posição do joelho em relação à linha nova quadril→pé. Quando o pé
     avança, essa linha inclina para a frente e o joelho de uma perna reta fica atrás dela.
   - **Correção:** a direção agora vem do plano em que a própria perna dobra, ou da frente do pé quando ela está reta.
   - **Garantia:** o solver mede o joelho em cada chave e recusa a operação se ele inverter (`knee_reversed`; o
     `move_hips` também). O benchmark mede em todos os frames da animação gravada (`knees_never_reversed`): pegou os
     31 frames no pacote antigo e dá 0 no novo, nos 8 casos.
   - **Perna IK sem pole:** a proteção também barrou um caso real no teste de integração. Sem pole target, o próprio
     IK do Blender decide para onde dobrar e escolheu para trás. Como ele parte da rotação atual dos ossos, a coxa
     e a canela agora recebem um ponto de partida já dobrado para a frente.

   ![antes e depois](cycle-010/knees_before_after.png)

1. **Perna reta, joelho indefinido.** Com a perna quase esticada, a direção do joelho vinda da pose não diz nada, e o
   solver de dois ossos trocava de solução entre frames. Isso fazia o pé escorregar 7 mm. Agora o joelho recebe uma
   leve preferência para a frente do corpo (`pole_hint` em `_two_bone`).
2. **A Miku fica em pé com a perna mais esticada que a folga.** Exigir 1,5% de folga baixava o quadril 1 cm já antes
   de o andar começar. Agora a folga parte de quanto a própria animação estica a perna. E nos frames em que nada se
   move, a perna fica exatamente como na animação, sem passar pelo solver.
3. **A suavização do quadril invadia o começo.** O máximo na janela de suavização puxava o quadril para baixo antes
   do primeiro passo. Nas bordas, a curva agora parte de zero, sem nunca ficar acima do que as pernas precisam.
4. **Sem rolamento do pé, o quadril descia 13% da perna** no apoio duplo e parecia agachado. Com o calcanhar subindo
   sobre a ponta do pé antes de sair do chão, desce 8,8% na Miku e 6,5% no Mimic, incluindo os 2% de agachamento
   mínimo.
5. **Medir fora dos frames inteiros engana.** Entre duas chaves, a camada interpola rotações e não a posição do pé.
   O render usa frames inteiros, e é neles que o benchmark mede.
6. **Rig IK tem folga própria.** No Mimic, a canela não encosta exatamente no pé nem na própria animação. A
   verificação conta só o que passa dessa folga.

## Testes

`python scripts/run_all_tests.py --ui`: 112 unitários, 82 de contrato, 194 do core no Python do Blender, 61 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais

- **Sem batida de calcanhar:** o pé pousa plano. O rolamento só existe na saída do pé.
- **Caminho reto:** uma curva vira vários comandos `walk` em sequência.
- **Terreno plano:** os pés ficam na altura que a animação lhes dá. Ainda não há escada nem rampa.
- **Depois do andar, o deslocamento fica no `root`.** Se a animação girar o `root` depois, o deslocamento gira junto.
  Rigs sem `root` levam o deslocamento no quadril.
- **O tronco não gira em oposição ao quadril** (contra-rotação da coluna). Isso pode ser combinado com `move_torso`
  na mesma janela, porque as duas operações não usam os mesmos ossos.
