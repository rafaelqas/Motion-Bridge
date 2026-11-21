# Relatório do ciclo 12: chão irregular e ponto do pé (`walk.ground`, `contact`, versão 0.12.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045.

## Por que este ciclo
É a primeira etapa do plano para as limitações do ADR-016:
- o `walk` só andava em chão plano;
- o ponto controlado era sempre o tornozelo.

Agora o agente escolhe a altura do chão por pegada (`given`) ou aponta as malhas da cena (`surface`), e escolhe qual
ponto do pé vai ao lugar pedido (`contact`). Veja o [ADR-017](../ADR/ADR-017-chao-e-ponto-do-pe.md).

## Resultado

Quinze casos: quatro novos e os onze do ciclo 11, repetidos para provar que nada piorou.

| Caso | Comando | Passos | Altura do chão | Inclinação | Balanço | Escorrega (máx.) | Afunda no chão (máx.) |
|---|---|---|---|---|---|---|---|
| Miku: sobe três degraus | `surface`, 4 pegadas com `contact: "heel"` | 4 | 0,319 | 0° | 0,085 (o `lift`) | 0,00018 | 0,0060 |
| Miku: rampa de 10° | `surface`, `distance` 1,5 (por intenção) | 4 | 0,228 | 10,0° | 0,085 | 0,00018 | 0,0068 |
| Mimic: desce dois degraus | `surface`, 4 pegadas com `contact: "heel"` | 4 | −5,78 | 0° | 3,73 (subiu de 2,78) | 0,000008 | 0,000001 |
| Miku: degrau sem malha | `given`, `at.up` 0,08 | 2 | 0,08 | 0° | 0,085 | 0,00018 | — |
| Os 11 casos do ciclo 11 | chão plano | iguais | 0 | 0° | o `lift` | iguais ao ciclo 11 | — |

Unidades do mundo de cada cena: a perna da Miku mede 0,71 e a do Mimic, 23,1. "Afunda no chão" é o quanto o
vértice mais baixo do pé desce abaixo de onde estava em relação ao chão no início, medido em todos os quadros. O
limite é 1% da perna (0,0071 na Miku).

Em todos os casos:
- **nenhum joelho dobra para trás** em nenhum quadro;
- as validações do plano e da animação gravada passam;
- a perna alcança o pé;
- o personagem chega e continua no destino;
- nada muda antes do andar;
- as chaves do animador ficam iguais.

Nos casos de superfície, cada pé pousa apoiado no chão como estava no início:
- na Miku, com erro máximo de 0,0002;
- no Mimic, 0,012 (0,05% da perna).

Nos casos com pegadas, o tornozelo pousa a no máximo 0,00004 do ponto pedido. Os onze casos antigos dão as mesmas
pegadas, a mesma queda do quadril (8,8% da perna na Miku, 6,5% no Mimic) e o mesmo escorregamento do ciclo 11.

Na escada, o pé não precisou subir além do `lift`, porque ele sobe antes de avançar. Na descida do Mimic, o primeiro
balanço subiu de 2,78 para 3,73, para a sola passar pela borda da plataforma. O valor aparece em
`footfalls[0].swing_lift`.

### As pernas, de perfil, quadro a quadro
A câmera agora acompanha o lado do corpo em cada quadro. A seta vermelha é a dobra do joelho e a azul, a frente do
pé; as duas devem apontar para o mesmo lado.

Miku subindo a escada (o pé sobe antes de avançar e pousa inteiro no degrau):

![escada](cycle-012/miku_stairs_legs.png)

Miku na rampa (o sapato inclina com a rampa):

![rampa](cycle-012/miku_ramp_legs.png)

Mimic descendo (pernas com IK do próprio rig):

![descida](cycle-012/mimic_stairs_down_legs.png)

O giro de 90° pisando do ciclo 11, que antes ficava ambíguo quando a Miku estava de costas para a câmera. Agora ela
está sempre de perfil, e os joelhos dobram para a ponta do pé em todos os quadros:

![giro](cycle-012/miku_pivot_legs.png)

Para reproduzir a escada:

```bash
python scripts/dev_blender.py -- --background build/models/cat_miku/miku_clean.blend --python scripts/bench_walk.py -- --character Armature --build-ground '{"steps": [{"from": 0.35, "to": 0.8, "height": 0.15}, {"from": 0.8, "to": 1.25, "height": 0.30}, {"from": 1.25, "to": 3.0, "height": 0.45}]}' --payload '{"start_seconds": 1.0, "steps_per_second": 1.2, "footfalls": [{"foot": "left", "at": {"forward": 0.27, "left": 0.06}, "contact": "heel"}, {"foot": "right", "at": {"forward": 0.59, "left": -0.06}, "contact": "heel"}, {"foot": "left", "at": {"forward": 0.91, "left": 0.06}, "contact": "heel"}, {"foot": "right", "at": {"forward": 0.93, "left": -0.06}, "contact": "heel"}]}' --out dist/bench/walk_stairs
```

## Recusas
Testadas no Blender (`tests/integration_blender/test_walk_ground.py`). Cada uma devolve `INVALID_PARAMETER` com
`reason`, `footfall` e `field`, e nada é gravado:

| Pedido | `reason` |
|---|---|
| Pegada com `at.up` de 0,6 perna | `step_too_high` |
| Pé com só a planta sobre o degrau | `foot_off_edge` |
| Pé fora de todos os `ground_objects` | `no_ground_under_foot` |
| Pé numa rampa de 45° | `slope_too_steep` |
| Muro de 0,7 perna entre o pé e onde ele pousa | `swing_hits_ground` |

O motor também recusa, antes de chamar o Blender: `given` sem `footfalls`, `surface` sem `ground_objects`,
`ground_objects` fora de `surface`, e `at.up` fora de `given` (`tests/contracts/test_walk_contracts.py`).

## O que os testes ensinaram
1. **Medir os vértices encontrou um defeito antigo.** A nova verificação `no_foot_in_the_ground` mostrou os dedos da
   Miku afundando 1,7 cm (2,4% da perna) no auge do rolamento do calcanhar, também no chão plano. O pé girava inteiro
   em torno da articulação dos dedos, e o que estava à frente dela descia.
   - Isso existia desde a 0.10.0; o benchmark media só o tornozelo e a planta.
   - Agora o osso dos dedos fica plano, e o afundamento caiu para 0,6 a 0,7 cm, nos vértices da dobra.
2. **A ponta dos dedos não é rígida com o pé.** Corrigidos os dedos, a verificação de folga do balanço ainda tratava a
   ponta como presa ao pé rolado e levantava o balanço sem necessidade (0,185 em vez de 0,085 no chão plano). Agora a
   ponta usa a orientação plana dos dedos.
3. **Um erro meu no benchmark, pego pelo plugin.** No primeiro rascunho da descida, montei a plataforma acima dos pés
   do Mimic, deixando-o dentro dela. O plugin recusou com `swing_hits_ground` (a sola precisaria subir 1,9 perna para
   sair). O benchmark agora aceita `floor` abaixo dos pés.
4. **Ponta estimada não é medida.** No boneco de teste, sem malha nem osso de dedo, o pé passou a rolar sobre uma
   ponta estimada (1,3 vez o osso do pé), e o teste de integração viu a planta escorregar 2,6 mm. Sem malha, o
   rolamento voltou a ser sobre a ponta do osso; `foot_points` agora diz, por pé, de onde vieram os pontos.
5. **Build desatualizado engana.** Uma rodada sem reconstruir a extensão mostrou números antigos. Toda medida deste
   relatório foi refeita com o build final.

## Testes

`python scripts/run_all_tests.py --ui`: 118 unitários, 88 de contrato, 206 do core no Python do Blender, 69 de
integração, 24 verificações MCP de ponta a ponta e 23 passos de UI, todos **PASS**.

## Limitações reais
- **Chão estático:** é lido no quadro de início e não pode se mover durante o andar.
- **Limites por passo:** no máximo meia perna de altura e 30° de inclinação.
- **Dobra entre pé e dedos:** com os dedos planos, os vértices dessa dobra ainda descem até 1% da perna no auge do
  rolamento.
- **Escada por intenção:** um passo pode cair na borda e ser recusado (`foot_off_edge`). Nesse caso, use `footfalls`.
- **Fora deste ciclo:** pernas cruzadas e corrida (próximas etapas do plano).
