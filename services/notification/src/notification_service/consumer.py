"""Consumo do stream de e-mails (ADR-031): o mesmo caso de uso do `POST /internal/notifications`"""

from typing import Any, Final

from pydantic import ValidationError

from notification_service.domain import InvalidTemplateDataError, UnknownTemplateError
from notification_service.ports import DeliveryTask
from notification_service.use_cases.send_notification import SendNotification
from veriditi_common.notifications import NotificationRequest
from veriditi_common.outbox import NOTIFICATION_STREAM
from veriditi_common.streams import Handler, PoisonMessageError, StreamConsumer

GROUP: Final = "notification"


class InlineScheduler:
    """Guarda a entrega para o handler esperá-la: o `XACK` só vem depois do e-mail tentado"""

    def __init__(self) -> None:
        self.tasks: list[DeliveryTask] = []

    def schedule(self, task: DeliveryTask) -> None:
        self.tasks.append(task)


def notification_handler(build: Any) -> Handler:
    """`build(scheduler)` devolve o `SendNotification` ligado a esse agendador"""

    async def handle(payload: str) -> None:
        try:
            request = NotificationRequest.model_validate_json(payload)
        except ValidationError:
            # Sem o erro: o payload tem o e-mail e o `data` (códigos, links)
            raise PoisonMessageError("pedido de e-mail inválido") from None
        scheduler = InlineScheduler()
        use_case: SendNotification = build(scheduler)
        try:
            await use_case.execute(request)
        except (UnknownTemplateError, InvalidTemplateDataError) as exc:
            raise PoisonMessageError(type(exc).__name__) from None
        for task in scheduler.tasks:
            await task()

    return handle


def build_notification_consumer(
    redis: object, build: Any, *, consumer: str, **options: int
) -> StreamConsumer:
    return StreamConsumer(
        redis,
        stream=NOTIFICATION_STREAM,
        group=GROUP,
        consumer=consumer,
        handler=notification_handler(build),
        **options,
    )
