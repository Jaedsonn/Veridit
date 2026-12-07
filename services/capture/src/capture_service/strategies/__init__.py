"""Estratégias de captura (OCP): um tipo novo é uma classe nova registrada aqui

A captura de tela (#30) é a `ScreenshotStrategy` e a gravação de vídeo (#31), a
`VideoStrategy`; as duas dividem o mesmo Chromium. Sem estratégia para um tipo, o job
falha com `capture_type_unavailable` e os créditos voltam.
"""

from capture_service.ports import StrategyRegistry
from capture_service.strategies.browser import BrowserProvider
from capture_service.strategies.screenshot import ScreenshotStrategy
from capture_service.strategies.video import VideoStrategy


def build_registry(
    browsers: BrowserProvider, *, egress_ip: str | None, max_video_mb: int
) -> StrategyRegistry:
    registry = StrategyRegistry()
    registry.register(ScreenshotStrategy(browsers, egress_ip=egress_ip))
    registry.register(
        VideoStrategy(browsers, egress_ip=egress_ip, max_video_bytes=max_video_mb * 1024 * 1024)
    )
    return registry
