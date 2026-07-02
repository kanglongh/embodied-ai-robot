"""
config.py — 统一配置加载

从 .env 环境变量读取 API keys 和其他配置项。
首次使用请：cp .env.example .env，然后在 .env 里填入你的 API keys。
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# 加载项目根目录下的 .env 文件
_env_path = Path(__file__).parent / ".env"
load_dotenv(_env_path)


# ========== API Keys ==========
ZHIPU_API_KEY = os.getenv("ZHIPU_API_KEY")
MIMO_API_KEY = os.getenv("MIMO_API_KEY")


# ========== 启动时校验 ==========
def _check_required(name, value):
    if not value:
        raise RuntimeError(
            f"{name} 未配置。请复制 .env.example 为 .env，"
            f"并在其中填入你的 API key。"
        )

_check_required("ZHIPU_API_KEY", ZHIPU_API_KEY)
_check_required("MIMO_API_KEY", MIMO_API_KEY)
