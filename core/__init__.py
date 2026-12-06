"""한마음ON 업무 모듈 묶음.

reload_if_changed(): 배포 환경에서 코드를 push 한 뒤 페이지 파일만 새로 읽히고 이미 불러온 core 모듈은 옛것으로
남는 경우가 있다(예: 새 페이지가 옛 core.db 에 없는 함수를 불러 "처리하지 못했습니다"가 뜸, 2026-12-06).
app.py 가 매 실행 처음에 이 함수를 불러, core 파일이 불러온 뒤에 바뀌었으면 core 모듈 전체를 의존 순서대로
다시 불러온다. 바뀐 것이 없으면 파일 수정 시각만 확인하고 끝난다.
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
import time
from collections.abc import Callable

# 다른 core 모듈을 불러 쓰는 모듈은 뒤에 (config·apis → db → ui → employees 등)
RELOAD_ORDER = ("core.config", "core.apis", "core.audit", "core.rules", "core.db", "core.ui", "core.service",
                "core.certificates", "core.safety", "core.community", "core.employees", "core.roles", "core.trainings", "core.auth")

_STARTED = time.time()                 # core 패키지를 처음 불러온 시각 (하위 모듈은 이보다 뒤에 불러옴)
_LOADED: dict[str, float] = {}         # 다시 불러온 모듈의 시각


def changed_modules(getmtime: Callable[[str], float] = os.path.getmtime) -> list[str]:
    """불러온 뒤 파일이 바뀐 core 모듈 이름."""
    out = []
    for name in RELOAD_ORDER:
        mod = sys.modules.get(name)
        path = getattr(mod, "__file__", None)
        if not path:
            continue
        try:
            mtime = getmtime(path)
        except OSError:
            continue
        if mtime > _LOADED.get(name, _STARTED):
            out.append(name)
    return out


def reload_if_changed(reload: Callable = importlib.reload,
                      getmtime: Callable[[str], float] = os.path.getmtime) -> list[str]:
    """바뀐 core 파일이 있으면 불러온 core 모듈 전체를 의존 순서대로 다시 불러오고, 바뀐 모듈 이름을 돌려준다."""
    changed = changed_modules(getmtime)
    if not changed:
        return []
    now = time.time()
    for name in RELOAD_ORDER:
        mod = sys.modules.get(name)
        if mod is not None:
            reload(mod)
            _LOADED[name] = now
    logging.getLogger("hanmaum").warning("core 모듈 다시 불러옴: %s", ", ".join(changed))
    return changed
