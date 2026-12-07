"""Estratégias de captura (OCP): um tipo novo é uma classe nova registrada aqui

A captura de tela (#30) é a `ScreenshotStrategy`; a gravação de vídeo (#31) entra como
`VideoStrategy`. Sem estratégia para um tipo, o job falha com `capture_type_unavailable` e
os créditos voltam.
"""

from capture_service.ports import StrategyRegistry
from capture_service.strategies.screenshot import BrowserProvider, ScreenshotStrategy


def build_registry(browsers: BrowserProvider, *, egress_ip: str | None) -> StrategyRegistry:
    registry = StrategyRegistry()
    registry.register(ScreenshotStrategy(browsers, egress_ip=egress_ip))
    return registry
