"""
工具注册表。加新工具只需加 3 个地方：
  ① TOOL_DEFS  — FC schema
  ② TOOL_TYPE   — "mqtt" 或 "local"
  ③ 本地工具写 handler，在 local_dispatch 里挂载
"""
import json
from brain import ask

TOOL_DEFS = [
    {
        "type": "function",
        "function": {
            "name": "turn_on_light",
            "description": "当用户提到灯光/颜色/亮度相关指令时必须调用此函数。即使用户不指定具体颜色，根据上下文或记忆自行选择最合适的颜色",
            "parameters": {
                "type": "object",
                "properties": {
                    "r": {"type": "integer", "description": "红色分量, 0-255"},
                    "g": {"type": "integer", "description": "绿色分量, 0-255"},
                    "b": {"type": "integer", "description": "蓝色分量, 0-255"},
                    "brightness": {"type": "integer", "description": "亮度百分比 0-100"}
                },
                "required": ["r", "g", "b"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "move_servo",
            "description": "当用户需要转动舵机到某个角度时调用此函数",
            "parameters": {
                "type": "object",
                "properties": {
                    "angle": {"type": "integer", "description": "角度 0-180"}
                },
                "required": ["angle"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "capture_photo",
            "description": "需要查看当前环境、用户状态或识别物体时调用此函数",
            "parameters": {"type": "object", "properties": {}, "required": []}
        }
    },
]

# "mqtt"=发到ESP32, "local"=PC本地处理
TOOL_TYPE = {
    "turn_on_light": "mqtt",
    "move_servo":    "mqtt",
    "capture_photo": "local",
}


def _handle_capture(params, memory_text, demand):
    """拍照→VLM→二次推理→返回硬件动作+语音文本"""
    from vision_store import capture, see
    img = capture()
    if not img:
        return [], None
    desc = see(img)
    print(f"  [vision] {desc}")

    msg = ask(
        messages=[
            {"role": "system", "content": "你是一个具身智能助手，控制灯光和舵机。你现在已经看到了当前环境的照片。"
             "你必须立即调用工具来响应用户的请求。不要给文字回复，直接调用工具。"
             f"{'用户偏好：' + chr(10).join(memory_text.split(chr(10))[1:]) if memory_text else ''}"},
            {"role": "user", "content": demand},
            {"role": "assistant", "content": f"我刚看了环境图片，观察到：{desc}"},
            {"role": "user", "content": "根据你看到的内容，立即调用工具执行动作。只调工具，不回复文字。"}
        ],
        tools=TOOL_DEFS
    )
    print(f"  [vision→action] {msg.content}")

    hw = []
    if msg.tool_calls:
        hw = [{"action": tc.function.name, "params": json.loads(tc.function.arguments)}
              for tc in msg.tool_calls if TOOL_TYPE.get(tc.function.name) == "mqtt"]
    return hw, msg.content


def local_dispatch(name, params, memory_text, demand):
    """本地工具分派——加新本地工具加一个 if 分支"""
    if name == "capture_photo":
        return _handle_capture(params, memory_text, demand)
    return [], None
