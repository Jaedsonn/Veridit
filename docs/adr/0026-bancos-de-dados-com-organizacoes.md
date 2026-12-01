# ADR-026 – Bancos de dados com organizações e papéis

- Status: Aceita
- Data: 2026-12-01
- Afeta: ADR-010 (Divisão dos bancos de dados), ADR-020 (Banco Central compartilhado com posse por serviço e privilégio mínimo)

## Contexto

O cliente surgiu com novas demandas para criar organizações, em que os usuários que participam dela possuem diferentes papéis com níveis de autorizações diferentes, de administrador ou usuário comum.

## Decisão

1. **Novos atributos adicionados ao banco de dados estruturado (central):** Adição dos status "organização" e "papel" para um usuário que fazer parte de uma organização.
2. **Mudança no banco de dados não estruturado,** permitindo o compartilhamento de créditos e evidências entre usuários de uma mesma organização, mudando o carácter exclusivo do banco das provas.
3. **Novas telas,** para suportar as novas implementações.

## Consequências (positivas / negativas)

- (+) Estruturação do sistema para suporte à organizações.
- (+) Transferência de conhecimento/solicitações entre membros da mesma organização.
- (-) Perda da exclusividade de provas por usuário.

## Alternativas consideradas

Não implementar as mudanças propostas devido ao tempo, mas descartada para tentar implementar tudo.