# ADR-003 — Validação JSON sem dependências

**Status:** aceito (ciclo 1)

## Contexto
O plano pede JSON Schema "ou biblioteca equivalente compatível com o Python embutido do Blender" e proíbe instalar
pacotes silenciosamente. O Python do Blender não traz `jsonschema`.

## Decisão
Schemas JSON Schema 2020-12 publicados em `schemas/` (consumíveis por qualquer cliente) e um validador próprio,
`jsonschema_lite.py`, que implementa exatamente o subconjunto usado e **recusa** palavras-chave desconhecidas (o schema
não pode prometer algo que o validador ignora). Parser estrito: NaN/Infinity, chaves duplicadas, >256 KiB e
profundidade >24 são rejeitados. Defaults declarados no schema são aplicados pelo próprio schema.

Classificação dos erros: estrutura (`required`, `additionalProperties`, `type`, `oneOf`, `not`…) → `INVALID_SCHEMA`;
valor (`minimum`, `enum`, `pattern`…) → `INVALID_PARAMETER`; versão major → `UNSUPPORTED_VERSION`.

## Consequências
- Zero dependências; o mesmo comportamento dentro e fora do Blender.
- Recursos não implementados de JSON Schema (`format`, `$ref` remoto, `unevaluatedProperties`) não podem ser usados
  sem estender o validador e seus testes.

## Validação
`tests/unit/test_jsonschema_lite.py`, fixtures negativas em `tests/contracts/test_schema_contracts.py`, toda resposta
dos testes de contrato e integração é validada contra `response_v1`.
