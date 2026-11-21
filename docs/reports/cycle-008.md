# Relatório do ciclo 8: mover o quadril com os pés plantados (`move_hips`, versão 0.8.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## O que mudou no pedido

Ao inspecionar os rigs para "travar os pés", apareceram dois mundos:
- **Mimic:** as pernas são IK, com o pé num osso de controle sem pai. No show, os pés não deslizam.
- **Miku (VRM):** as pernas são FK, e mexer no quadril arrasta os pés.

O que faltava ao agente era a postura: agachar, ir para a frente e passar o peso para um lado com os pés no
lugar. Isso virou `move_hips`, que trata cada tipo de perna do jeito certo e diz qual usou.

![antes e depois](cycle-008/hips_before_after.png)

| Verificação, na pose avaliada depois do commit | Miku (FK) | Mimic no show (IK) |
|---|---|---|
| Pedido | desce 15% da perna e 5% para a esquerda | desce 12% e vai 5% para a frente, sobre o corpo animado |
| Pernas | `solved` / `solved` | `rig_ik` / `rig_ik` |
| Pés, a cada frame da janela | escorregam no máximo **0,000001** (perna de 0,71) | **0,0** (perna de 23,1) |
| Quadril em força total | erro máximo de 0,000003 | erro máximo de 0,00002 |
| Fora da janela | igual | igual |
| Chaves do animador | não há (pose parada) | iguais (161 itens comparados) |
| Plano e camada gravada validados | sim | sim |
| Tempo de solução | 0,4 s | 1,0 s |

Relatórios: [Miku](cycle-008/miku_hips_report.json) e [Mimic](cycle-008/mimic_hips_report.json). Para reproduzir:

```bash
python scripts/dev_blender.py --no-build -- --background build/models/cat_miku/miku_clean.blend --python scripts/bench_hips.py -- --character Armature --down 0.15 --side 0.05 --start 1.0 --duration 2.0 --out dist/bench/miku_hips
```

```bash
python scripts/dev_blender.py --no-build -- --background dist/bench/mimic_show/grasp_result.blend --python scripts/bench_hips.py -- --character Mimic --down 0.12 --forward 0.05 --start 4.0 --duration 1.4 --ease 0.35 --out dist/bench/mimic_hips
```

## O que os testes ensinaram (cada item virou código ou teste)

1. **"Travar os pés" depende do rig.** Num rig IK, o próprio rig planta os pés, e o MotionBridge só move o
   quadril e confere. Numa perna FK, ele resolve a perna. A resposta informa `legs_mode`.
2. **Suavizar depois de resolver faz os pés escorregarem.** Com as pernas resolvidas para o deslocamento cheio e
   os deltas suavizados depois, os pés da Miku escorregaram 3,6% da perna na entrada e na saída. Agora cada chave
   é resolvida para o deslocamento real daquele instante, e o escorregamento caiu para 0,000001.
3. **A camada precisava de posição.** Até aqui ela só girava ossos. Agora também desloca, com curvas de
   `location` e prévia composta.
4. **Uma queda do Blender** (exceção C++) apareceu uma vez no Mimic, com a versão anterior do solver. Ela não se
   repetiu em três execuções da versão final. Fica registrada como observação.

## Testes

`python scripts/run_all_tests.py --ui`: 102 unitários, 67 de contrato, 169 do core no Python do Blender, 52 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais

- Não há inclinação do tronco nem giro do quadril; só deslocamento.
- Não há limpeza automática de pés que deslizam num mocap (detectar contatos e travar). Falta um mocap de teste.
- As pernas FK são resolvidas com o joelho no plano atual. Um agachamento muito fundo pode precisar de um
  controle de joelho (pole), que ainda não existe.
