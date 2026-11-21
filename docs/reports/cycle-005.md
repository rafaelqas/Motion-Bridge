# Relatório do ciclo 5: pegada sobre um corpo já animado (versão 0.5.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## O caso: o show do Mimic

O `mimic_show.blend` do mantenedor foi usado em cópia, em `build/models/mimic/`, fora do repositório. Ele tem:
- o corpo inteiro animado, com chaves em todos os ossos do braço;
- dedos já animados pelo MotionBridge (clipes `r_abre_aba` e `r_agarra`, uma "pegada" só de dedos);
- o chapéu com quatro Child Of (cabeça → `prop_r` → voo → cabeça) e a influência animada.

No frame 32 o show troca o chapéu da cabeça para a mão: o chapéu **salta 4,6 unidades** para dentro dela,
inclinado e atravessando os dedos. O 0.4.0 recusava esse caso para não sobrescrever nada.

**Resultado com `grasp_object` no 0.5.0:** um comando (`grasp_seconds` 1,0333, que é o frame 32). O braço sai da
animação original, chega à aba no frame 32 e volta a ela, sem nenhuma chave do animador alterada. O chapéu
continua na cabeça até o contato e depois segue a mão até o frame 400, quando a animação dele próprio o leva no
voo, exatamente como antes.

![antes e depois](cycle-005/mimic_show_before_after.png)

![pegada no frame 32](cycle-005/mimic_show_grasp_views.png)

| Verificação, depois do commit | Resultado |
|---|---|
| Modo do braço | `layer` sobre a Action `Mimic_Show` |
| Modo do chapéu | `overlay`, referência no frame 31 e soltura no frame 400 |
| Contato com a aba (malha deformada): polegar / indicador / médio / mínimo | 0,0001 / 0,058 / 0,002 / 0,001 (margem 0,062) |
| Polegar e dedos em lados opostos da aba | sim (polegar +1; dedos −1) |
| Salto do chapéu no frame da pegada | 0,000016 (o show original: 4,62) |
| Chapéu solto da mão até a soltura | deriva máxima de 0,00014 (chapéu de 9,05) |
| Chaves e constraints do animador | iguais (173 itens comparados) |
| Mão fora da janela da pegada (frames 1, 7, 72, 81, 111) | igual ao original (diferença máxima de 0,00002) |
| Chapéu depois da soltura (frames 400 a 430) | igual ao original (diferença 0) |
| Plano validado e curvas gravadas iguais ao plano | sim (dedos 1,80°; camada do braço 0°) |
| Tempo de solução | 4,7 s (1.780 candidatos, 4 válidos, 2 descartados pelo corpo) |

O comando usou `on_conflict: "replace_owned"`, que substitui os clipes `r_abre_aba` e `r_agarra` pela pegada
real. O `r_solta` (frame 397) e os gestos seguintes continuam como estavam.

Relatório completo: [cycle-005/mimic_show_report.json](cycle-005/mimic_show_report.json). Para reproduzir:

```bash
python scripts/dev_blender.py --no-build -- --background build/models/mimic/mimic_show.blend --python scripts/bench_grasp.py -- --character Mimic --object Chapeu_Tyrolean --side right --grasp 1.0333333 --on-conflict replace_owned --out dist/bench/mimic_show
```

O benchmark do ciclo 4 (Mimic limpo, `mimic_lab.blend`) continua aprovado, com o braço em modo `keys`.

## Como funciona (detalhes no [ADR-010](../ADR/ADR-010-pegada-sobre-animacao.md))

- **Braço:** um constraint Action `MB_reach` por osso (*After Original (Full)*) aplica um delta depois da animação do
  corpo. O delta é identidade fora da janela da pegada e, na pegada, a correção que leva a mão à aba.
- **Chapéu:** um empty `MB_hold_Chapeu_Tyrolean`, preso à mão, e um Copy Transforms no fim da pilha, ligado por um
  driver do frame 32 ao 400. Os quatro Child Of do animador continuam lá, intactos.
- **Remoção:** `remove_animation` tira os constraints, a Action, os drivers e o empty.

## O que o show ensinou (cada item virou código ou teste)

1. **A troca do animador acontece no frame da pegada.** Lido no frame 32, o chapéu já estaria dentro da mão. O
   objeto passou a ser lido um frame antes quando a animação dele muda no frame da pegada.
2. **A validação do plano acusava os clipes que o commit ia substituir** (o polegar girava 34,7° num frame ao
   misturar a pegada com o `r_agarra`). Agora a validação assume o `on_conflict` pedido no planejamento.
3. **Chaves a 0,001 frame de distância:** o `r_relax0` gravado com 4 casas termina 0,001 frame antes de a
   pré-forma começar. O Blender guardava só uma das duas chaves, com a interpolação errada, e a fidelidade do
   polegar ia a 3,7°. Agora o planejador junta limites a menos de 0,01 frame. Isso valia para qualquer par de
   clipes, não só para a pegada.
4. **A impressão digital do benchmark** lia a influência animada em frames diferentes e acusava uma falsa
   mudança. Agora a leitura é sempre no mesmo frame.

## Testes

`python scripts/run_all_tests.py --ui`: 92 unitários, 49 de contrato, 141 do core no Python do Blender, 41 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**. Depois disso, a correção da
prévia (silenciar a camada já gravada) entrou com mais um teste. Os 6 testes de integração da pegada e os dois
benchmarks (show e Mimic limpo) foram rodados de novo e passaram.

Velocidade da mão na janela da pegada: o pior passo é de 65,6° num frame, contra 81,0° da animação original
sozinha. A camada não cria movimento mais brusco que o do show.

## Limitações reais

- A soltura é a primeira mudança na animação do próprio objeto. Se o animador quiser que a mão continue segurando
  depois disso, a regra não serve. Não há um parâmetro para escolher outro frame de soltura.
- Na soltura, o objeto volta para onde a animação do animador o coloca. No show isso é o início do voo, que já era
  um corte no original.
- Depois da volta, o chapéu vai para onde a animação original do braço leva a mão, mas segurado pela aba e não
  no ponto que o animador tinha previsto para o `prop_r`. No show ele fica mais alto que no original (frame 50 da
  imagem). Se a coreografia depender do chapéu num lugar exato, o animador precisa ajustar o braço depois.
- Só `pinch`. A pegada de força (`power`) e a mão esquerda em garra continuam pendentes.
