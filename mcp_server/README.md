# Servidor MCP do MotionBridge

Deixa um agente de IA (Claude Code, Claude Desktop ou outro cliente MCP) animar mãos **no Blender que você está
usando**, com ferramentas tipadas, sem escrever scripts nem mexer em `bpy`.

```
cliente MCP (Claude) ──stdio──▶ motionbridge_mcp.py ──127.0.0.1 + token──▶ Agent Bridge (Blender) ──▶ motor MotionBridge
```

## 1. Ligar a ponte no Blender

Viewport 3D → `N` → aba **MotionBridge** → painel **Agent Bridge** → **Start Agent Bridge**.

- Escuta só em `127.0.0.1`, numa porta aleatória, com um token novo a cada vez.
- Porta e token ficam em `~/.motionbridge/bridge.json` (no Windows, `C:\Users\<você>\.motionbridge\bridge.json`).
  O arquivo é apagado ao parar a ponte.
- **Stop Agent Bridge**, desativar a extensão ou fechar o Blender encerram a ponte.
- O painel mostra o número de pedidos, os últimos comandos e as tentativas com token errado. Depois de 20 tentativas
  erradas, a ponte se desliga sozinha.

## 2. Registrar o servidor no cliente

Só precisa do Python 3.11 ou mais novo; não há dependências.

**Claude Code:**

```bash
claude mcp add motionbridge -- python "E:/Motion Bridge/mcp_server/motionbridge_mcp.py"
```

**Claude Desktop** (`claude_desktop_config.json`):

```json
{"mcpServers": {"motionbridge": {"command": "python", "args": ["E:/Motion Bridge/mcp_server/motionbridge_mcp.py"]}}}
```

## Ferramentas

| Ferramenta | Faz |
|---|---|
| `motionbridge_status` | a ponte está ligada? porta, pedidos, últimos comandos |
| `motionbridge_get_capabilities`, `motionbridge_list_characters` | versões, gestos, controles; armatures do arquivo |
| `motionbridge_inspect_rig`, `motionbridge_propose_rig_profile`, `motionbridge_calibrate_rig` | esqueleto, detecção e calibração |
| `motionbridge_set_semantic_pose`, `motionbridge_animate_gesture`, `motionbridge_plan_animation` | poses, gestos e planos |
| `motionbridge_preview_animation`, `motionbridge_cancel_preview` | prévia reversível |
| `motionbridge_capture_frame` | **imagem** da mão (palma, dorso, lado do polegar, frente), para o agente conferir. Com `plan_id` + `seconds`, mostra um plano ainda não gravado naquele instante numa chamada só (prévia, render e restauração). Sem `plan_id`, renderiza a cena num `frame`/`seconds` (animação gravada) ou a prévia ativa (sem `frame`/`seconds`). A resposta diz a origem em `source` |
| `motionbridge_validate_animation`, `motionbridge_commit_animation` | validação e gravação |
| `motionbridge_grasp_object` | pegar um objeto da cena: braço, contato dos dedos na malha e o objeto preso à mão (ver `report`) |
| `motionbridge_manage_operation` | inspecionar ou remover uma operação gravada |
| `motionbridge_execute` | comando(s) JSON v1 brutos |

Os argumentos são os mesmos campos do contrato ([docs/api_v1.md](../docs/api_v1.md)). O servidor valida cada comando
localmente antes de enviar, então argumentos errados voltam como erro com o caminho do campo, sem chegar ao Blender.

Para poupar o contexto do agente, `plan_animation`, `commit_animation`, `animate_gesture` e `set_semantic_pose`
devolvem um **resumo** de cada clip: ids, gesto, lado, tempos, frames, alvos de curl e, quando houver, spread,
oposição e relax. Conflitos, custo, avisos e erros vêm completos. Passe `verbose: true` para receber os canais, o
easing e os hashes. `list_characters` traz `profile_review`, com os controles de confiança baixa no perfil salvo
(por exemplo, a oposição do polegar).

## Segurança

- Nenhuma ferramenta executa código: só comandos JSON validados pelo schema.
- A ponte nunca escuta fora de `127.0.0.1`, e o servidor MCP se recusa a conectar em outro host.
- O token é comparado em tempo constante. Pedidos limitados a 1 MiB, fila limitada a 32 e timeout de 60 s.
- O log da ponte guarda método, operação e status, nunca o conteúdo dos comandos.
- As capturas ficam em `~/.motionbridge/captures` e o servidor só lê imagens dessa pasta.

## Testar sem cliente MCP

```bash
python scripts/e2e_mcp.py
```

Abre um Blender sem janela com a ponte ligada e conduz o servidor MCP por stdio como um cliente faria: o fluxo C7
completo, com captura de imagem, mais os casos negativos. Depois confere que a ponte fecha ao desativar a extensão e
que a animação persiste ao reabrir o arquivo.
