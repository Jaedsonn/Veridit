# ADR-027 – Adição das organizações no banco de dados

- Status: Aceita
- Data: 2026-12-01
- Afeta: ADR-020 (Banco Central compartilhado com posse por serviço e privilégio mínimo), ADR-026 (Bancos de dados com organizações e papéis)

## Contexto

Dada uma nova demada que surgiu onde o cliente necessitava de isolamento de informações a nível de banco de dados por organizações, essa ADR permite um novo formato de banco de dados onde é necessário particionar o banco por `tenants`, garantindo isolamento pedido pelo cliente.

## Desvio em relação ao documento original

- **Previsto:** Banco de dados central com usuários, registro de conteúdos, pacotes/créditos e outros; acessado por autenticação, pagamento, captura e armazenamento (seção 4.1; ADR-010).
- **No repositório:** A modelagem do banco de dados será alterada para utilizar o modelo de banco e tabelas compartilhadas. O plano presente em docs/banco-de-dados.md será alterado.
- **Motivação:** Quando uma query roda com um tenant_id, o banco ignora todas as outras partições e lê apenas o pedaço referente àquela organização, tornando a consulta mais rápida.

## Decisão

- Separação de tenants a nível de banco de dados
- Mudança na modelagem inicial do banco
- Novo schema de grants por tabela

## Consequências (positivas / negativas)

- (+) Cada organização ganha uma partição exclusiva, e usuários individuais são agrupados por hash
- (+) Possibilita o sub-particionamento dentro das tabelas
- (-) Aumento da complexidade das operações no banco de dados

## Limitações conhecidas

- **Exigência 3 do cliente:** instituições públicas não devem ter os dados no mesmo banco de outras organizações. A partição por `tenant_id` separa os dados **dentro do mesmo banco** (`veriditi`), com isolamento lógico (filtro por `tenant_id` em toda consulta, RNF09) e físico só no nível da partição. Isso **não cumpre a letra** da exigência. Fica como limitação conhecida, a confirmar com o cliente (registrado em 2026-12-06, #98).
- O esquema de partição (#101) pode agrupar tenants na mesma partição (ex.: `HASH`); ver `docs/banco-de-dados.md` §15.

## Alternativas consideradas

Não implementar as mudanças propostas devido ao tempo, mas descartada para tentar implementar tudo.