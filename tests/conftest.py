# -*- coding: utf-8 -*-
"""仓库根测试夹具：把 backend 注入导入路径（Docker 内由 PYTHONPATH 承担）。"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
