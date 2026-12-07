"""Ações da trilha em linguagem amigável para o histórico do próprio usuário (RF20, #34)"""

from typing import Final

# (sucesso, falha); o produtor manda a ação e o outcome, a web só mostra o texto
LABELS: Final[dict[str, tuple[str, str]]] = {
    "auth.user.registered": ("Conta criada", "Cadastro não concluído"),
    "auth.email.verified": ("E-mail confirmado", "Confirmação de e-mail recusada"),
    "auth.email.verification_failed": ("Código de e-mail incorreto", "Código de e-mail incorreto"),
    "auth.email.verification_resent": ("Novo código de confirmação enviado", "Reenvio recusado"),
    "auth.session.login_succeeded": ("Entrou na conta", "Entrada recusada"),
    "auth.session.login_failed": ("Tentativa de entrada", "Tentativa de entrada recusada"),
    "auth.session.logout": ("Saiu da conta", "Saída recusada"),
    "auth.session.refresh_reuse_detected": (
        "Sessões encerradas por segurança",
        "Sessões encerradas por segurança",
    ),
    "auth.profile.updated": ("Perfil atualizado", "Atualização do perfil recusada"),
    "auth.password.changed": ("Senha alterada", "Troca de senha recusada"),
    "auth.password.reset_requested": ("Redefinição de senha pedida", "Redefinição de senha pedida"),
    "auth.password.reset_completed": ("Senha redefinida", "Redefinição de senha recusada"),
    "auth.password.reset_failed": ("Link de redefinição recusado", "Link de redefinição recusado"),
    "auth.mfa.enabled": ("Verificação em duas etapas ativada", "Ativação do MFA recusada"),
    "auth.mfa.succeeded": ("Segundo fator confirmado", "Segundo fator recusado"),
    "auth.mfa.failed": ("Código do segundo fator incorreto", "Código do segundo fator incorreto"),
    "auth.mfa.email_code_sent": ("Código de acesso enviado por e-mail", "Envio de código recusado"),
    "auth.mfa.recovery_code_used": (
        "Código de recuperação usado",
        "Código de recuperação recusado",
    ),
    "payment.order.created": ("Pedido de créditos criado", "Pedido de créditos recusado"),
    "payment.order.paid": ("Pagamento confirmado", "Pagamento não confirmado"),
    "payment.order.expired": ("Pedido expirado", "Pedido expirado"),
    "payment.order.failed": ("Pedido não concluído", "Pedido não concluído"),
    "payment.credits.credited": ("Créditos adicionados", "Créditos não adicionados"),
    "payment.credits.debited": ("Créditos usados", "Créditos insuficientes"),
    "payment.credits.refunded": ("Créditos devolvidos", "Devolução de créditos recusada"),
    "storage.evidence.stored": ("Prova armazenada", "Prova recusada na verificação do hash"),
    "storage.evidence.viewed": ("Prova consultada", "Consulta da prova recusada"),
    "storage.evidence.downloaded": ("Prova baixada", "Download da prova recusado"),
    "capture.capture.requested": ("Captura solicitada", "Captura não solicitada"),
    "capture.capture.started": ("Captura iniciada", "Captura não iniciada"),
    "capture.capture.completed": ("Captura concluída", "Captura não concluída"),
    "capture.capture.failed": ("Captura falhou", "Captura falhou e os créditos voltaram"),
}


def label_for(action: str, outcome: str) -> str:
    success, failure = LABELS.get(action, ("Atividade registrada", "Atividade recusada"))
    return success if outcome == "success" else failure
