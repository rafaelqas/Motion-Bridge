---
title: "MotionBridge — Plano Mestre de Produto e Implementação"
subtitle: "Extensão Blender de animação semântica, procedural e orientada a agentes de IA"
version: "1.0.0 — Especificação de implementação"
date: "19 de novembro de 2026"
status: "Documento de projeto; implementação ainda não iniciada"
language: "pt-BR"
---

# MOTIONBRIDGE

**Plano mestre de produto, arquitetura e implementação**  
**Extensão Blender para agentes de IA animarem personagens por intenções, controles anatômicos e objetivos, sem adivinhar rotações de ossos.**

**Versão do documento:** 1.0.0  
**Data:** 19/11/2026  
**Nome:** MotionBridge (nome de trabalho, alterável sem impacto arquitetural)  
**Plataforma primária:** Blender, extensão Python  
**Consumidor primário:** agentes de IA que operam Blender por instruções estruturadas  
**Consumidor secundário:** artistas que preferem controles simples  
**Estado:** especificação para construção, não descrição de software existente.

> **Instrução central ao agente implementador:** este arquivo é a fonte de verdade inicial. Construa primeiro um fluxo funcional, testável e não destrutivo de *rig → calibração → controle semântico → prévia → keyframes*. Não declare capacidades concluídas sem testes no Blender real. As fases futuras são requisitos de arquitetura, não permissão para substituir um MVP operacional por protótipos isolados.

---

# 1. Resumo executivo e decisão de produto

MotionBridge é uma **extensão nativa do Blender**, acompanhada de uma biblioteca Python independente e, em uma fase posterior, de uma ponte MCP local. Sua função é transformar comandos de alto nível, como "feche a mão direita em 0,6 segundo", "aponte para a maçaneta" e "pronuncie este áudio sorrindo", em animações editáveis no Blender.

A dificuldade que se pretende resolver não é só a quantidade de números: agentes falham ao inferir eixos locais de ossos, respeitar anatomia, sincronizar movimentos ao longo do tempo, combinar camadas e adaptar o mesmo gesto a rigs diferentes. O produto deve **reduzir as decisões espaciais expostas à IA** e transferir o cálculo repetível para solvers, perfis calibrados e operações determinísticas.

**Decisões já tomadas:**

1. Distribuição principal como **Blender Extension** com painel na barra lateral do Viewport (guia *MotionBridge*).
2. Motor semântico sem dependência de modelos de linguagem, executável localmente; a IA é cliente, não requisito para a matemática.
3. **Mãos e dedos primeiro**; rosto/lipsync, objetivos espaciais e MCP serão adicionados em marcos verificáveis.
4. Uma API de comandos JSON versionada é o contrato estável entre agente, motor e Blender.
5. Aplicação por **prévia não destrutiva**, seguida de *commit* explícito para keyframes/Actions; o sistema não sobrescreve animação existente por padrão.
6. Calibração de rig assistida: tentar autodetecção, atribuir confiança, solicitar remapeamento quando ambíguo. **Nunca pressupor compatibilidade universal.**
7. Trabalhar com **Blender 4.5 LTS como referência-base**; testar também uma linha 5.x disponível no ambiente. Usar adaptadores de compatibilidade para Actions/slots e demais APIs alteradas.
8. Nada de executar scripts Python arbitrários originados de comandos de agentes.

## 1.1 Definição resumida de sucesso

Um agente, sem acessar diretamente `pose.bones[...].rotation_*`, deve conseguir selecionar um personagem, calibrar os dedos, criar o gesto de apontar e o gesto de fechar a mão com início/fim definidos, visualizar, validar, gravar em Action editável, reabrir o `.blend` e reproduzir o mesmo resultado.

## 1.2 O que não é o projeto

MotionBridge não é uma IA geradora de movimento do zero, um substituto do Blender, um sistema completo de captura de movimento, um simulador físico integral, nem uma promessa de rig automático perfeito para qualquer personagem. Modelos externos de IA ou serviços remotos serão conectores opcionais, jamais pré-requisitos do núcleo.

---

# 2. Objetivos, público e casos de uso

## 2.1 Objetivos mensuráveis

| Código | Objetivo | Evidência de conclusão |
|---|---|---|
| O-01 | Evitar rotação manual de ossos para gestos de mão usuais | Criação de gesto usando somente `gesture` ou `finger.*` no comando |
| O-02 | Reduzir suposições sobre rigs | Perfil gerado com diagnóstico de eixo, limites e confiança |
| O-03 | Preservar o trabalho do animador | Prévia reversível; commit cria dados identificáveis sem apagar dados preexistentes |
| O-04 | Produzir resultado reproduzível | Mesmo perfil + comando + versão do motor → mesmo conjunto de amostras dentro de tolerância |
| O-05 | Permitir automação robusta | API JSON com validação, ids, códigos de erro e modo `dry_run` |
| O-06 | Permitir edição humana posterior | Keyframes/Actions convencionais, sem dependência de execução permanente do plugin |
| O-07 | Fazer lipsync extensível e local | Importação de visemas temporizados e mapeamento visema→shape keys/ossos |
| O-08 | Instalação simples | ZIP de extensão instalável e guia para Windows/Linux/macOS suportados pelo Blender |

## 2.2 Personas

**Agente executor:** recebe solicitações narrativas, consulta capacidades do personagem, envia ações tipadas e corrige a partir da validação; não precisa saber eixos ósseos.

**Criador de conteúdo/animador iniciante:** usa sliders e presets para gestos/expressões, visualiza, grava keyframes e ajusta curvas no editor.

**Rig artist/desenvolvedor:** corrige mapeamentos, configura ranges e perfis, produz rigs de referência e estende a biblioteca de gestos.

## 2.3 Cenários de aceitação

- **C1 — Mão:** abrir palma → fechar punho → apontar com indicador, em tempos distintos, sem estalos.
- **C2 — Multi-rig:** aplicar C1 a dois rigs com nomenclaturas/eixos diferentes após calibração.
- **C3 — Reedição:** mudar intensidade de um gesto já gerado sem duplicar Actions indefinidamente.
- **C4 — Animação combinada:** gesto de mão e aceno de braço coexistem, respeitando canais e prioridades.
- **C5 — Fala:** receber áudio e cues de visemas; acionar boca e expressão em canais separados.
- **C6 — Alvo (fase avançada):** fazer o indicador tocar um ponto da cena, verificando aproximação e erro residual.
- **C7 — Agente:** consultar rig → planejar → pré-visualizar → validar → aplicar → receber ids editáveis.

---

# 3. Escopo, entregas por camada e limites

| Camada | MVP obrigatório | V1 completa | Expansões futuras |
|---|---|---|---|
| Blender | Instalação, painel, seleção e operadores de mão | Gestão de perfis, prévia, Actions/NLA, visemas, logs | Overlays visuais avançados |
| Motor Python | Curvas, limites, rotação local, gestos básicos | Mistura de trilhas, objetivos IK simples, validação | Solvers de contato avançados |
| Rigs | Rig humanoide de teste; dedos com 3 articulações | Dois ou mais rigs; polegar com oposição | Rigs não humanos especializados |
| Linguagem JSON | `inspect`, `profile`, `gesture`, `preview`, `commit` | Face, lipsync, objetivos, timeline | DSL declarativa complexa |
| MCP | Não é bloqueador do MVP; CLI/JSON local serve de contrato | Servidor externo local e autenticado | Integrações de agentes/plataformas |
| Áudio | Leitor de cues temporizados fornecidos | Adaptador Rhubarb opcional + mapeamentos | Alinhadores melhores/expressão por áudio |
| Visão | Sem captura | Prévia e métricas geométricas | MediaPipe e análise estética multimodal |
| Exportação | Salvar `.blend` com Actions | Exportação por pipeline Blender/glTF onde viável | Retarget semântico entre softwares |

### Exclusões explícitas do MVP

Sem treinamento de modelo generativo; sem reconhecimento de fala embutido; sem captura de mãos por webcam; sem agarramento físico de geometrias arbitrárias; sem remapeamento perfeito de rigs sem intervenção; sem renderização em nuvem; sem controle remoto externo por padrão. Essas capacidades podem ser propostas depois da conclusão dos testes-base.

---

# 4. Requisitos funcionais: contratos do produto

A coluna **Marco** indica onde a funcionalidade se torna obrigatória. RF sem verificação não pode ser marcado como concluído.

| ID | Requisito | Marco | Verificação mínima |
|---|---|---|---|
| RF-001 | Instalar/desinstalar extensão sem deixar handlers, timers e classes ativos | M0 | Ciclo ativar/desativar 5 vezes |
| RF-002 | Detectar armatures selecionadas e listar ossos/hierarquia | M1 | JSON de inspeção válido |
| RF-003 | Detectar dedos a partir de nomes e topologia e atribuir confiança | M1 | 1 rig com mapeamento correto |
| RF-004 | Permitir ajuste manual de mapeamento e salvar perfil | M1 | Perfil recarregado no próximo arquivo/sessão |
| RF-005 | Calibrar o eixo de flexão de cada articulação | M1 | Flexão visualmente correta com valor 0→1 |
| RF-006 | Controlar `curl` por dedo com clamp e neutralidade | M1 | Cinco dedos controláveis |
| RF-007 | Suportar gestos open/fist/point/thumbs_up | M1 | Quatro presets reproduzíveis |
| RF-008 | Controlar início, duração, intensidade e easing | M1 | Curvas e keyframes nas posições certas |
| RF-009 | Fazer prévia sem gravar permanentemente | M1 | Cancelamento restaura pose anterior |
| RF-010 | Aplicar keyframes em Action identificável | M1 | Action editável; persistência após reabrir |
| RF-011 | Não sobrescrever Action/canais existentes por padrão | M1 | Teste de preservação com Action preexistente |
| RF-012 | Expor comandos validados por JSON e `dry_run` | M1 | Comandos válidos/invalidos com resposta estruturada |
| RF-013 | `spread`, oposição do polegar e relaxamento | M2 | Testes de range e de pose |
| RF-014 | Calibração assistida de rig alternativo | M2 | Reproduzir gesto em rig B |
| RF-015 | Edição/substituição por `operation_id` | M2 | Idempotência e remoção do próprio resultado |
| RF-016 | Camadas de animação e detecção de colisão lógica de canais | M2 | Dois gestos com canais coincidentes são resolvidos |
| RF-017 | Mapeador facial por shape keys ou ossos | M3 | Perfil facial manual funcional |
| RF-018 | Importar cues de visemas em segundos | M3 | Mouth shapes sincronizados a timeline |
| RF-019 | Misturar lipsync com expressão sem destruir curvas | M3 | Boca + sorriso independentes quando possível |
| RF-020 | Adaptador Rhubarb opcional | M3 | Entrada WAV → cues → keyframes se binário disponível |
| RF-021 | Servidor MCP local expõe operações tipadas | M4 | Agente externo executa C7 ponta a ponta |
| RF-022 | Validação geométrica e relatórios por frame | M4 | Erros de limites/continuidade detectados |
| RF-023 | `finger_target` e IK simples | M5 | Toque dentro de tolerância no rig certificado |
| RF-024 | Pontos de pega e contato simplificado | M5 | Pegada em primitiva com estabilidade |
| RF-025 | Exibir documentação de capacidades/versão | M0 | Tela About e API `get_capabilities` |

---

# 5. Requisitos não funcionais e critérios quantitativos

**Compatibilidade.** Desenvolver e testar em Blender 4.5 LTS; em CI ou instalação local, executar um conjunto smoke também na versão 5.x suportada e explicitamente declarada. Não usar APIs 2.8/3.x obsoletas para Actions. O componente `blender_adapter` concentra diferenças de versão; testes de integração devem capturar a API usada para Actions com slots/camadas, introduzida nas séries recentes.

**Desempenho (metas, não resultados já atingidos).** Inspecionar um rig humanoide de até 200 ossos em menos de 2 s; sintetizar 3 s de gestos de mão a 30 fps em menos de 1 s em máquina de desenvolvimento de referência; carregar o painel sem travar a UI. Registrar hardware, Blender, amostras e percentis, sem prometer tempo fixo independente da máquina.

**Determinismo.** Mesma entrada, perfil e versão do motor devem gerar as mesmas amostras/curvas dentro de tolerância numérica (1e-5 para parâmetros normalizados em testes de unidade; tolerâncias angulares específicas para integração). O sistema deve declarar a versão do solver em cada operação.

**Robustez.** 0 crashes em suíte de integração; erros explicativos para rig incompleto, valores inválidos, ausência de áudio e incompatibilidade de versão. Testes devem incluir arquivo sem armature e rigs com ossos nomeados de forma inesperada.

**Usabilidade.** Funcionalidade básica de mãos acessível em até três ações humanas após selecionar rig e concluir a calibração. Sliders com intervalos e tooltips. Layout navegável em tela 1080p; rótulos claros, sem depender apenas de cores. Interface em inglês inicialmente, com strings preparadas para futura tradução pt-BR.

**Privacidade.** Operação local e offline por padrão; sem upload de modelos, áudio ou cenas. Qualquer envio externo futuro deve exigir consentimento, endpoint declarado e permissão correspondente.

**Segurança.** O agente jamais envia código arbitrário para avaliação. Caminhos de arquivo permitidos/confirmados; limites de tamanho e complexidade de comandos; nenhuma porta exposta fora de loopback; logs sem dados sensíveis desnecessários.

**Manutenção.** Type hints no core, Python format/lint, testes automatizados, README instalável, changelog, migração de schema, processo reprodutível de build.

---

# 6. Conceito funcional: três níveis de abstração

**L1 — Intenção:** `"point_up"`, `"close_hand"`, `"look_at_target"`, `"say_audio"`.

**L2 — Controles semânticos:** `hand.right.index.curl=0.3`, `spread=0.2`, `jaw_open=0.4`, `gaze_target=...`, `strength=0.9`.

**L3 — Execução geométrica:** deslocamentos locais de ossos, quaternions, IK, shape keys, keyframes, F-Curves, Actions e NLA.

**Regra de projeto:** L1 nunca manipula `bpy` diretamente; L2 nunca assume nomes de ossos do personagem; L3 nunca infere intenção textual livre. Cada conversão é explícita, testável e versionada.

**Unidades:** tempo em **segundos** na API; ângulos internos em **radianos**; comprimento em unidades Blender mediante metadados de escala; intensidade normalizada `[0,1]`; eixos vetoriais unitários; quaternions normalizados; frames apenas na fronteira Blender. Suporte para FPS não inteiro: `frame = (seconds * fps / fps_base) + frame_origin`; evitar arredondar antes de construir a curva.

**Convenção de lados:** `left/right` sempre do ponto de vista do personagem, jamais da câmera. Sistemas de coordenadas devem ser convertidos no adaptador; não assumir eixo local fixo entre rigs.

---

# 7. Arquitetura de software e fluxo de dados

```text
               AGENTE / USUÁRIO
                      |
        +-------------v--------------+
        | JSON API / validação v1     |  <--- MCP sidecar (M4)
        +-------------+--------------+
                      |
        +-------------v--------------+
        | Planejador temporal         |  resolve intenção, canais,
        | Gestos / visemas / objetivos|  pré-requisitos e duração
        +-------------+--------------+
                      |
        +-------------v--------------+
        | Motor de poses e curvas     |  pura matemática em Python
        | constraints / blend / IK    |
        +-------------+--------------+
                      |
        +-------------v--------------+
        | Adaptador semântico do rig  |  mapa + calibração + limites
        +-------------+--------------+
                      |
        +-------------v--------------+
        | Blender adapter (bpy)       |  MAIN THREAD ONLY
        | Preview / Actions / NLA     |
        +-------------+--------------+
                      |
        +-------------v--------------+
        | Validação / relatório       |  métricas e frames-chave
        +----------------------------+
```

## 7.1 Responsabilidades dos módulos

- **`core/schema`**: valida comandos/versões, normaliza unidades, rejeita argumentos desconhecidos quando necessário.
- **`core/rig`**: estrutura anatômica canônica, diagnósticos, perfis e normalização de eixos.
- **`core/hands`**: cinemática parametrizada por dedo, polegar especial e biblioteca de gestos.
- **`core/curves`**: easing, amostragem, interpolação, continuidade e blend.
- **`core/timeline`**: trilhas, conflitos de canais, dependências e composição temporal.
- **`core/face`**: canais de expressão, visemas e mapeamento facial.
- **`core/targets`**: alvos e IK simplificada (M5).
- **`blender_adapter`**: toda leitura/escrita `bpy`; verificações de contexto; Actions e slots; snapshot/restore; preservação de dados.
- **`ui`**: painéis, operadores, mensagens e assistente de calibração.
- **`integrations`**: importadores de cues, Rhubarb opcional, MCP sidecar.
- **`qa`**: verificadores numéricos e relatórios.

## 7.2 Modelo de execução e segurança de thread

Chamadas à Blender API ocorrem **somente na thread principal**. Processos de áudio podem rodar fora do Blender, mas publicam resultados pela fila apropriada; mudanças `bpy` são processadas por operadores ou `bpy.app.timers` em contexto seguro. Nunca chamar `bpy` em thread arbitrária. O fluxo deve funcionar também no Blender `--background` sem depender de UI.

**M1:** importação de JSON pela UI e CLI de teste; opcionalmente uma pasta de comandos em diretório de dados do usuário com processamento explícito. **M4:** MCP em processo externo via stdio, comunicando com um bridge local autenticado (somente `127.0.0.1`, porta efêmera, token por sessão, desligado por padrão). Checar permissões de `files`/`network` e `bpy.app.online_access` antes de transporte de rede; documentar opção de IPC sem sockets para ambientes offline restritos. Se o modo rede estiver bloqueado, não contornar silenciosamente a configuração do Blender.

## 7.3 Contrato de não destrutividade

- `inspect`, `validate`, `plan` e `dry_run`: **nenhuma escrita persistente** na cena.
- `preview`: cria estado temporário controlado, salvando snapshot das propriedades/canais tocados; `cancel_preview` restaura exatamente os valores pré-visualização.
- `commit`: cria ou atualiza **somente** registros com namespace próprio (`MB_`), com id de operação; não modifica Action alheia sem confirmação explícita.
- `undo`: operação nativa do Blender para ações da UI + rollback por `operation_id` para automação. Rollback remove apenas dados cuja propriedade esteja confirmada como pertencente ao MotionBridge; não apagar edições humanas posteriores silenciosamente.
- Reaplicar uma operação idêntica com o mesmo `operation_id` e hash não duplica keyframes.

---

# 8. Especificação do adaptador de rig

## 8.1 Estrutura canônica

`CharacterRig` contém: `rig_id`, `armature_object`, `mesh_objects`, `rest_pose`, `up_axis`, `unit_scale`, `sides`, `joints`, `controls`, `limits`, `confidence`, `profile_version`, `fingerprints`. Cada `Joint` contém `bone_name`, `parent`, `rest_matrix_local`, `flex_axis_local`, `spread_axis_local`, `min_angle`, `max_angle`, `rotation_mode`, `pose_bind_offset` e `enabled`.

**Nenhum valor de range articular anatômico deve ser universal rígido.** Defaults são conservadores e editáveis por rig; limites são angulares, e pesos/tabelas de cada gesto são parâmetros, não verdades anatômicas. Mapeamentos ambíguos exigem revisão.

## 8.2 Pipeline de inspeção

1. Obter a seleção de armatures e malhas associadas, sem alterar a cena.
2. Ler hierarquia de ossos e matrizes de repouso, respeitando `pose.bones` para os canais animáveis.
3. Criar candidatos usando nomes (`thumb`, `index`, `middle`, `ring`, `pinky`, variantes `.L`, `_R`, etc.), ascendência, comprimento e localização lateral.
4. Dar pontuação a cada cadeia de 2–4 falanges e verificar continuidade pai→filho.
5. Mostrar valores de **confiança** (`high/medium/low`) e razões: "cadeia sem terceira falange", "lado ambíguo" etc.
6. Criar mapa proposto e exigir correção nos itens críticos de confiança baixa.
7. Calibrar por pose neutra e teste controlado em cópia/restauração: flexão positiva deve aproximar ponta do dedo em direção à palma. A partir do eixo geométrico esperado, inferir sinal/orientação; validar visualmente.
8. Registrar fingerprint do rig (nomes relevantes, hierarquia, rest matrices quantizadas, escala e versão do perfil). Detectar divergência ao reabrir.

## 8.3 Casos de rigs

- **Suportados no M1:** humanoide com 5 dedos, até 3 falanges controláveis por dedo, armature acessível, controles deformativos identificáveis e pose neutra coerente.
- **M2:** suporte explícito a polegar com 2–3 segmentos e oposição; rigs que têm control bones e deform bones separados, mediante perfil e regras próprias.
- **Não presumir:** qualquer rig Rigify/Mixamo/VRM/MMD irá funcionar sem configuração. Criar *adapters* somente após fixture real e testes, cada um com capacidades declaradas.
- **Face:** rig facial por shape keys não exige armature; pode existir em uma ou várias malhas. Registrar origem de cada canal.

## 8.4 Persistência dos perfis

Salvar JSON versionado no diretório de dados do usuário, com opcional cópia incorporada ao `.blend` (Text datablock dedicado), nunca dentro do diretório instalado da extensão. Perfis com origem não confiável não podem executar código. Informar se o rig foi alterado após calibrar. Fornecer **Exportar/Importar Perfil**.

### Exemplo de perfil (apenas estrutura; eixos/ranges devem ser calibrados)

```json
{
  "schema_version": "1.0",
  "profile_id": "rig_alice_001",
  "rig_fingerprint": "sha256:...",
  "unit_scale": 1.0,
  "sides": {
    "right": {
      "index": {
        "joints": ["Index_01.R", "Index_02.R", "Index_03.R"],
        "flex_axes_local": [[1, 0, 0], [1, 0, 0], [1, 0, 0]],
        "flex_signs": [1, -1, -1],
        "flexion_limits_rad": [[0, 1.0], [0, 1.2], [0, 0.8]],
        "confidence": "high",
        "calibrated": true
      }
    }
  }
}
```

---

# 9. Motor procedural de mãos e gestos

## 9.1 Controles semânticos

| Controle | Domínio | Regra |
|---|---|---|
| `finger_curl` | `[0,1]` por dedo | 0 = estendido calibrado; 1 = flexão máxima segura do perfil |
| `finger_spread` | `[-1,1]` por dedo | abertura lateral, quando articulação permitir |
| `thumb_opposition` | `[0,1]` | aproxima polegar da palma/indicador no eixo calibrado |
| `hand_relax` | `[0,1]` | desloca pose rígida para curva de relaxamento específica |
| `grip_strength` | `[0,1]` | intensidade de pega; não implica contato físico sozinho |
| `wrist_orientation` | quaternion alvo/offset | respeita modo de orientação do rig |
| `target_point` | vetor em espaço declarado | usado apenas quando solver de alvo estiver ativo |

## 9.2 Conversão de parâmetros para articulações

Para cada dedo, definir uma **curva de flexão calibrada por articulação** `f_j(curl)` que retorna ângulo dentro do intervalo permitido. No MVP pode-se iniciar com `f_j(c)=min_j + smoothstep(c)*w_j*(max_j-min_j)`, desde que `w_j` faça a distribuição normalizada e que o resultado em `curl=0` coincida com a pose de referência; a versão posterior pode usar spline ou tabela de curvas para produzir movimentos anatômicos melhores.

Aplicar rotação como `q_joint = q_reference ⊗ axis_angle(axis_local, sign * delta_angle)` na convenção local documentada e testada para aquele rig. Evitar soma arbitrária de Euler; normalizar quaternions e usar slerp/nlerp consistente entre poses. A composição deve ser feita com espaços bem definidos para não adicionar deformações duas vezes.

O **polegar é tratado separadamente**: não reaproveitar diretamente os mesmos parâmetros dos dedos longos; combinação de flexão, abdução e oposição pode exigir dois eixos independentes.

## 9.3 Biblioteca inicial de gestos

| Gestos M1 | Parâmetros | Observações |
|---|---|---|
| `open_hand` | `side, strength, duration` | Posição neutra/aberta |
| `fist` | `side, strength, duration` | Fechamento coordenado, polegar em pose calibrada |
| `point` | `side, finger, strength, duration` | Indicador estendido, demais dedos flexionados |
| `thumbs_up` | `side, strength, duration` | Polegar estendido + outros flexionados |
| `count` (M2) | `side, sequence, rhythm` | Transições para um, dois, três... |
| `wave_fingers` (M2) | `side, amplitude, cycles` | Movimentos defasados dos dedos |
| `grasp_primitive` (M5) | `side, target, grip_type` | Depende de alvo e contato |

Gestos são **funções que geram poses**, não arquivos de animação imutáveis. Podem variar com intensidade, tempo, suavização, distribuição por dedo e parâmetros de estilo. Cada preset declara canais que ocupa, suas pré-condições e limitações.

## 9.4 Movimento natural e temporização

Implementar easing `linear`, `ease_in_out_cubic`, `smoothstep`, `bezier` com tangentes controladas; *overshoot* só mediante configuração e respeitando limites. Para cinco dedos, permitir **defasagem pequena e explícita** no acionamento para remover rigidez; seed fixo para variações determinísticas. Inserir keyframes em momentos necessários, evitar excesso de chaves e oferecer opção de *bake* por frame.

Regras: nenhuma descontinuidade de quaternion; nenhuma mudança abrupta em limites; reamostrar curva em FPS diferentes sem mudar duração real. O algoritmo não deve adicionar micro-ruído aleatório por padrão.

## 9.5 Exemplo canônico de comando de gesto

```json
{
  "schema_version": "1.0",
  "command_id": "cmd_018",
  "operation": "animate_gesture",
  "character_id": "alice",
  "operation_id": "hand_001",
  "dry_run": false,
  "payload": {
    "gesture": "fist",
    "side": "right",
    "start_seconds": 1.2,
    "duration_seconds": 0.65,
    "strength": 0.85,
    "easing": "ease_in_out_cubic",
    "output": "preview",
    "track": "hands"
  }
}
```

---

# 10. Sistema temporal, composição e editor de animação

## 10.1 Entidades

**`MotionClip`** = id, personagem, tipo, parâmetros, início, duração, canais, pesos e versão do motor. **`Track`** = coleção ordenada de clips com política de composição. **`MotionPlan`** = conjunto de tracks e dependências. **`EvaluationFrame`** = mapa de canais semânticos em tempo específico. **`BakeArtifact`** = Action(s), slots, NLA strips, nomes e ids gerados.

## 10.2 Política de composição

Separar domínios `left_hand`, `right_hand`, `left_arm`, `right_arm`, `face_mouth`, `face_expression`, `eyes`, `head`, `body`; dentro deles, declarar propriedades efetivamente tocadas. Não confiar apenas no nome da trilha, porque dois gestos diferentes podem animar o mesmo osso.

**Conflitos:** por padrão, duas ações exclusivas no mesmo canal/tempo resultam em `CHANNEL_CONFLICT` durante `plan`; o usuário/agente escolhe `replace`, `blend` ou `schedule_after`. Para ações aditivas compatíveis, usar blend com pesos explícitos, clamp e validação. Interações hierárquicas (braço+mão) devem ser resolvidas no espaço certo, com ordem definida.

**Prioridades sugeridas:** restrições de segurança/contato > objetivo espacial > gesto explícito > relaxamento/idle; para boca, visemas > expressão especificamente nas deformações articulatórias compartilhadas. Prioridade não deve ocultar conflitos sem constar do relatório.

## 10.3 Conversão para Blender

O motor gera amostras por canal sem conhecer `bpy`. O adaptador escreve keyframes apropriados no objeto armature ou no datablock de shape keys. Em Blender 4.4+, tratar Actions com slots/layers adequados, não presumir que a API legacy `action.fcurves` representa todos os canais. Criar Action própria por objeto/datablock quando simplificar o isolamento; manter mapeamento de artefatos e disponibilizar opcionalmente NLA strips identificados.

Ao reexportar ou abrir o arquivo **sem MotionBridge instalado**, os keyframes devem continuar reproduzindo a animação já gravada. Drivers proprietários da extensão só podem ser opcionais; a saída principal do commit é *baked*.

## 10.4 Operações de edição

`preview_clip`, `commit_clip`, `replace_clip`, `remove_clip`, `inspect_clip`, `list_clips`, `bake_plan`. Toda edição deve ter semântica clara: `replace_clip` atua apenas sobre os artefatos do mesmo `operation_id`; se tiverem sido alterados manualmente desde o commit anterior, responder `ARTIFACT_MODIFIED` e exigir escolha de preservar/criar nova versão.

---

# 11. Módulo facial e lipsync (M3)

## 11.1 Rosto: capacidades e prioridades

Entradas canônicas: `jaw_open`, `lip_close`, `lip_pucker`, `mouth_wide`, `smile_left/right`, `brow_raise_left/right`, `eye_squint`, `blink`, `gaze_target` e `viseme`. Um perfil facial define como cada propriedade se converte em shape keys (podendo controlar múltiplas malhas) ou ossos, com pesos e limites individuais.

Suportar mapeamento de rigs estilizados (5–10 shape keys), rigs ricos (convenções ARKit quando disponíveis) e mapeamentos manuais. **Não presumir** existência das 52 expressões ARKit em todo personagem. Não somar blindly `smile + viseme` na mesma shape key; resolver prioridades, combinar canais compatíveis e registrar efeitos suprimidos.

## 11.2 Contrato de visemas

A entrada canônica de lipsync é uma lista ordenada de **cues temporizados**: `start_seconds`, `end_seconds`, `viseme_id`, `confidence`, `source`. A taxonomia interna v1 suporta `silence`, `A`, `B`, `C`, `D`, `E`, `F`, `G`, `H` (conjunto similar ao Rhubarb); cada perfil traduz esses ids para os controles reais da boca. Se receber outro alfabeto, exigir adaptador específico.

**Atenção:** visema não é fonema; várias unidades sonoras podem compartilhar a mesma pose visual. Um algoritmo de cues produz sincronismo labial básico, não expressividade cinematográfica garantida. Línguas, inclusive português, exigem avaliação; o modo fonético do Rhubarb oferece suporte limitado para não inglês, portanto a qualidade não deve ser declarada perfeita.

## 11.3 Pipeline

1. Receber áudio local e lista de cues, ou gerar cues por conector explicitamente instalado.
2. Validar durações, ordenação, interseções e intervalos de silêncio; rejeitar tempos negativos.
3. Normalizar cues e interpolar transições, aplicando antecipação labial moderada quando configurada.
4. Converter visema em valores do perfil facial; respeitar limites e suavização.
5. Misturar com expressões de forma explícita; emitir relatório de conflitos.
6. Criar keyframes nos datablocks corretos, testar sincronização e salvar referências.

**Implementação inicial do M3:** importação de cues JSON e edição de mapeamento. **Complemento:** conector do binário externo Rhubarb Lip Sync selecionado pelo usuário, com detecção de versão, timeout, arquivo temporário seguro, retorno de códigos e aviso sobre licença/arquitetura/plataforma. Não redistribuir binário de terceiros sem verificação jurídica e técnica.

## 11.4 Exemplo de cues

```json
{
  "schema_version": "1.0",
  "audio_path": "assets/voice/linha01.wav",
  "start_seconds": 0.0,
  "cues": [
    {"start_seconds": 0.00, "end_seconds": 0.11, "viseme_id": "silence"},
    {"start_seconds": 0.11, "end_seconds": 0.27, "viseme_id": "B"},
    {"start_seconds": 0.27, "end_seconds": 0.40, "viseme_id": "D"},
    {"start_seconds": 0.40, "end_seconds": 0.53, "viseme_id": "A"}
  ]
}
```

## 11.5 Expressão e atuação

O módulo de expressões deve receber intenções como `skeptical`, `happy`, `surprised` e `thinking`, convertendo-as em *presets editáveis* de canais faciais. Associar expressões a clips temporais independentes do lipsync. Para emoção derivada do texto/áudio, o agente pode **propor** uma pista de interpretação, mas o núcleo não deve inferir sentimentos como verdade objetiva.

---

# 12. Objetivos espaciais, cinemática inversa e contato (M5)

## 12.1 Tipos de objetivo

`reach_target`, `finger_touch`, `point_at`, `look_at`, `palm_align`, `grasp_primitive`. Cada comando declara `target_ref`, `space` (`WORLD`, `OBJECT`, `BONE_LOCAL`), `tolerance_m`, `max_iterations`, `solver`, `start/end`, política de falha. As coordenadas são transformadas pelo adaptador antes da resolução.

## 12.2 Solvers

Começar por IK/constraints nativas quando aplicáveis e por um solver geométrico simples para cadeias curtas (CCD ou FABRIK, escolhido após testes). Limitadores de articulação e prioridades devem ser aplicados a cada iteração; emitir erro residual e flag de convergência. Um objetivo **inalcançável** retorna `UNREACHABLE_TARGET` com a melhor solução e diagnóstico, sem retorcer o modelo ilimitadamente.

**Agarre:** inicialmente apenas primitivas (esfera, cilindro, caixa) ou pontos de contato definidos manualmente. A mão recebe pontos de alvo por dedo e fase de aproximação/fechamento. Estabilidade é verificada em frames amostrados. Colisões e física completas são pesquisa futura, não requisito do M5.

---

# 13. Protocolo JSON, comandos e erros

## 13.1 Envelope universal

Todas as operações usam JSON UTF-8. Campos com `schema_version` principal incompatível geram rejeição. `command_id` identifica a requisição; `operation_id` identifica o resultado editável/idempotente. Não incluir nome de arquivo externo como objeto livre quando puder ser referenciado por `character_id` ou `target_ref` previamente inspecionado.

```json
{
  "schema_version": "1.0",
  "command_id": "c-0001",
  "operation": "get_capabilities",
  "character_id": null,
  "dry_run": true,
  "payload": {}
}
```

### Resposta de sucesso

```json
{
  "schema_version": "1.0",
  "command_id": "c-0001",
  "status": "ok",
  "data": {
    "plugin_version": "0.1.0",
    "blender_version": "4.5.x",
    "capabilities": ["inspect_rig", "hand_curl", "hand_gestures"]
  },
  "warnings": [],
  "artifacts": []
}
```

### Resposta de falha

```json
{
  "schema_version": "1.0",
  "command_id": "c-0002",
  "status": "error",
  "error": {
    "code": "RIG_NOT_CALIBRATED",
    "message": "O dedo indicador direito não possui eixo de flexão validado.",
    "details": {"joint": "right.index", "action": "run_calibration"},
    "retryable": false
  },
  "warnings": [],
  "artifacts": []
}
```

## 13.2 Operações estáveis v1

| Operação | Entrada principal | Saída |
|---|---|---|
| `get_capabilities` | sem personagem | versões, features, limites |
| `list_characters` | sem personagem | armatures e estado de perfil |
| `inspect_rig` | `character_id` | joints, confiança, capacidades |
| `propose_rig_profile` | `character_id` | perfil proposto, avisos |
| `calibrate_rig` | `character_id`, correções e confirmações | perfil confirmado/id |
| `set_semantic_pose` | parâmetros por dedo | pose semântica validada |
| `animate_gesture` | gesto e cronologia | clip/preview/artifacts |
| `plan_animation` | clips/tracks | plano, conflitos, custos |
| `preview_animation` | `plan_id` ou `clip_id` | snapshot id, frames-chave |
| `cancel_preview` | `preview_id` | restauração e status |
| `commit_animation` | `plan_id`, política | actions/strips/ids |
| `inspect_animation` | `operation_id` | parâmetros e artefatos |
| `remove_animation` | `operation_id`, confirmação | resultado/avisos |
| `validate_animation` | plano/artefatos | métricas/violations |
| `import_visemes` (M3) | cues + perfil | clips faciais |
| `animate_target` (M5) | objetivo espacial | solução/erro residual |

**Políticas comuns:** `output=preview|commit`, `on_conflict=error|blend|replace_owned`, `on_uncalibrated=error|request_mapping`, `clamp_values=true` somente quando explícito. Ao receber um valor fora do intervalo, preferir erro descritivo ao clamp silencioso.

## 13.3 Erros e níveis

`INVALID_SCHEMA`, `UNSUPPORTED_VERSION`, `INVALID_PARAMETER`, `CHARACTER_NOT_FOUND`, `RIG_NOT_CALIBRATED`, `AMBIGUOUS_BONE_MAP`, `UNSUPPORTED_RIG`, `CHANNEL_CONFLICT`, `PREVIEW_NOT_FOUND`, `ARTIFACT_MODIFIED`, `OPERATION_EXISTS_WITH_DIFFERENT_HASH`, `FILE_ACCESS_DENIED`, `AUDIO_BACKEND_UNAVAILABLE`, `UNREACHABLE_TARGET`, `SOLVER_FAILED`, `BLENDER_CONTEXT_UNAVAILABLE`, `TIMEOUT`, `INTERNAL_ERROR`. O agente recebe **código estável**, mensagem amigável e `details` tipado para correção.

## 13.4 Validação e limites da API

Usar JSON Schema (ou biblioteca equivalente compatível com o Python embutido no Blender), campos obrigatórios e enums, limites para array/intervalos, números finitos (`NaN`/infinito proibidos), ids normalizados e tamanho máximo de payload configurável. Devolver erros localizados com caminho JSON. Contratos devem ser testados com fixtures negativas.

---

# 14. MCP e integração com agentes (M4)

O **MCP não deve conter a lógica de animação**. Sua tarefa é converter chamadas de ferramenta para o mesmo envelope JSON validado usado pela UI/CLI. O sidecar MCP roda fora do processo Blender, facilitando atualização de dependências e evitando carregar bibliotecas extras no Python embarcado.

## 14.1 Ferramentas MCP sugeridas

`motionbridge_get_capabilities`, `motionbridge_inspect_rig`, `motionbridge_calibrate_rig`, `motionbridge_plan_animation`, `motionbridge_preview_animation`, `motionbridge_commit_animation`, `motionbridge_validate_animation`, `motionbridge_manage_operation`, `motionbridge_import_visemes` e `motionbridge_animate_target` (quando suportado). Retornar JSON estruturado e, opcionalmente, caminhos locais de prévias autorizados; não exigir que o agente parseie texto livre.

## 14.2 Fluxo de agente recomendado

```text
1. get_capabilities
2. list_characters / inspect_rig
3. propose_rig_profile (se necessário)
4. calibrate_rig (com revisão quando confiança baixa)
5. plan_animation (dry_run)
6. preview_animation
7. validate_animation
8. corrigir apenas parâmetros/canais problemáticos
9. commit_animation
10. reabrir/verificar artefatos e salvar arquivo
```

Ao detectar conflito entre animações, o agente deve solicitar/definir política explícita em vez de simplesmente sobrescrever valores existentes. Não executar loops infinitos de tentativa: limite de iterações e comparação de métricas em cada nova tentativa.

## 14.3 Transporte local

Desligado por padrão. Uma ação humana ativa "Start Agent Bridge", gerando token efêmero e endpoint em loopback; o sidecar usa stdio MCP em sua conexão com o cliente. Mensagens da ponte são autorizadas, auditadas e consumidas na thread principal do Blender. Implementar timeout, heartbeat, status conectado/desconectado, fila limitada e fechamento limpo ao desativar a extensão. Nunca expor `0.0.0.0` ou `eval/exec`; nenhuma execução remota arbitrária. Se forem necessários caminhos de áudio/modelo, trabalhar com allowlist de diretórios ou diálogo explícito de aprovação.

---

# 15. Interface gráfica do addon

**Local:** 3D Viewport → Sidebar (`N`) → aba **MotionBridge**. O addon continua útil sem MCP.

## 15.1 Painéis e comportamentos

| Painel | Elementos | Comportamento |
|---|---|---|
| **Character** | seletor de armature, perfil ativo, status | inspeção read-only e diagnóstico |
| **Rig Mapping** | mapa L/R, ossos por dedo, confiança | corrigir ossos, testar direção, salvar perfil |
| **Hands** | mão L/R, sliders por dedo, presets | atualizar pose em preview; opção de reset |
| **Timing** | start, duration, easing, strength, FPS | controla próximo clip; indicação em segundos |
| **Timeline** | lista de clips/tracks, conflitos, commit | permitir preview/reverse/replace/delete |
| **Face & Lip Sync** (M3) | mapeamento shape keys, import cues, áudio | controles de mouth e presets de expressão |
| **Agent Bridge** (M4) | status, start/stop, sessão, log | opt-in, mostrar apenas status/token mascarado |
| **Diagnostics** | problemas, warnings, validar, exportar relatório | links para propriedade/clip afetado |
| **Settings** | idiomas, dados, integração e versões | preferências persistentes |

## 15.2 UX de calibração

Abertura de rig ainda não perfilado → banner **"Needs Calibration"**. Botão **Analyze Rig** executa detecção e mostra pontuação; **Test Curl** move indicador lentamente em prévia e mostra eixo/sinal selecionado; **Confirm Mapping** salva. O botão **Restore Pose** deve ficar visível e funcionar mesmo se a análise falhar.

## 15.3 Feedback e erros

Não usar mensagens vagas como "Failed". Usar `RIG_NOT_CALIBRATED` com próxima ação, identificar osso e destacar o campo. Operações longas exibem progresso/cancelamento quando aplicável. Não abrir popup para cada warning não crítico. Status visual de preview deve alertar que não está salvo.

---

# 16. Estrutura do repositório e artefatos

```text
motionbridge/
├── README.md
├── LICENSE
├── CHANGELOG.md
├── pyproject.toml                 # tooling do core (se separado)
├── docs/
│   ├── architecture.md
│   ├── api_v1.md
│   ├── rig_profile.md
│   ├── installation.md
│   ├── agent_quickstart.md
│   ├── troubleshooting.md
│   └── ADR/                     # decisões arquiteturais
├── schemas/
│   ├── command_v1.schema.json
│   ├── response_v1.schema.json
│   ├── rig_profile_v1.schema.json
│   └── viseme_cues_v1.schema.json
├── core/
│   └── motionbridge_core/
│       ├── schema.py
│       ├── models.py
│       ├── rig.py
│       ├── curves.py
│       ├── hands.py
│       ├── gestures.py
│       ├── timeline.py
│       ├── face.py
│       ├── targets.py
│       └── validation.py
├── blender_extension/
│   ├── blender_manifest.toml
│   ├── __init__.py
│   ├── adapter/
│   │   ├── rig_inspector.py
│   │   ├── pose_writer.py
│   │   ├── animation_writer.py
│   │   ├── preview_state.py
│   │   └── compat.py
│   ├── ui/
│   │   ├── panels.py
│   │   ├── operators.py
│   │   └── properties.py
│   ├── bridge/                   # M4, opcional
│   │   └── dispatcher.py
│   └── vendor_core/              # cópia empacotada sem installs dinâmicos
├── mcp_server/                   # M4, processo externo
│   ├── server.py
│   └── client.py
├── assets/
│   ├── rig_fixture_a.blend
│   ├── rig_fixture_b.blend
│   ├── face_fixture.blend
│   └── short_voice_fixture.wav  # licença/autorização documentadas
├── examples/
│   ├── fist_command.json
│   ├── hand_sequence.json
│   ├── lip_sync_cues.json
│   └── expected_responses/
├── tests/
│   ├── unit/
│   ├── contracts/
│   ├── integration_blender/
│   ├── regression/
│   └── fixtures/
├── scripts/
│   ├── build_extension.py
│   ├── smoke_blender.py
│   ├── test_in_blender.py
│   └── capture_previews.py
└── .github/workflows/
    ├── quality.yml
    └── blender_smoke.yml
```

**Princípio:** o diretório da extensão deve conter o necessário para funcionar sem instalar dependências durante a execução. `core` deve poder ser testado fora do Blender; scripts de build sincronizam o core empacotado para a extensão e impedem divergência entre versões.

---

# 17. Empacotamento e compatibilidade Blender

## 17.1 Formato

Usar **Blender Extensions** com `blender_manifest.toml` e `__init__.py`. A especificação oficial do manifesto é a fonte de verdade para campos obrigatórios e permissões. Abaixo um exemplo **indicativo** que deverá passar pelo verificador da versão do Blender usada; trocar a licença e maintainer somente quando definidos pelo mantenedor.

```toml
schema_version = "1.0.0"
id = "motionbridge"
version = "0.1.0"
name = "MotionBridge"
tagline = "Semantic animation controls for AI agents and artists"
maintainer = "MotionBridge Contributors"
type = "add-on"
tags = ["Animation", "Rigging"]
blender_version_min = "4.5.0"
license = ["SPDX:GPL-3.0-or-later"]

[permissions]
files = "Read and write approved animation profiles, audio cues, and reports"
```

**Observações:** a opção GPL é a escolha técnica inicial de planejamento, sujeita à decisão formal do autor e compatibilidade com política de distribuição Blender. O addon inicial não precisa de permissão de rede; M4 adiciona `network` com justificativa apropriada e obedece ao estado de acesso online. Revalidar o manifesto com ferramentas oficiais; evitar instalar dependências com `pip` silenciosamente dentro do Blender.

## 17.2 Comandos de build e smoke

A rotina de CI deve invocar (ajustando caminho/nome conforme versão do Blender real):

```bash
blender --background --factory-startup --python scripts/test_in_blender.py
blender --command extension validate blender_extension/
blender --command extension build --source-dir blender_extension --output-dir dist/
```

A sintaxe dos comandos precisa ser verificada na instalação alvo; **não considerar esses exemplos comprovação de execução**. Para testes de UI, incluir etapa manual/documentada porque modo background não cobre painéis e interação visual. Não vender compatibilidade 5.x até executar smoke naquela versão.

---

# 18. Qualidade, testes e critérios de aceite

## 18.1 Pirâmide de testes

**Unidade (fora do Blender):** funções `smoothstep`, curvas, normalização, distribuição de flexão, quaternion unitário, conflitos de canais, versionamento de schema, entrada inválida e determinismo. Sem `bpy` importado.

**Contrato:** cada operação JSON válida/ inválida, `dry_run`, idempotência, conflitos, reenvio de comando, `schema_version`, tratamento de timeout e erros serializáveis.

**Integração Blender headless:** carregar rigs fixtures, detectar dedos, aplicar gesto, extrair transformações avaliadas, comparar tolerâncias, salvar/reabrir `.blend`, verificar Action/slot correto e reversibilidade de preview.

**UI manual:** instalar/ativar, escolher rig, fazer calibração, arrastar sliders, conferir visual e desativar. Testar Windows e Linux prioritariamente; macOS conforme disponibilidade, sem afirmar teste não realizado.

## 18.2 Métricas de animação

- **Intervalos:** nenhuma articulação sai dos limites calibrados; verificar ângulos relativos à referência.
- **Continuidade:** distância angular entre quaternions adjacentes e velocidades por quadro abaixo de limites definidos por gesto/perfil.
- **Tempo:** início/fim dos movimentos dentro de 1 frame do pedido para saída *baked*; duração em segundos preservada em FPS distintos.
- **Contato (M5):** erro euclidiano entre alvo e ponta do dedo em tolerância declarada (valor inicial sugerido 0,01 unidades Blender em fixture na escala 1, a recalibrar pela escala real).
- **Lipsync (M3):** bordas dos cues respeitadas dentro de 1 frame; presença de chaves de neutralidade/silêncio; sem valores fora de faixa.
- **Preservação:** Action original mantém hash/curvas antes e após preview/commit sem autorização de alteração.
- **Persistência:** reabrir arquivo reproduz amostras de pose numericamente próximas após gravar.

## 18.3 Testes obrigatórios M1 (checklist)

- [ ] Instalação por ZIP da extensão e desinstalação limpa.
- [ ] Lista rig com cadeia de dedos e confiança, sem modificar pose.
- [ ] Correção manual de osso mapeado incorretamente.
- [ ] Calibração não inverte dedos/estoura limites.
- [ ] `finger_curl=0`, `0.5`, `1` gera flexão progressiva em cinco dedos.
- [ ] `fist`, `point`, `thumbs_up`, `open_hand` executam com duração parametrizada.
- [ ] Preview e cancelamento restauram pose inicial.
- [ ] Commit escreve Action separada, editável e persistente.
- [ ] Commit em cena com animação existente não apaga keyframes alheios.
- [ ] Reexecutar mesmo `operation_id` não duplica artefatos.
- [ ] Comando inválido produz erro estável sem corromper `.blend`.
- [ ] Testes unitários e integração rodam sem erros.
- [ ] Vídeo/GIF ou screenshots comparativos de abertura, punho e apontar arquivados na release interna.

## 18.4 Benchmark e documentação de regressões

Criar JSON de métricas por teste contendo versão Blender, sistema, CPU, nº de ossos, FPS, duração, tempo de geração, erro máximo de pose e estado da execução. Ao corrigir bug, adicionar fixture/teste que reproduza o problema antes do patch.

---

# 19. Plano de desenvolvimento por marcos e tarefas atômicas

**Dependências:** M0 → M1 → M2 → M3/M4 (podem progredir em paralelo após contrato estável) → M5. Cada marco tem *Definition of Done* própria; funcionalidades incompletas ficam atrás de flags, não expostas como estáveis.

## M0 — Fundação e primeira execução

**Tarefas:** criar repositório/licença/README; especificar schemas JSON; configurar `pyproject`, formatador e teste; criar extensão com manifesto, registro/desregistro, painel básico; criar fixture de mão; adicionar harness Blender headless; escrever ADR-001 (arquitetura) e ADR-002 (Actions/slots).

**Entrega:** ZIP instalável com painel e `get_capabilities`/`list_characters` mesmo antes de animar. **DoD:** instalação, testes de registro, pipeline inicial e documentação reproduzível.

## M1 — MVP real: mãos e gesto exportável

**Tarefas ordenadas:**

1. Implementar leitura de armature e relatório de ossos (`inspect_rig`).
2. Mapear cadeia de dedos em fixture A e salvar perfil v1.
3. Calibrar eixo/sinal e limites por dedo com preview reversível.
4. Implementar core de curvas, quaternions e `finger_curl` com testes.
5. Criar presets `open_hand`, `fist`, `point`, `thumbs_up`.
6. Implementar `animate_gesture` e `plan_animation`, validação de campos e tempo.
7. Criar snapshot de preview/cancel; verificar rollback.
8. Implementar `commit_animation` com Actions e slots da API alvo.
9. Garantir persistência ao salvar/reabrir arquivo e não destruição de Action existente.
10. Publicar exemplos JSON e walkthrough de 5 minutos.

**Entrega:** primeira release `0.1.0`. **DoD:** todos os itens do checklist M1 aprovados em Blender instalado; gerar material de demonstração a partir da fixture e registrar eventuais limitações.

## M2 — Generalização, precisão e composição

**Tarefas:** fixture B; heurística de confiança e assistente de mapeamento; polegar com oposição; spread; perfis de relaxamento; clips por id; edição/remoção owned; trilhas e conflitos; NLA opcional; testes de rotação e sinais em dois rigs.

**Entrega:** `0.2.0`; 4 gestos básicos em rigs A/B sem código de ossos específico no comando. **DoD:** cross-rig test, profile migration e conflict tests aprovados.

## M3 — Rosto e lipsync

**Tarefas:** criar face fixture; listar shape keys em uma/múltiplas malhas; painel de mapeamento; presets de expressão; parser de viseme cues; geração de curvas; mistura de mouth + emotion; conector externo Rhubarb opcional com erros; testes para FPS e horários.

**Entrega:** `0.3.0`; exemplo de 4 s de áudio com cues e expressão editáveis. **DoD:** lipsync importado reproduzido depois de reabrir, independentemente da presença do addon.

## M4 — Ferramentas para agentes e validação

**Tarefas:** implementar bridge local com sessão/token e fila thread-safe; sidecar MCP; ferramentas com schema; dry-run/preview/commit; relatórios geométricos; captura de frames por demanda; CLI simples; guia de uso por agentes; teste extremo de entradas inválidas; reentrância e limites.

**Entrega:** `0.4.0`; agente externo realiza o fluxo C7 sem acessar `bpy` diretamente. **DoD:** segurança local verificada e relatório de integração arquivado.

## M5 — Objetivos e interações

**Tarefas:** espaços de coordenadas; `target_ref` resolvido; `finger_touch`, `point_at`, `look_at`; IK simples; feedback de convergência; pontos de pega em primitiva; teste de estabilidade do contato; UI de alvo e tolerância.

**Entrega:** `0.5.0`; toque e agarre simples em fixture. **DoD:** erro residual/limites comprovados e falhas inalcançáveis comunicadas sem deformações absurdas.

## M6 — Preparação de distribuição pública

**Tarefas:** validação de licenças; revisão de API 5.x; documentação com capturas e tutoriais; migrações de schemas; instabilidade e desempenho; empacotamento cross-platform; testes de extensão oficial; registro de bugs conhecidos e release notes.

**Entrega:** candidato `1.0.0` **somente se os critérios dos recursos anunciados passarem**; versões menores intermediárias são permitidas.

---

# 20. Matriz de riscos e estratégias de contenção

| Risco | Impacto | Mitigação |
|---|---|---|
| Bone axes variam entre rigs | Alto | calibração explícita, fingerprint, perfil manual |
| Rig inclui controles indiretos/constraints existentes | Alto | flag unsupported até adapter testado; não manipular deform bone às cegas |
| Blender 5.x altera API de animação | Alto | compat layer + CI/smoke por versão; evitar API legacy de F-Curves |
| Preview não restaura estado | Alto | snapshot por propriedade, `try/finally`, testes de interrupção |
| Commit sobrescreve animador | Crítico | Action própria, ownership e política de conflito default=error |
| MCP manipula cena sem autorização | Crítico | opt-in, loopback/token, allowlist, schema, comandos seguros, audit log |
| Lipsync português impreciso | Médio | cues editáveis, backend alternativo, documentação franca |
| Performance em rigs pesados | Médio | amostragem e cache, gravação em lote, benchmarks |
| Escopo cresce antes do MVP | Alto | gates M0/M1 inegociáveis, nenhuma pesquisa futura bloqueia mão |
| Licença de dependência/bundle conflitante | Médio | inventário e revisão antes de redistribuição |
| Não haver Blender em CI | Médio | unit tests independentes, runner local de integração e evidências |

**Regra de bloqueio:** risco crítico sem teste de mitigação impede marcar release como pronta.

---

# 21. Decisões técnicas e temas ainda em aberto

**Fixadas para implementação:** Python no addon; core independente; JSON tipado; fases; uso de quaternions; perfil anatômico por rig; actions baked não destrutivas; MCP externo opcional; offline-first.

**Não bloqueiam M0/M1:** nome final/branding, backend de lipsync alternativo, MediaPipe, UI multilíngue, suporte a rigs não humanos, uso futuro de Rust, exportação Three.js e física detalhada.

**Exigem decisão ao surgir:** licença final do projeto e licença das fixtures; plataforma/versões exatas de Blender suportadas por release; política de atualização de perfis ao alterar o rig; uso de Drivers versus somente bake em recursos avançados; validação e licenciamento de binários de terceiros; nível de acesso a arquivos concedido por MCP.

**Registro ADR:** cada decisão significativa terá `ADR-xxx`, contexto, opções avaliadas, decisão, consequências e teste que a valida. Mudanças em schema v1 devem respeitar compatibilidade semântica ou aumentar versão principal.

---

# 22. Política de testes, versionamento, segurança e release

**Versionamento:** SemVer para extensão; versão independente de schema (`1.0`); gravar `engine_version`, `profile_version`, `blender_version` e hash dos comandos nos artefatos. Migrações de perfis devem ser testadas e reversíveis via backup antes de converter.

**Branches/PRs:** uma funcionalidade por commit ou PR com testes, mudança de contrato documentada e screenshot quando alterar UI. Não juntar mudança destrutiva a refatoração sem teste de preservação.

**Log:** níveis DEBUG/INFO/WARNING/ERROR, identificador de operação e contexto técnico sem revelar áudio/texto bruto desnecessariamente. Exportar diagnóstico sanitizado para suporte.

**Arquivos:** normalizar caminhos, evitar path traversal, não abrir executáveis externos sem consentimento. Se conector Rhubarb for instalado, usuário seleciona binário aprovado; capturar stdout/stderr, timeout e retorno. Não baixar/rodar executáveis silenciosamente.

**Distribuição:** produzir `.zip` da extensão, SHA-256 do build, CHANGELOG, suporte testado por SO/Blender, exemplos, documentação de licença. Empacotar apenas materiais com direitos conhecidos. A política do repositório oficial de extensões Blender deve ser revisada antes de publicar.

---

# 23. Entregáveis finais por marco e pacote para o usuário

Cada marco deve entregar **código-fonte completo**, **ZIP instalável quando aplicável**, **fixtures `.blend`**, **comandos JSON de exemplo**, **relatório de testes com versão do Blender**, **capturas ou pequeno vídeo demonstrativo**, **README atualizado**, **lista de limitações reais** e **instruções de reprodução**. Não considerar um screenshot como prova de que um gesto é editável; verificar Action e keyframes.

## 23.1 Demonstração principal da V1

Cena: personagem estilizado com dois braços visíveis. Em 0–1 s, mão aberta; 1–2 s, punho; 2–3 s, apontar; 3–4 s, sinal de positivo. O agente gera clips com comandos JSON e salva `.blend`. Após reabertura, a animação funciona sem a extensão ativa; as Actions são acessíveis pelo editor; o mesmo JSON funciona no rig B com perfil distinto. Um relatório final indica articulações mapeadas, erros e artefatos criados.

## 23.2 Demonstração secundária de lipsync (M3)

Personagem fala áudio de teste de 3–5 s, com visemas temporizados e uma expressão simultânea. A boca deve voltar ao neutro após o áudio. Salvar, reabrir, conferir curvas. Documentar se os cues vieram de Rhubarb, foram editados manualmente ou gerados por outro backend.

---

# 24. Instruções de execução para o agente desenvolvedor

## 24.1 Ordem mandatória das primeiras ações

1. **Verificar ambiente:** localizar Blender executável, registrar versão real, Python embutido e sistema. Caso Blender esteja ausente, iniciar testes independentes do `core` e registrar bloqueio para integração; não inventar resultados.
2. **Ler documentação oficial** de Extensions, `PoseBone`, Actions/slots, timers e regras de thread da versão alvo.
3. **Criar repositório** segundo seção 16, schemas iniciais e documentação.
4. **Construir M0 completamente** e validar instalação em Blender real.
5. **Construir primeiro caminho M1:** um rig fixture → dedo indicador → slider → preview → cancel → keyframe → reabrir. Só depois generalizar 5 dedos/gestos.
6. **Executar e registrar testes** a cada incremento; se falhar, consertar antes de avançar.
7. **Finalizar M1 com evidência** de requisitos e checklist; só então iniciar M2 ou M3.

## 24.2 Regras para programação autônoma

- Implementar funcionalidades, não apenas gerar pseudocódigo ou interfaces decorativas.
- Quando uma API Blender for ambígua, testar um script mínimo no Blender alvo e armazenar o resultado.
- Não trocar uma solução determinística simples por IA externa sem justificar ganho e custo.
- Nunca "corrigir" falha visual com números hard-coded específicos de um único rig sem atualizar perfil/testes.
- Tratar `pose.bones`, transformações locais e espaços de matriz cuidadosamente; preservar pose neutra.
- Não ocultar erros de calibração com `try/except` silencioso.
- Separar trabalho de `bpy` de processamento externo e respeitar thread principal.
- Priorizar integridade do arquivo `.blend`; salvar cópia antes de testes destrutivos.
- Ao atingir limite ou bloqueio, produzir relatório factual do que existe, o que falhou, como reproduzir e o próximo passo mínimo; não declarar concluído.

## 24.3 Modelo de relatório ao final de cada ciclo

```text
Ciclo / commit:
Blender e SO testados:
Requisitos RF cobertos:
Arquivos criados/alterados:
Testes executados (comando, resultado, evidência):
Artefato instalável ou caminho do build:
Limitações reais:
Problemas em aberto por severidade:
Próxima tarefa mais curta com critério de aceite:
```

## 24.4 Primeira tarefa concreta (ticket MB-001)

**Título:** Criar extensão mínima instalável e inspecionar um armature sem alterar a cena.

**Entrada:** Blender 4.5 LTS ou versão local compatível, fixture simplificada de armature.

**Implementação:** manifesto válido, registro de addon, painel MotionBridge, botão `Inspect Rig`, operador que lista `pose.bones`, nomes, pais e matrizes de repouso, saída JSON no painel/arquivo autorizado; comando `get_capabilities` disponível pelo core.

**Aceite:** instalar ZIP; ativar/desativar sem erros; selecionar armature; inspeção retorna JSON determinístico; nenhum keyframe, Action ou transformação é modificado; teste headless reexecuta a inspeção e compara resultado esperado.

**Próximo ticket:** MB-002 — mapear e calibrar o indicador do rig fixture A, com preview reversível e testes em `curl=0/0.5/1`.

---

# 25. Referências técnicas verificadas

As fontes abaixo orientam a implementação e devem ser revisitadas conforme a versão real de Blender utilizada. Não substituem testes da API instalada.

1. **Blender 5.0 — Como criar Extensions (manifesto e distribuição):** https://docs.blender.org/manual/en/5.0/advanced/extensions/getting_started.html
2. **Blender — Schema do manifesto para extensões:** https://developer.blender.org/docs/features/extensions/schema/1.0.0/
3. **Blender 4.5 — Add-ons e política de extensões:** https://docs.blender.org/manual/en/4.5/advanced/extensions/addons.html
4. **Blender Python API — Armatures and Bones:** https://docs.blender.org/api/main/info_gotchas_armatures_and_bones.html
5. **Blender 4.5 — Actions e F-Curves/slots:** https://docs.blender.org/api/4.5/bpy.types.Action.html
6. **Blender 5.0 — Mudanças na Python API:** https://developer.blender.org/docs/release_notes/5.0/python_api/
7. **Blender 4.5 — Application Timers:** https://docs.blender.org/api/4.5/bpy.app.timers.html
8. **Blender — Python Threads Are Not Supported:** https://docs.blender.org/api/main/info_gotchas_threading.html
9. **Blender 4.5 — NLA e composição:** https://docs.blender.org/manual/en/4.5/editors/nla/sidebar.html
10. **Blender — Diretrizes de desenvolvimento de add-ons:** https://developer.blender.org/docs/handbook/extensions/addon_guidelines/
11. **Rhubarb Lip Sync — projeto e formatos de boca:** https://github.com/DanielSWolf/rhubarb-lip-sync
12. **Rhubarb Lip Sync — changelog, suporte fonético não inglês:** https://github.com/DanielSWolf/rhubarb-lip-sync/blob/master/CHANGELOG.md
13. **MediaPipe Tasks Vision — API e HandLandmarker (expansão opcional):** https://ai.google.dev/edge/api/mediapipe/python/mp/tasks/vision

---

# 26. Glossário operacional

**Action:** bloco de dados de animação do Blender; pode usar slots/camadas nas versões recentes. **Armature:** esqueleto do personagem. **Bake:** transformar solução procedural em keyframes editáveis. **Clip:** unidade temporal de movimento semanticamente descrita. **Constraint:** restrição de transformação do Blender. **Driver:** curva/expressão que liga propriedades. **Fingerprint:** assinatura estrutural usada para verificar se um perfil continua válido. **IK:** cinemática inversa, cálculo de articulações a partir de alvo. **MCP:** protocolo de ferramentas utilizado para interação estruturada de agentes com servidores. **Morph target/shape key:** deformação de malha controlada por peso. **NLA:** editor de animação não linear. **PoseBone:** representação animável de osso de armature. **Rig profile:** mapa de ossos, eixos, limites e controles semânticos. **Solver:** algoritmo que resolve uma pose ou movimento. **Visema:** formato visual da boca associado a grupo de sons.

---

# 27. Critério global de conclusão

MotionBridge será considerado funcional como **MVP** quando um agente puder produzir a demonstração de quatro gestos por comandos semânticos, com rig calibrado, prévia reversível, gravação não destrutiva, Actions editáveis, persistência de arquivo e suíte de testes aprovadas. Não é necessário MCP ou lipsync para afirmar "MVP de mãos"; entretanto, não se deve chamar o projeto de "sistema completo" antes da conclusão e teste das capacidades anunciadas de rosto, interface de agente e interação espacial.

**Prioridade absoluta:** primeiro um dedo com movimento correto e testado; depois uma mão; depois dois rigs; depois rosto e integrações. O diferencial é **precisão, previsibilidade, compatibilidade e editabilidade para agentes**, não volume de recursos no papel.

