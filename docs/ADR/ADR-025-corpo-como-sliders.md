# ADR-025: o corpo como sliders, junto com as operações prontas

**Status:** aceito (ciclo 22, M5)

## Contexto
No teste das quatro versões de uma caminhada (Claude e Codex, com e sem o plugin), o plugin deixou a animação umas
quatro vezes mais rápida e acertou os pés, mas:
- os braços do Mimic ficaram abertos em T, porque o `walk` gira o braço a partir da pose de repouso do rig, e nenhum
  agente percebeu, porque eles só pediam "ande";
- o passo ficou largo e o tronco reto, e as pernas pareciam se esticar à frente do corpo;
- nada permitia um andar fora do pronto (cauteloso, de lado, encostado na parede) nem corrigir só uma parte.

A filosofia do projeto é controle mais garantias, não presets. O `walk` tinha virado um preset que decidia o corpo
todo.

## Decisão

### Sliders por junta (`pose_joints`, `read_joints`)
- **O zero é um corpo neutro:** em pé, reto, braços e pernas pendurados, pés para a frente. Cada osso de membro é
  girado o mínimo da direção de repouso até pendurado. Assim, os mesmos valores dão a mesma pose em qualquer rig, e a
  pose de repouso aparece como um valor (o T do Mimic lê `out 90`).
- **Eixos com nome, não ângulos de Euler:**
  - membro (braço, coxa, mão): `forward` e `out` inclinam o osso a partir de pendurado, como um vetor de giro (juntos
    inclinam na diagonal, sem trava de cardã), e `twist` gira em torno dele;
  - dobradiça: `bend` (cotovelo para a frente, joelho para trás) e o `twist` do antebraço;
  - cadeia (coluna, pescoço, cabeça) e quadril: `forward`, `side` e `twist`, divididos pela cadeia, e os
    deslocamentos do quadril em comprimentos de perna.
- **Cada junta gira no referencial que o pai carrega:** mexer no braço leva o antebraço junto.
- **Valores absolutos ou somados** (`mode: "add"`) à animação de baixo. Um eixo que nenhuma chave dá segue a animação
  de baixo. Entre chaves, interpolação cúbica monótona, que não passa do valor das chaves e, portanto, não passa dos
  limites.
- **Pernas com IK:** quando o rig move a perna com IK (alvo e polo, como o Mimic), o plugin calcula a pose da perna,
  coloca o alvo onde o pé cai e o polo no mesmo giro em torno da perna que ele tinha. O IK cai na pose pedida.

### Garantias como verificação, não como geração
- **Contatos declarados** (`contacts`) prendem o pé onde ele está quando o contato começa, e a perna é resolvida para
  mantê-lo. Uma perna que nenhuma chave cita fica com o pé onde a animação de baixo o tem.
- **Em cada amostra, na pose avaliada:**
  - o pé preso não escorrega, e a perna alcança;
  - nenhum pé fica abaixo de onde fica em repouso;
  - o joelho não dobra para trás;
  - o quadril fica a no máximo 0,3 perna dos pés apoiados;
  - braço e tronco, ou uma perna e a outra, não se atravessam (cápsulas da pele, confirmado na malha deformada);
  - nenhum osso gira mais de 30° num quadro;
  - e o valor está dentro dos limites da junta.

  Só conta o que esta operação piora em relação à animação de baixo.
- **Cada problema traz correções**, verificadas pelo mesmo laço do ADR-024. Exemplos: o quadril de volta sobre os pés,
  mais baixo para a perna alcançar, mais tempo entre chaves (as chaves e os contatos depois andam junto) e o membro
  mais para fora.

### Operações prontas e sliders juntos
- **O balanço dos braços** do `walk` sai da pose que uma operação anterior segura (`from: "held_pose"`), em vez da pose
  de repouso. Basta abaixar os braços com `pose_joints` antes de andar.
- **O `walk` devolve `contacts`** no formato do `pose_joints`. Para revisar as pernas: `read_joints` na caminhada,
  remover o `walk` e mandar as chaves editadas com esses contatos. Por cima, `mode: "add"`.
- **Correção do andar:** o passo padrão cai de 0,8 para 0,65 perna; o corpo inclina 4° à frente em torno das
  articulações do quadril (`lean_deg`); e o corpo segue os pés um pouco à frente no tempo (8% de um passo, nada no
  começo e no fim). Medido: o quadril fica no meio dos pés nas fases de dois apoios (+0,03 perna em média).

### O joelho que estalava no `walk`
- **O defeito:** no pouso, a perna de IK do Mimic travava reta num quadro.
- **As causas:**
  - o alcance era medido até a cabeça do pé, e não até a ponta da canela que o IK leva ao alvo;
  - a perna podia ficar tão reta quanto de pé.
- **A correção:**
  - alcance pelo comprimento dos ossos;
  - no meio da caminhada, no máximo 97,5% esticada;
  - o giro do joelho é medido por quadro e recusado acima de 30° (`knee_too_fast`).

  Corrida e pulo têm 45°, porque dobram rápido sem estalar.

## Alternativas descartadas
- **Só limitar os sliders, sem verificar a pose inteira:** um quadril deslocado com os pés presos é uma combinação de
  valores válidos, um a um, que derruba o corpo. As garantias que importam são da pose inteira.
- **Ângulos de Euler por osso:** dependem do eixo de cada rig e da ordem, e o mesmo valor daria poses diferentes em
  rigs diferentes.
- **Tirar o `walk`:** o procedural acerta o que é chato de acertar à mão (sola plantada, passo, quadril). No teste,
  sem o plugin, os dois modelos fizeram passos de um quarto de perna, agachados.

## Consequências
- O agente pode posar o corpo inteiro com poucos números e corrigir só o que precisar, por cima do procedural.
- **Limitações:**
  - a checagem do corpo usa cápsulas da pele e confirma na malha só quando elas se aproximam;
  - o chão dos sliders é plano, na altura de repouso dos pés (escadas continuam com o `walk`);
  - no IK, o joelho é o rig quem decide: o plugin confere o pé e o lado do joelho, não a posição exata.

## Validação
- `tests/contracts/test_joint_contracts.py`: juntas e eixos do rig, interpolação sem passar do valor, recusa com
  correções verificadas (limite, alcance, rapidez com chaves e contatos movidos), camada segurada, contatos do `walk`.
- `tests/integration_blender/test_joints.py`: os sliders leem de volta o que foi pedido, `forward 90` aponta para a
  frente, contatos que prendem pés FK e IK num agachamento, recusa e `adjust` do corpo fora do apoio e da rapidez, e o
  balanço do `walk` a partir dos braços abaixados.
