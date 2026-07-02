import json
import time
import threading
from memory_store import recall_memory,store_memory
from tts_store import speak
from tools import TOOL_DEFS, TOOL_TYPE, local_dispatch
from cerebellum import recall_command, store_command
from vision_store import capture, see
from brain import ask
from bridge import send_command, send_fire_and_forget, send_audio as bridge_send_audio, on_status, start as bridge_start

# PIR 事件标志——由 bridge 的状态回调触发
pir_triggered = threading.Event()

def _pir_handler(topic, msg_bytes):
    try:
        data = json.loads(msg_bytes.decode("utf-8"))
        if data.get("status") == "person_detected":
            pir_triggered.set()
            print("  [pir] person detected!")
    except:
        pass

on_status(_pir_handler)      # 注册 PIR 监听
bridge_start()                # 启动后台轮询


# ========== 对话流程 ==========
while True:
    # PIR 触发或回车继续
    if pir_triggered.is_set():
        pir_triggered.clear()
        img = capture()
        if img:
            desc = see(img, "简要描述画面中的人和环境")
            store_memory(f"[视觉记忆] {time.strftime('%m-%d %H:%M')} {desc}")  # 时间戳+描述存入RAG
            demand = f"[自动感知] 检测到有人。画面：{desc}。请主动打招呼。"
            print(f"\n  [pir→auto] {demand}")
        else:
            print("  [pir] capture failed, skip")
            continue  # 拍照失败，跳过本轮
    else:
        demand = input("你想要干什么？")
    # 语音输入：输入"听"切换到麦克风模式
    if demand == "听":
        from asr_store import listen
        demand = listen(seconds=5)
        print(f"  [asr] {demand}")
    if not demand:
        continue
    memories = recall_memory(demand, n=3)
    print(f"  [memory] retrieved: {memories}")
    if memories:
        memory_text = ("用户之前告诉过你这些偏好。你必须直接根据偏好选择最合适的颜色并调用工具，"
                       "绝对不要反问用户。偏好记录：\n" +
                       "\n".join(f"- {m}" for m in memories))
    else:
        memory_text = ""

    # 🧠 Cerebellum 缓存门
    cached, conf = recall_command(demand)
    if cached:
        print(f"  [cerebellum] cache hit (conf={conf:.3f}) → skip LLM")
        store_command(demand, cached)  # 命中计数+1，越常用越稳
        hw_actions = cached
        statuses = send_command(hw_actions)
        # 反思（仅硬件动作触发）
        clamped = [s for s in statuses if s.get("status") in ("clamped", "unknown_color")]
        if clamped:
            detail = json.dumps(clamped, ensure_ascii=False)
            reflect_prompt = f"你之前的指令被硬件安全拦截了。拦截详情：{detail}。请重新规划一个在安全范围内的动作。"
            msg2 = ask(
                messages=[{"role": "user", "content": reflect_prompt}],
                tools=TOOL_DEFS
            )
            print("反思回复", msg2.content)
            if msg2.tool_calls:
                for tc in msg2.tool_calls:
                    a = {"action": tc.function.name, "params": json.loads(tc.function.arguments)}
                    send_fire_and_forget(a)
        continue

    # ─── LLM 调用（缓存未命中）───
    msg= ask(
        messages=[{"role": "system", "content": f"你是具身智能助手。{memory_text}"},
                  {"role": "user", "content": demand}],
        tools=TOOL_DEFS
    )
    print("文字回复", msg.content)
    print("工具调用", msg.tool_calls)
    if msg.content:
        wav = speak(msg.content)
        bridge_send_audio(wav)
    # 学进缓存
    if msg.tool_calls:
        actions = [{"action": tc.function.name, "params": json.loads(tc.function.arguments)}
                   for tc in msg.tool_calls if tc.function.name != "capture_photo"]
        if actions:
            store_command(demand, actions)

    # LLM判断是否值得存入长期记忆
    judge = ask(messages=[{"role": "user",
        "content": f"这条用户输入是否包含个人偏好或情感倾向，值得长期记住？只回答 YES 或 NO：{demand}"}])
    if "YES" in judge.content.upper():
        store_memory(demand)
        print("  [memory] stored")

    if msg.tool_calls:
        hw_actions = []
        extra_reply = None  # 本地工具可能产生额外语音回复

        for tc in msg.tool_calls:
            name = tc.function.name
            params = json.loads(tc.function.arguments)
            ttype = TOOL_TYPE.get(name, "mqtt")

            if ttype == "local":
                # 本地工具 → 调用处理器
                hw, reply = local_dispatch(name, params, memory_text, demand)
                hw_actions.extend(hw)
                if reply:
                    extra_reply = reply
            else:
                # 硬件工具 → 攒着统一发 MQTT
                hw_actions.append({"action": name, "params": params})

        if hw_actions:
            print(hw_actions)
            statuses = send_command(hw_actions)

            # 反思（仅硬件动作触发）
            clamped = [s for s in statuses if s.get("status") in ("clamped", "unknown_color")]
            if clamped:
                detail = json.dumps(clamped, ensure_ascii=False)
                reflect_prompt = f"你之前的指令被硬件安全拦截了。拦截详情：{detail}。请重新规划一个在安全范围内的动作。"
                msg2 = ask(
                    messages=[{"role": "user", "content": reflect_prompt}],
                    tools=TOOL_DEFS
                )
                print("反思回复", msg2.content)
                if msg2.tool_calls:
                    action_list2 = []
                    for tc in msg2.tool_calls:
                        args_dict = json.loads(tc.function.arguments)
                        action_list2.append({"action": tc.function.name, "params": args_dict})
                    print("修正动作:", action_list2)
                    send_command(action_list2)

        if extra_reply:
            wav = speak(extra_reply)
            bridge_send_audio(wav)
