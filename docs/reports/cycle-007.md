# Relatório do ciclo 7: apontar e tocar (`point_at` e `touch`, versão 0.7.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## O caso: a mão em garra do Mimic, no meio do show

A mão direita do Mimic segura o chapéu do frame 32 ao 400, então o teste usou a **esquerda**: a garra de 3 dedos
que o mantenedor apontou como difícil. A base é o show com a pegada do ciclo 5 já gravada, com o corpo inteiro
animado. Foram dois comandos, cada um numa janela em que a mão esquerda está livre dos clipes do show:

```json
{"operation": "point_at", "character_id": "Mimic", "payload": {"side": "left", "target": {"object": "Estrela_0"},
 "start_seconds": 8.6, "duration_seconds": 1.2, "ease_in_seconds": 0.35, "ease_out_seconds": 0.35}}
{"operation": "touch", "character_id": "Mimic", "payload": {"side": "left", "target": {"object": "Mimic", "bone": "spine_04"},
 "touch_seconds": 5.9, "approach_seconds": 0.5, "hold_seconds": 0.2, "return_seconds": 0.3}}
```

![apontar e tocar](cycle-007/mimic_point_touch.png)

Na primeira linha, a garra sobe e aponta a estrela do cenário com o indicador, com os outros dedos dobrados, e
depois volta ao movimento do show. Na segunda, ela cruza o corpo e pousa no próprio peito.

| Verificação, na pose e na malha avaliadas depois do commit | `point_at` | `touch` |
|---|---|---|
| Resultado em força total, a cada frame | linha do dedo a no máximo **0,9°** da estrela (antes: mediana de 168°) | pele do dedo no peito: folga 0, afundamento **0,02** (margem 0,18) |
| Mão fora da janela | igual à original | igual à original |
| Chaves do animador | iguais (161 itens comparados) | iguais |
| Plano e camada gravada validados | sim (camada 0°) | sim (camada 0,0001°) |
| Tempo de solução | 1,1 s | 11,5 s |

Relatórios: [point](cycle-007/mimic_point_report.json) e [touch](cycle-007/mimic_touch_report.json). Para reproduzir,
a partir de `dist/bench/mimic_show/grasp_result.blend`:

```bash
python scripts/dev_blender.py --no-build -- --background dist/bench/mimic_show/grasp_result.blend --python scripts/bench_aim.py -- --character Mimic --mode point --side left --object Estrela_0 --start 8.6 --duration 1.2 --ease 0.35 --out dist/bench/mimic_point
```

```bash
python scripts/dev_blender.py --no-build -- --background dist/bench/mimic_show/grasp_result.blend --python scripts/bench_aim.py -- --character Mimic --mode touch --side left --object Mimic --bone spine_04 --start 5.9 --duration 0.2 --approach 0.5 --back 0.3 --out dist/bench/mimic_touch
```

## O que os testes ensinaram (cada item virou código ou teste)

1. **O raio do osso não basta para encostar.** O osso chegava exato ao alvo (erro de 0,0002), mas a pele do dedo
   ficava a 0,0066 de uma caixa: o dedo chega inclinado e a ponta do rig A é reta. Agora o contato é calibrado
   na malha, no instante do toque, e a mão desliza na normal até a pele encostar.
2. **"Toque o peito" não é o ponto mais próximo do osso.** No rig A, ele caía na lateral do tronco, embaixo do
   ombro, e o dedo entrava na caixa do ombro. Agora, para partes do corpo, o ponto é a frente da parte (um raio
   do osso para a frente do personagem, levemente inclinado para o lado da mão).
3. **Teste de "dentro da superfície".** Orientar a normal pelo contato é ambíguo perto de quinas. Vale a normal da
   própria face.
4. **Os dedos voltam ao que eram.** O gesto de apontar é temporário: um clipe final devolve o estado lido da
   timeline. No contrato, um punho anterior volta a ser punho.

## Testes

`python scripts/run_all_tests.py --ui`: 102 unitários, 62 de contrato, 164 do core no Python do Blender, 49 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais

- **O `touch` é lento em malhas grandes:** 11,5 s no Mimic, porque cada chave do toque avalia a malha inteira
  para medir o contato. Dá para otimizar avaliando só os vértices do dedo.
- **O antebraço não é controlado:** o `point_at` mira a linha do dedo, mas a palma pode ficar para baixo ou para
  o lado conforme a pose de partida.
- **O ponto de toque numa parte do corpo é sempre a frente dela.** "Em cima do ombro" ou "nas costas" ainda
  pedem um ponto ou outro osso.
- **Clipes do show na janela:** sem janela livre, o agente precisa de `on_conflict`. No show, a mão esquerda tem
  ondas e gestos espalhados e um `point` falso (`l_aponta`, 7,07 s).
