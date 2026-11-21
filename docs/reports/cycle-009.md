# Relatório do ciclo 9: tronco e gestos de corpo (`move_torso`, `body_gesture`, versão 0.9.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Resultado

Sete casos, cada um com um comando. Quatro no Mimic, por cima do show já animado e com a pegada do chapéu
gravada, e três na Miku, parada.

![antes e depois](cycle-009/body_gestures.png)

| Caso | Comando | Erro na pose avaliada | Fora da janela | Chaves do animador |
|---|---|---|---|---|
| Mimic: tronco | `bend_deg` 30, `twist_deg` 25 | 0,0° | igual | iguais |
| Mimic: `nod` | 2 vezes, 18° | 0,0° | igual | iguais |
| Mimic: `shrug` | clavículas, 14° | 0,0° | igual | iguais |
| Mimic: `wave` (garra esquerda) | 3 balanços, 22°, `replace_owned` sobre os gestos do show | 0,0° | igual | iguais |
| Miku: tronco | `bend_deg` 35, `side_deg` 15 | 0,0° | igual | (pose parada) |
| Miku: `shake` | 2 vezes, 25° | 0,0° | igual | (pose parada) |
| Miku: `shrug` | `shoulder.L/R`, 14° | 0,0° | igual | (pose parada) |

Tempos de solução: 0,3 s a 1,7 s. Relatórios em `cycle-009/*.json`. Para reproduzir um caso:

```bash
python scripts/dev_blender.py --no-build -- --background dist/bench/mimic_show/grasp_result.blend --python scripts/bench_body.py -- --character Mimic --op body_gesture --payload '{"gesture": "wave", "side": "left", "start_seconds": 8.6, "duration_seconds": 1.6, "on_conflict": "replace_owned"}' --out dist/bench/mimic_wave
```

**Sinais conferidos na pose**, na cabeça e no referencial de cada personagem:
- `side_deg: +20` move a cabeça para a esquerda do personagem (+X);
- `bend_deg: +25` move para a frente (-Y);
- `twist` gira em torno do eixo vertical.

## O que os testes ensinaram (cada item virou código ou teste)

1. **Quatérnios de animação não são unitários.** O `wave` do Mimic deixava a mão até 2,9° fora do pedido. Medindo
   chave por chave, o erro acompanhava a norma do quatérnio do antebraço no show (0,9365 no pior frame). O Blender
   normaliza ao avaliar, mas o solver de dois ossos e o cálculo do delta não normalizavam. Corrigido na base comum:
   - `wave`: de 2,9° para 0,0°;
   - `point_at` no show: de 0,9° para 0,0°;
   - a pegada no show continua aprovada.
2. **Benchmark sem a política do commit:** a política `on_conflict` não chegava ao commit, e o conflito com os
   gestos do show aparecia como falha. O benchmark agora repassa a política.
3. **Leitura de imagem engana:** a flexão para a frente, na direção da câmera, confundia a leitura da inclinação
   lateral da Miku. O sinal foi conferido numericamente, como registrado acima.

## Testes

`python scripts/run_all_tests.py --ui`: 102 unitários, 73 de contrato, 175 do core no Python do Blender, 57 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais

- **Ainda não há** mãos na cintura nem braços cruzados: precisam de contato da palma e de colisão entre braço e
  corpo, num ciclo próprio sobre o `touch`.
- **O `wave` usa uma posição fixa da mão** em relação ao ombro (acima e ao lado da cabeça). Ainda não é possível
  acenar "para alguém" numa direção.
- **O `nod` e o `shrug` são sutis.** Com as amplitudes padrão, podem precisar de `amplitude_deg` maior em cenas
  vistas de longe.
- **A Miku não tem a mão calibrada** nesta cópia, então o `wave` só foi testado no Mimic e no rig A.
