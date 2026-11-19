# ADR-008 — Ponte local e servidor MCP fora do Blender

**Status:** aceito (ciclo 3, M4)

## Contexto
O RF-021 pede um servidor MCP local com operações tipadas, que leve um agente externo a executar o C7 ponta a ponta.
O plano (14) define as regras: a lógica de animação fica fora do MCP; o sidecar roda fora do Blender; a ponte vem
desligada e é ligada por ação humana; usa só loopback com token; mensagens são auditadas e consumidas na thread
principal; não há `eval`/`exec`; há timeout, fila limitada e fechamento limpo.

## Decisão
- **Ponte** (`core/motionbridge_core/bridge.py`, Python puro): TCP em `127.0.0.1`, porta aleatória, uma linha JSON por
  pedido. As threads de rede só fazem parse, autenticação (token de 32 bytes, `hmac.compare_digest`) e
  enfileiramento. O Blender consome a fila na thread principal: com um timer persistente quando há interface, e com
  `pump_now()` num laço quando roda sem janela (`scripts/bridge_host.py`).
- **Métodos:** `execute`, `execute_batch` e `capture` (fila), mais `ping` e `status` (respondidos na hora). Não existe
  nenhum método que receba código.
- **Limites:** 1 MiB por pedido, 32 na fila (`BUSY`), 60 s por pedido (`TIMEOUT`, e o job cancelado não roda
  depois), 20 tokens errados derrubam a ponte.
- **Descoberta:** porta e token num arquivo do usuário (`~/.motionbridge/bridge.json`, permissão 600 onde houver),
  apagado ao parar. O cliente só aceita host `127.0.0.1`.
- **Sidecar MCP** (`mcp_server/motionbridge_mcp.py`): stdio JSON-RPC, só biblioteca padrão. As ferramentas são geradas
  a partir dos schemas do contrato 1.1 (refs resolvidas), e cada comando é validado localmente antes de seguir.
  `capture_frame` devolve a imagem como conteúdo MCP.
- **Captura:** render Workbench enquadrado na mão. Câmera, motor, resolução, saída, sombreamento e frame atual são
  salvos e restaurados, e a câmera temporária é apagada.

## Alternativas descartadas
- HTTP e WebSocket: mais superfície e dependências, sem ganho para um único cliente local.
- SDK `mcp` dentro do Blender: carregaria dependências no Python embutido, que o plano manda evitar.
- Executar comandos direto na thread de rede: a API do Blender não é thread-safe.

## Consequências
- O agente controla o Blender aberto, mas só pelo contrato JSON. Salvar o arquivo continua sendo decisão da pessoa.
- Com o Blender ocupado (render longo, diálogo modal), o pedido expira com `TIMEOUT` e pode ser repetido.

## Validação
`tests/unit/test_bridge.py` (loopback, token, thread principal, timeout, limites, parada), `scripts/e2e_mcp.py`
(21 verificações no Blender real, incluindo token errado, fechamento ao desativar e persistência) e o passo
`agent_bridge_ui_timer` da passada de UI.
