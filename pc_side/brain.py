"""
brain.py — 统一 LLM 调用入口。支持多模型 provider 切换。
"""
from openai import OpenAI
import config

# 模型注册表——加新模型只加一行
PROVIDERS = {
    "zhipu":  OpenAI(api_key=config.ZHIPU_API_KEY, base_url="https://open.bigmodel.cn/api/paas/v4/"),
    "mimo":   OpenAI(api_key=config.MIMO_API_KEY,  base_url="https://api.xiaomimimo.com/v1"),
    # 加新模型: "openai": OpenAI(api_key=config.OPENAI_API_KEY, base_url="https://api.openai.com/v1")
}

def ask(messages, tools=None, model="glm-4.5-air", provider="zhipu"):
    """统一 LLM 调用。provider 选模型厂，model 选具体模型"""
    client = PROVIDERS[provider]
    kwargs = {"model": model, "messages": messages}
    if tools:
        kwargs["tools"] = tools
    return client.chat.completions.create(**kwargs).choices[0].message
