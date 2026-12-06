# Teste de casos difíceis: contato e precisão (versão 0.23.0)

**Blender e SO:** Blender 5.3.0, Windows 10 Pro 10.0.19045. **Data:** 26/11/2026.

> Segunda rodada, com o plugin 0.26.0: [hard-cases-r26.md](hard-cases-r26.md).

## O teste
Três tarefas com contato, cada uma nas quatro versões. São as mesmas versões do teste da caminhada:
- **1:** Claude sem o plugin;
- **2:** Claude com o plugin;
- **3:** Codex (gpt-6.2-sol) sem o plugin;
- **4:** Codex com o plugin.

As tarefas:
- **Copo:** pegar um copo (cilindro de raio 3 e altura 8) numa mesa, levar à boca, devolver ao lugar e soltar.
- **Sentar:** sentar numa cadeira que está atrás do personagem e ficar sentado.
- **Palmas:** bater palmas 3 vezes na frente do peito e baixar os braços.

Todas começam com os braços em T. O texto de cada tarefa é igual para as quatro versões e pede uma passada só, sem
microcorreções.

**Como a qualidade foi medida:** um medidor único lê o resultado no Blender.
- A pele deformada é medida contra a forma exata do copo, da mesa e da cadeira.
- Mão contra mão, e braço contra o corpo, usam a malha.
- Também mede os pés e os estalos (mais de 30° num quadro).

As distâncias estão em pernas: 0,01 perna é cerca de 1 cm numa pessoa de 1,70 m.

**Uma execução por versão, com as filas do Claude e do Codex rodando ao mesmo tempo.**

## Resultado

| | Claude sem | Claude com | Codex sem | Codex com |
|---|---|---|---|---|
| **Copo** | ✅ pegou, levou à boca, devolveu | ❌ recusa: não pegou o copo | ✅ pegou, mas o antebraço estala 81° em dois quadros | ❌ recusa: não pegou o copo |
| **Sentar** | ✅ sentado (folga 0,001) | ⚠️ paira 0,019 acima do assento; o corpo sai de cima dos pés antes de encostar | ✅ sentado (folga 0) | ⚠️ paira 0,031; mãos atravessam o assento (0,043); sai de cima dos pés em 13 quadros |
| **Palmas** | ✅ 3 palmas, sem atravessar; mão esquerda gira de 32 a 42° por quadro na descida do T | ✅ 3 palmas, sem atravessar (0,003)\* | ✅ 3 palmas, sem atravessar\* | ❌ 1 palma (as mãos ficam juntas), atravessam 0,016\* |

Pés plantados, sem deslizar e sem afundar, em todas as 12. Joelho invertido em nenhuma.

\* Remedido depois do teste (ciclo 26): a primeira versão desta tabela dizia que as mãos atravessavam 0,078, 0,068
e 0,07. Era erro do medidor (veja "Correção: o medidor das palmas").

### Tempo e custo

| | Claude sem | Claude com | Codex sem | Codex com |
|---|---|---|---|---|
| Copo | 766 s, US$ 2,09 | 83 s, US$ 0,50 (desistiu) | 293 s, 1,30 mi tokens | 288 s, 1,48 mi |
| Sentar | 424 s, US$ 0,96 | 213 s, US$ 1,06 | 288 s, 1,37 mi | 97 s, 0,57 mi |
| Palmas | 428 s, US$ 1,32 | 1397 s, US$ 1,82 (48 passos) | 192 s, 0,44 mi | 531 s, 5,30 mi |

### Folhas de quadros
Em [hard-cases/](hard-cases/), uma por execução (`sheet_cup1.png` a `sheet_clap4.png`).

## O que isso diz
**Nestes três casos, o plugin não ajudou. Em dois deles atrapalhou.** Na caminhada era o contrário. A diferença: aqui
o trabalho é contato com objetos e entre as mãos, e o plugin ainda não cobre isso. Sem o plugin, as IAs resolveram por
geometria direta, no Python do Blender, e acertaram o contato.

Com o plugin, cada falha tem uma causa concreta:
1. **O `grasp_object` só sabe pinçar.** Ele procura uma borda fina, como a aba do chapéu ou a borda de um prato. Um copo,
   uma garrafa ou um corrimão não têm borda fina. As duas IAs pararam na recusa `no_thin_part`, e o Claude desistiu em
   83 s. Falta uma pegada que envolva o objeto.
2. **O plugin não conhece o assento.**
   - O `pose_joints` prende os pés no chão, mas não sabe que o quadril precisa encostar no assento.
   - As IAs chutaram a altura e o quadril ficou pairando (2 a 3 cm).
   - A checagem de apoio só olha os pés. Por isso não acusou o corpo indo para trás antes de encostar.
   - A checagem de corpo não olha os objetos da cena. Por isso deixou as mãos atravessarem o assento.
3. **Não existe contato entre as duas mãos.**
   - Bater palmas virou tentativa e erro com sliders: 48 passos e US$ 1,82 no Claude, e 5,3 milhões de tokens no Codex.
   - Nenhuma resposta diz a que distância uma mão está da outra.
   - O Codex ainda bateu em 4 *timeouts* do `move_arm` e mandou 5 capturas de imagem.

Sem o plugin, as duas IAs mediram a distância da malha por conta própria. Por isso acertaram sem atravessar o copo nem
a cadeira. Mesmo assim, também erraram coisas que o plugin pegaria: os estalos do Codex no copo e do Claude nas palmas,
e as mãos grudadas, que se atravessam um pouco, no Codex com plugin.

## O que fazer (passo 4)
Em ordem de ganho:
1. **Pegada envolvente no `grasp_object`** (`grip: "wrap"`): a palma encosta no objeto e os dedos fecham em volta até o
   contato. Cobre copo, garrafa, corrimão e bastão.
2. **Contato com superfícies nos sliders.** Em `contacts`, aceitar uma parte do corpo (quadril, mão) apoiada num objeto
   da cena:
   - o plugin acha a altura exata, sem folga e sem atravessar;
   - conta o objeto como apoio a partir do contato;
   - checa o corpo contra os objetos da cena.
3. **Mão com mão** (`touch` com a outra mão como alvo, palma com palma): o encontro é exato e verificado na malha.
   Também uma leitura da distância entre partes no `read_joints`, para a IA ajustar sem tentativa e erro.
4. **O *timeout* do `move_arm` com os dois braços:** achar a causa.

## Depois do teste: o sentar (0.25.0)
O item 2 está feito para o quadril: `pose_joints` aceita `contacts` `{seat}`. O plugin acha a altura do quadril na
pele, sem folga e sem afundar, e recusa a pele entrando em objetos da cena (`body_into_object`). A checagem de apoio
passou a usar o centro de massa. Com isso, o Mimic sentou com folga de 0,002 perna, sem nada dentro da cadeira. A
comparação com as IAs ainda não foi refeita.

## Correção depois do teste: o copo era grande demais
O copo do teste tem raio 3 e altura 8. Com o personagem de cerca de 50 unidades para 1,70 m, isso é um copo de 20 cm
de largura e 27 cm de altura, quase um balde. Foi erro meu ao montar a cena. Uma mão não segura um cilindro desses
sozinha, então o resultado "pegou" do Claude e do Codex sem o plugin não prova uma pegada que seguraria de verdade.
Na versão 0.24.0, com um copo de tamanho real (8 cm × 11 cm), o `hold_object` aceita a pegada por cima e recusa o
copo grande. Para comparar de novo, a cena precisa do copo de tamanho real.

## Correção: o medidor das palmas (ciclo 26)
O medidor decidia se um ponto da mão estava dentro da outra pela normal da face mais próxima. Perto de quinas isso
erra: um ponto logo fora de uma quina fica atrás do plano de uma das faces e conta como dentro. A mão do Mimic é feita
de peças com quinas, então o erro aparecia em quase toda palma.
- **Como achei:** no ciclo 26, o medidor acusou 0,074 perna nas palmas feitas com o plugin. Conferi ponto por ponto
  com o voto de três raios, o mesmo teste que o plugin usa para objetos. Todos os pontos acusados a mais de 1 mm tinham
  zero de três raios dizendo "dentro". O render mostrou as mãos só encostando.
- **Remedido com o voto:** Claude com plugin 0,003; Codex sem plugin 0; Codex com plugin 0,016 (as mãos grudadas,
  cerca de 4 mm); Claude sem plugin continua 0. A tabela já mostra os valores novos.
- **Copo e sentar não mudam:** usam medidas analíticas (cilindro, caixa), e a checagem de braço no corpo dá o mesmo.
- **Mesma causa da limitação antiga:** a checagem de braço dentro do tronco, que acusava o teto (0,1) sem confirmação
  nas imagens, usava o mesmo teste. Com o voto, dá 0 em todas, menos 0,008 no Codex sem plugin no sentar.

## Limitações
- **Uma execução por versão, e a variação é grande.** Na caminhada, execuções iguais do Codex variaram 30%.
- **Um caso de contato que o plugin cobre não foi testado:** o chapéu, que ele pega pela aba. Foi uma escolha. O teste
  procurava os pontos fracos.
