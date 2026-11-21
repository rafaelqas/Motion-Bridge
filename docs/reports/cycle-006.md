# Relatório do ciclo 6: olhar para um alvo (`look_at`, versão 0.6.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## O caso: o Mimic olha para o chapéu enquanto o tira

O ponto de partida foi o resultado do ciclo 5: o `mimic_show.blend`, em cópia, com a pegada do chapéu já
gravada. Um comando:

```json
{"operation": "look_at", "character_id": "Mimic",
 "payload": {"target": {"object": "Chapeu_Tyrolean"}, "start_seconds": 0.3, "duration_seconds": 2.4, "output": "plan"}}
```

Nenhum osso nomeado, nenhum eixo informado e nenhuma calibração extra. O MotionBridge encontrou:
- o pescoço (`neck_01`–`neck_03`);
- a cabeça (`head`);
- os olhos (`eye_l`, `eye_r`), sem confundir com as órbitas e pálpebras;
- a direção do rosto a partir dos olhos, com confiança alta.

![antes e depois](cycle-006/mimic_look_before_after.png)

Na linha de cima, só a pegada: o Mimic olha para a frente o tempo todo. Embaixo, com `look_at`: os olhos e a
cabeça sobem para o chapéu quando ele sai da cabeça e o acompanham até o braço esticado.

| Verificação, na pose avaliada depois do commit | Resultado |
|---|---|
| Olhar no chapéu, a cada frame em força total (32 frames) | 32 dentro de 2°; mediana 0,0° (sem o olhar: 77,6°) |
| Chaves em que o chapéu ainda está na cabeça | 22 (de 0,3 s a 1,0 s): neutras e relatadas |
| Chaves no limite (pescoço 30°, cabeça 45°, olhos 30°) | 5, logo que o chapéu sai da cabeça, e relatadas |
| Chapéu movido pelo olhar | não (0,00005, ruído numérico) |
| Cabeça fora da janela | igual à original |
| Chaves e constraints do animador | iguais (163 itens comparados) |
| Plano e camada gravada validados | sim (camada 0°) |
| Tempo de solução | 1,4 s (73 chaves, uma por frame) |

Relatório completo: [cycle-006/mimic_look_report.json](cycle-006/mimic_look_report.json). Para reproduzir, a
partir do resultado do benchmark da pegada (`dist/bench/mimic_show/grasp_result.blend`):

```bash
python scripts/dev_blender.py --no-build -- --background dist/bench/mimic_show/grasp_result.blend --python scripts/bench_look.py -- --character Mimic --object Chapeu_Tyrolean --start 0.3 --duration 2.4 --out dist/bench/mimic_look
```

## O que o show ensinou (cada item virou código ou teste)

1. **Olhar para algo preso à própria cabeça é impossível.** Com o chapéu ainda na cabeça, girar a cabeça move o
   alvo junto. O solver supunha o alvo parado e chegou a relatar 22° de erro onde a realidade era 134°.
   - Agora cada chave é verificada na cena reavaliada.
   - Um alvo que se move com a cabeça deixa a chave neutra e é relatado (`target_follows_head_ranges`, aviso
     `LOOK_TARGET_ON_HEAD`).
2. **A interpolação entre chaves também move o que está na cabeça.** Com chaves a cada 2 frames, o frame 31
   (chapéu ainda na cabeça) ficava a meio caminho entre uma chave neutra e uma mirada. A cabeça girava, o
   chapéu ia junto e o hold da pegada, regravado no commit, passava a segurar o chapéu 4,4 unidades fora da
   mão.
   - Agora o olhar só entra depois que o alvo sai da cabeça, com peso 0 na primeira chave livre.
   - O benchmark ganhou a verificação `target_not_moved_by_the_look`.
3. **Chaves espaçadas não acompanham um alvo rápido.** A cada 2 frames, sobraram até 8° de erro entre as chaves
   (o braço do show gira até 81° por frame). O padrão passou a ser uma chave por frame, com custo de 1,4 s
   contra 0,8 s.
4. **O critério do benchmark era frouxo.** Na primeira versão, ele aceitava qualquer resultado quando o solver
   relatava um limite. Agora ele mede todos os frames inteiros em força total e só tolera os frames das chaves
   que o solver relatou como limitadas.

## Testes

`python scripts/run_all_tests.py --ui`: 100 unitários, 55 de contrato, 155 do core no Python do Blender, 44 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**. Os benchmarks da pegada (show
e Mimic limpo) continuam aprovados.

## Limitações reais

- **A ordem das operações importa entre pegada e olhar.** Um olhar gravado depois da pegada é resolvido sobre
  ela. Uma pegada resolvida antes de um olhar para outro alvo, que gire a cabeça enquanto o chapéu ainda está
  nela, precisaria ser refeita. O MotionBridge ainda não avisa disso.
- **Detecção por nome:** cobre o rig A, Mixamo, o Mimic e nomes VRM. Rigs com nomes arbitrários precisam de
  `payload.bones`. A Miku (VRM) ainda não foi testada de verdade, só os nomes no teste unitário.
- **Sem pálpebras e sem piscar:** isso fica para o M3, junto com o rosto.
- **A virada é sempre pelo caminho mais curto.** Não há controle de inclinação lateral (o "tilt" curioso da
  cabeça).
