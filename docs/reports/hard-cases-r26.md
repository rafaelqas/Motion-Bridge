# Casos difíceis, segunda rodada (versão 0.26.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045. **Data:** 02/12/2026.

Repete o [teste de casos difíceis](hard-cases.md) com o plugin 0.26.0. A primeira rodada foi com o 0.23.0.

Entre as duas rodadas o plugin ganhou:
- a pegada que envolve o objeto;
- o assento como contato;
- as recusas para objetos da cena;
- a palma contra a outra mão (`palm_on {hand}`).

## O que mudou no teste
- **Copo de tamanho real:** raio 1,2 e altura 3,3, ou seja, 8 cm por 11 cm. O antigo tinha raio 3 e altura 8, quase um
  balde. O texto da tarefa só muda nas medidas.
- **As duas mãos do Mimic já vêm calibradas,** gravadas dentro do arquivo das três cenas.
- **O medidor é o mesmo da primeira rodada,** com a correção das palmas (o voto de três raios).
- **As 12 execuções rodaram uma de cada vez,** sem duas filas ao mesmo tempo. Na primeira rodada as filas do Claude e
  do Codex rodavam juntas.
- **Versões:** 1 = Claude sem o plugin, 2 = Claude com, 3 = Codex sem, 4 = Codex com. Uma execução por versão.

## Resultado

| | Claude sem | Claude com | Codex sem | Codex com |
|---|---|---|---|---|
| **Copo** | ✅ pegou com o polegar oposto aos dedos, copo em pé, nada atravessa | ⚠️ pegou, levou à boca e devolveu; o copo inclina 26° na boca; o dedo entra 0,004 | ⚠️ pegou e devolveu; o antebraço estala de 31 a 53° em 7 quadros; os dedos entram 0,043 na mesa | ⚠️ pegou e devolveu; o copo inclina 34°; os dedos entram 0,015 no copo e 0,043 na mesa; o polegar estala 31° |
| **Sentar** | ✅ sentado (folga 0,001) | ✅ sentado (folga 0; entra 0,001) | ⚠️ sentado (folga 0,001); a mão esquerda estala 134° e 99°; o corpo sai de cima dos pés em 3 quadros | ✅ sentado (folga 0) |
| **Palmas** | ❌ as mãos não chegam a encostar: a menor folga é 0,015 | ✅ 3 palmas (folga 0,006), sem atravessar | ⚠️ 3 palmas, encostam; os braços estalam 98° saindo do T, em 11 quadros | ⚠️ 2 palmas em vez de 3 (folga 0,007), sem atravessar |

Pés plantados, sem deslizar e sem afundar, em todas as 12 execuções. Nenhum joelho invertido. Os braços não entram no
corpo em nenhuma delas.

### Comparação com a primeira rodada (0,23)

| | Claude com: antes → agora | Codex com: antes → agora |
|---|---|---|
| Copo | ❌ recusa, desistiu → ⚠️ pegou e devolveu | ❌ recusa → ⚠️ pegou e devolveu |
| Sentar | ⚠️ paira 0,019 → ✅ folga 0 | ⚠️ paira 0,031, mãos no assento → ✅ folga 0 |
| Palmas | ✅ 1397 s, US$ 1,82 → ✅ 175 s, US$ 0,65 | ❌ 1 palma, 531 s, 5,30 mi → ⚠️ 2 palmas, 75 s, 0,49 mi |

### Tempo e custo

| | Claude sem | Claude com | Codex sem | Codex com |
|---|---|---|---|---|
| Copo | 635 s, US$ 1,80 | 541 s, US$ 2,32 (46 passos) | 221 s, 0,50 mi tokens | 363 s, 2,20 mi |
| Sentar | 324 s, US$ 0,89 | 442 s, US$ 1,01 | 176 s, 0,34 mi | 163 s, 0,65 mi |
| Palmas | 513 s, US$ 0,87 | 175 s, US$ 0,65 | 204 s, 0,41 mi | 75 s, 0,49 mi |

### Folhas de quadros
Em [hard-cases-r26/](hard-cases-r26/): uma por execução, de `sheet_cup1.png` a `sheet_clap4.png`, com 8 quadros cada.

## O que isso diz
**Agora o plugin ajuda nos três casos.** Na primeira rodada ele atrapalhava em dois.
- **Sentar:** as duas versões com plugin sentam certo. Antes as duas pairavam acima do assento. O Codex com plugin foi o
  mais rápido de todos (163 s).
- **Palmas:** com o plugin, o Claude ficou 8 vezes mais rápido e o Codex usou 11 vezes menos tokens. Nenhuma
  versão com plugin estala nem atravessa. Sem o plugin, o Claude errou o contato (as mãos param a 1,5 cm). O Codex sem
  plugin estalou os braços saindo do T.
- **Copo:** as duas IAs com plugin agora pegam o copo, levam e devolvem. Antes as duas paravam na recusa.

Ainda há três falhas no copo, e as três são do plugin:
1. **O copo inclina na boca: 26° com o Claude e 34° com o Codex.** O `hold_object` prende o copo na mão, e a mão gira
   ao subir. Nada informa a inclinação do objeto segurado, e não existe controle para mantê-lo em pé. O Claude percebeu
   pela imagem e corrigiu em parte. Sem o plugin, o Claude escreveu a orientação direto e o copo ficou a 0°.
2. **Os dedos entram 0,043 na mesa (cerca de 4 cm) no Codex com plugin.** O `close_fingers` fecha os dedos até tocar
   o copo, mas não confere outros objetos. Perto da base do copo, a ponta dos dedos entra no tampo. O Codex sem plugin
   cometeu o mesmo erro. O Claude com plugin não errou nisso.
3. **A pegada do plugin pôs o polegar na borda do copo, do mesmo lado dos dedos.** As duas versões sem plugin puseram o
   polegar do lado oposto. Com o plugin, o polegar oposto aos dedos apareceu em 0 de 58 quadros (Claude) e 0 de 47
   (Codex). O copo não escorrega, porque está preso, mas a pegada não é a de quem segura um copo.

**Nas palmas, nenhuma IA usou o `palm_on {hand}`.** As duas leram a explicação no `guide` e preferiram espelhar os dois
braços com sliders. Funcionou, porque as recusas e o `adjust` seguraram o resultado, mas o contato saiu por sorte. Por
isso o Codex fez só 2 palmas encostando, e ele mesmo avisou que não conferiu o contato. Falta deixar claro que, para
encostar uma mão na outra, o caminho é o `palm_on`.

## O que fazer
Em ordem de ganho:
1. **Inclinação do objeto segurado.** Dar ao `hold_object` e ao `move_arm` um dado bruto: o quanto o objeto
   inclina em cada chave (`report.held.tilt_deg`). E um controle para mantê-lo em pé: a mão gira em volta do eixo do
   copo para compensar, dentro do limite do punho, ou a chave é recusada com a correção.
2. **Dedos contra os outros objetos** no `close_fingers` e no `grasp_object`. Os dedos param no copo e também na mesa,
   ou a pegada é recusada com a correção (pegar mais alto).
3. **Polegar oposto na pegada envolvente:** o polegar fecha do lado oposto aos dedos. Se não couber, o relatório avisa.
4. **`palm_on {hand}` mais visível:** citar na descrição das palmas em `move_arm` e nas instruções do servidor, com
   um exemplo curto.

## Correção: o copo em pé e os dedos na mesa (ciclo 27, versão 0.27.0)
As duas primeiras falhas do copo foram corrigidas. A conferência repete, na mesma cena, os passos do Claude com plugin
(o `move_arm` dele, `close_fingers`, `hold_object`, soltar), medidos pelo mesmo medidor.

| | 0.26 | 0.27 com `held_upright` |
|---|---|---|
| Copo inclinado (máximo) | 25,7° | 0,3° |
| Dedos na mesa | o mínimo podia entrar no tampo | o mínimo para na mesa (`stopped_by: "Table"`); 0 dentro |
| Estalos, copo solto, copo fora do lugar no fim | 0 | 0 |

- **Na boca, o punho não alcançava:** com a mão onde o Claude pôs, o copo em pé pedia 106° de giro do antebraço,
  e o limite é 100°. A recusa `held_not_upright` ofereceu a mão 0,08 mais baixa, já testada, e o `adjust` aplicou.
- **Os dois caminhos funcionam:**
  - o braço inteiro antes do `hold_object`, que é como as IAs fizeram;
  - remover o `move_arm` depois do `hold_object` e mandar de novo com `held_upright`. O hold continua valendo.
- **Ainda aberto:** o polegar oposto aos dedos na pegada (falha 3) e o `palm_on {hand}` mais visível nas palmas.

## O polegar (ciclo 28, versão 0.28.0)
A falha 3 tinha duas causas: uma do plugin e outra da cena.
- **Do plugin:** o `close_fingers` testava a oposição do polegar em passos grandes (0,25), e ela é o que leva o
  polegar em volta do objeto. Entre 0,75 e 0,8 o polegar passa de "em cima da borda" para "dentro do copo". O passo
  agora é 0,05, e vence a oposição que põe o polegar do lado oposto aos dedos. Antes vencia qualquer uma que
  segurasse, e a palma com os dedos já bastava.
- **Da cena:** com a mão onde o Claude a pôs, nenhuma oposição leva o polegar ao lado oposto. A palma do Mimic, de
  lado, cobre quase toda a altura do copo de 8 cm, e o polegar fica acima da borda. Mais baixa, a mão entra na mesa.
  Por cima do copo, o polegar alcança o lado oposto (as superfícies se opõem em −0,79), mas a ponta dos dedos bate na
  mesa antes de envolver o copo.
- **O que muda para a IA:** antes, a pegada com o polegar em cima da borda passava como boa. Agora o relatório diz
  `thumb_opposes_fingers: false` e vem o aviso `THUMB_NOT_OPPOSED`, com a face tocada (para cima) e o que fazer.

