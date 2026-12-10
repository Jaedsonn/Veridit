"""Tabela de rotas do gateway; um serviço novo só acrescenta linhas"""

from typing import Final

from gateway_service.domain import RateKey, RateLimit, Route

LOGIN_LIMIT: Final = RateLimit("login", 5, 60.0, RateKey.IP_AND_EMAIL)
REGISTER_LIMIT: Final = RateLimit("register", 10, 60.0)
RESEND_LIMIT: Final = RateLimit("resend", 10, 60.0)
# Token bucket: rajada igual à capacidade e depois 1 ficha a cada período/capacidade
# (forgot por e-mail: 3 de rajada, depois 1 a cada 20 min)
FORGOT_IP_LIMIT: Final = RateLimit("forgot_ip", 10, 3600.0)
FORGOT_EMAIL_LIMIT: Final = RateLimit("forgot_email", 3, 3600.0, RateKey.EMAIL)
RESET_LIMIT: Final = RateLimit("reset_ip", 10, 3600.0)
# Segundo fator (#18): o auth trava o mfa_token na 5ª falha; aqui limita a troca de tokens
MFA_LIMIT: Final = RateLimit("mfa", 20, 60.0)
MFA_EMAIL_LIMIT: Final = RateLimit("mfa_email", 5, 60.0)
# Verificação pública (RF17): cada pedido consulta o banco e pode trazer até 200 MB
VERIFY_LIMIT: Final = RateLimit("verify", 30, 60.0)
# Captura (#29): cobra créditos no POST; a web consulta o status a cada 2 s no GET
CAPTURE_LIMIT: Final = RateLimit("captures", 60, 60.0)
# Cada pedido gera uma cobrança no provedor: limita rajadas de cliques e scripts (REQ05)
ORDER_LIMIT: Final = RateLimit("orders", 10, 60.0)
# Webhook do provedor de pagamento (#23): público e sem JWT (a assinatura é conferida no payment).
# O limite por IP só barra inundação: os avisos do provedor saem de poucos IPs
WEBHOOK_LIMIT: Final = RateLimit("payment_webhook", 120, 60.0)
# Escrita em organizações (#106): freia quem testa e-mails no "adicionar membro"
# (docs/banco-de-dados.md §15)
ORGANIZATION_LIMIT: Final = RateLimit("organizations", 30, 60.0)
# Troca de contexto (#105): cada pedido trava o vínculo e emite um access token
CONTEXT_LIMIT: Final = RateLimit("context", 30, 60.0)

ROUTES: Final[tuple[Route, ...]] = (
    Route(
        "/api/auth/register", "auth", "/auth/register", public=True, rate_limits=(REGISTER_LIMIT,)
    ),
    Route("/api/auth/verify-email", "auth", "/auth/verify-email", public=True),
    Route(
        "/api/auth/verify-email/resend",
        "auth",
        "/auth/verify-email/resend",
        public=True,
        rate_limits=(RESEND_LIMIT,),
    ),
    Route("/api/auth/login", "auth", "/auth/login", public=True, rate_limits=(LOGIN_LIMIT,)),
    Route("/api/auth/refresh", "auth", "/auth/refresh", public=True),
    # O mfa_token vai no corpo e só o auth o valida (aud="mfa"); o gateway nunca o aceita
    # como Bearer, porque o verificador exige aud="veriditi"
    Route(
        "/api/auth/mfa/totp/setup",
        "auth",
        "/auth/mfa/totp/setup",
        public=True,
        rate_limits=(MFA_LIMIT,),
    ),
    Route(
        "/api/auth/mfa/totp/confirm",
        "auth",
        "/auth/mfa/totp/confirm",
        public=True,
        rate_limits=(MFA_LIMIT,),
    ),
    Route(
        "/api/auth/mfa/email/send",
        "auth",
        "/auth/mfa/email/send",
        public=True,
        rate_limits=(MFA_EMAIL_LIMIT,),
    ),
    Route(
        "/api/auth/mfa/verify", "auth", "/auth/mfa/verify", public=True, rate_limits=(MFA_LIMIT,)
    ),
    # IP antes do e-mail: um IP que varre e-mails para no limite dele sem gastar o dos alvos
    Route(
        "/api/auth/password/forgot",
        "auth",
        "/auth/password/forgot",
        public=True,
        rate_limits=(FORGOT_IP_LIMIT, FORGOT_EMAIL_LIMIT),
    ),
    Route(
        "/api/auth/password/reset",
        "auth",
        "/auth/password/reset",
        public=True,
        rate_limits=(RESET_LIMIT,),
    ),
    Route("/api/auth/logout", "auth", "/auth/logout", public=False),
    # Troca entre a conta pessoal e uma organização (RF24, #105)
    Route("/api/auth/context", "auth", "/auth/context", public=False, rate_limits=(CONTEXT_LIMIT,)),
    Route("/api/me", "auth", "/me", public=False, methods=frozenset({"GET", "PATCH"})),
    Route("/api/me/password", "auth", "/me/password", public=False),
    # Inscrições na OAB do próprio advogado (#64): lista e acrescenta (pendente até o operador)
    Route(
        "/api/me/oab-registrations",
        "auth",
        "/me/oab-registrations",
        public=False,
        methods=frozenset({"GET", "POST"}),
    ),
    # Sessão aberta sem MFA (MFA_ENFORCED=false): a web obriga a configurar (#20)
    Route(
        "/api/me/mfa/totp/setup",
        "auth",
        "/me/mfa/totp/setup",
        public=False,
        rate_limits=(MFA_LIMIT,),
    ),
    Route(
        "/api/me/mfa/totp/confirm",
        "auth",
        "/me/mfa/totp/confirm",
        public=False,
        rate_limits=(MFA_LIMIT,),
    ),
    # Organizações e membros (RF23, #106). O prefixo repassa qualquer sufixo ao auth: toda rota
    # nova sob /organizations lá já nasce exposta aqui
    Route(
        "/api/organizations",
        "auth",
        "/organizations",
        public=False,
        methods=frozenset({"GET"}),
        prefix=True,
    ),
    Route(
        "/api/organizations",
        "auth",
        "/organizations",
        public=False,
        methods=frozenset({"POST", "PATCH", "DELETE"}),
        prefix=True,
        rate_limits=(ORGANIZATION_LIMIT,),
    ),
    # Pagamento (REQ05): catálogo público; pedidos e carteira só com JWT
    Route("/api/packages", "payment", "/packages", public=True, methods=frozenset({"GET"})),
    # POST /api/orders cria; /api/orders/{id} (GET) e /{id}/simulate-payment (POST) via prefixo
    Route(
        "/api/orders",
        "payment",
        "/orders",
        public=False,
        methods=frozenset({"GET", "POST"}),
        prefix=True,
        rate_limits=(ORDER_LIMIT,),
        extra_request_headers=frozenset({"idempotency-key"}),
    ),
    # O gateway só repassa os headers de assinatura do Mercado Pago e a query (`data.id`);
    # quem valida é o payment, que não aceita este caminho sem a assinatura
    Route(
        "/api/webhooks/payments/mercadopago",
        "payment",
        "/webhooks/payments/mercadopago",
        public=True,
        rate_limits=(WEBHOOK_LIMIT,),
        extra_request_headers=frozenset({"x-signature"}),
        # O gateway troca o x-request-id pelo próprio; o do Mercado Pago entra no manifesto
        # assinado e segue com outro nome
        renamed_request_headers=(("x-request-id", "x-provider-request-id"),),
    ),
    Route(
        "/api/captures/interactive",
        "capture",
        "/captures/interactive",
        public=False,
        rate_limits=(CAPTURE_LIMIT,),
        extra_request_headers=frozenset({"idempotency-key"}),
        read_timeout=150.0,
    ),
    # Capturas (#29): POST cria (com Idempotency-Key), GET lista; /{id} e /prices pelo prefixo
    Route(
        "/api/captures",
        "capture",
        "/captures",
        public=False,
        methods=frozenset({"GET", "POST"}),
        prefix=True,
        rate_limits=(CAPTURE_LIMIT,),
        extra_request_headers=frozenset({"idempotency-key"}),
    ),
    # Provas (#28): só as do dono, que o storage filtra pelo X-User-Id; /{id}, /download,
    # /package e /audit pelo prefixo
    Route(
        "/api/evidences",
        "storage",
        "/evidences",
        public=False,
        methods=frozenset({"GET"}),
        prefix=True,
    ),
    # Pública: responde só se o hash foi registrado, quando e de que tipo
    Route("/api/verify", "storage", "/verify", public=True, rate_limits=(VERIFY_LIMIT,)),
    # Histórico do próprio usuário (RF20, #34); o monitoring filtra pelo X-User-Id
    Route("/api/audit/me", "monitoring", "/audit/me", public=False, methods=frozenset({"GET"})),
    # Trilha da organização ativa (RF20, #110): o monitoring exige members:manage (admin) e usa o
    # tenant injetado pelo gateway, nunca um da query
    Route(
        "/api/audit/tenant",
        "monitoring",
        "/audit/tenant",
        public=False,
        methods=frozenset({"GET"}),
    ),
    Route(
        "/api/credits",
        "payment",
        "/credits",
        public=False,
        methods=frozenset({"GET"}),
        prefix=True,
    ),
)
