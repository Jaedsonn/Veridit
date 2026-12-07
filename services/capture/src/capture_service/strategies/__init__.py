"""Estratégias de captura (OCP): um tipo novo é uma classe nova registrada aqui

A captura de tela (#30) e a gravação de vídeo (#31) entram como `ScreenshotStrategy` e
`VideoStrategy`. Sem estratégia para um tipo, o job falha com `capture_type_unavailable`
e os créditos voltam.
"""

from capture_service.ports import StrategyRegistry


def build_registry() -> StrategyRegistry:
    return StrategyRegistry()
