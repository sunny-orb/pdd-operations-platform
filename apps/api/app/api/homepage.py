"""运营中心专用的准备状态与既有发布响应。"""

import json

from app.modules.product_board.repository import BoardError


def observe_homepage(request, domain, version, *, required):
    """先由域快照核验输入；生产首页在真正准备期间只取轻量状态。"""
    state = request.app.state
    status = state.homepage_preparations[domain].observe(version)
    if required and state.homepage_preparation_enabled and status not in ("ready", "uncached"):
        code = "HOMEPAGE_PREPARING" if status == "preparing" else status
        raise BoardError(code, 503)


def cached_response(request, version, payload):
    return dict(
        data=json.loads(payload),
        meta=dict(data_version=version, request_id=request.state.request_id),
    )
