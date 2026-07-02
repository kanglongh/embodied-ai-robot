# Embodied AI Robot

一台桌面陪伴机器人。能听我说话、看我一眼、对我讲话、按我说的动。

云端 LLM 负责思考，PC 端 Python 负责路由，ESP32 负责真实世界的执行。MQTT 把三层串起来。

---

## 起因

看到 2024 年的 SayCan 和 2025 年的 SafeVLA，都在讨论 "LLM 如何驱动机器人"，但绝大多数论文的验证是仿真环境。我想知道，如果放到真实硬件上，会发生什么。

于是买了一块 ESP32、一个 SG90 舵机、一圈 WS2812 灯环，从 "让 LLM 说一句话就让 LED 亮红" 开始，一步步补齐语音、视觉、记忆、安全。V1 用了 3 天，做到 V4.5 大概花了 10 周。

现在这台机器人真的能听我说话、拍我一张、对我讲话、按我说的动。它不智能到能替我写代码，但它足够 "活" —— 足够让我相信 AI 落地物理世界的技术栈已经准备好了，缺的只是有人把它做出来。

---

## 它现在能做什么

- 你说 "开红灯"，LED 亮红。指令用得多了会被写进本地缓存，之后不再调 LLM。
- 你说 "舵机转 360 度"，ESP32 硬件层拦截，回传 `clamped` 状态，PC 端触发反思让 LLM 自己改成 180 度。
- 你告诉它 "我不喜欢冷色调"，下次你说 "开个灯" 时它主动避开蓝光。
- 走近人体红外传感器，它会自动拍一张，让视觉大模型描述你，然后主动打招呼。
- 说 "听"，它启动麦克风录音，转文字，交给 LLM 决策，再合成语音回答你。

---

## 架构

```mermaid
%%{init: {'theme':'neutral'}}%%
flowchart TB
    subgraph Cloud["Cloud Layer — 认知与生成"]
        direction LR
        LLM["GLM-4.5-air<br/>意图理解 + 反思"]
        VLM["GLM-4.6V<br/>视觉问答"]
        TTS["MiMo TTS<br/>语音合成"]
        ASR["MiMo ASR<br/>语音识别"]
    end

    subgraph PC["PC Layer — 决策路由 + 记忆缓存"]
        direction TB
        MEM["memory_store<br/>长期记忆 (ChromaDB)"]
        CACHE["cerebellum<br/>指令缓存 (ChromaDB)"]
        TOOLS["tools.py<br/>Function Calling 工具注册表"]
        MAIN["LLM.py<br/>主循环: memory → cache → LLM → tools"]
        BRIDGE["bridge.py<br/>MQTT 消息总线"]
        MEM --> MAIN
        CACHE --> MAIN
        TOOLS --> MAIN
        MAIN --> BRIDGE
    end

    subgraph ESP32["ESP32 Layer — 执行 + 感知 + 安全"]
        direction LR
        GUARD["guard_connection"] --> VALIDATE["validate"] --> DISPATCH["dispatch"] --> FLUSH["flush_status"]
        HW["LED · Servo · PIR · I2S Audio"]
        DISPATCH --> HW
    end

    Cloud -.->|MQTT| PC
    PC -.->|MQTT| ESP32
```

完整设计说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## 技术演进

项目从一个最简单的原型起步，每加一个能力都是因为发现了一个具体问题。

**1. 打通全链路（最初的原型）**

自然语言 → LLM 意图理解 → Function Calling → JSON 解析 → MQTT 下发 → ESP32 执行 → 状态回传。这一步只是验证 "这条链能不能通"。

**2. 加安全层（发现 LLM 会说 360 度之后）**

把参数越界拦截下沉到 ESP32 硬件层，PC 端不再信任 LLM 输出。ESP32 拦截时回传 `clamped`，PC 端构造反思 Prompt 让 LLM 自省。这一步验证了 "LLM 可以胡说，但硬件绝不执行"。

**3. 加记忆层（对话没有连续性时）**

用 ChromaDB + 智谱 embedding-3 做 RAG。用户偏好写入向量库，每轮对话前检索 Top-3 记忆注入 System Prompt。这一步让 "我不喜欢冷色调" 变成一条能被复用的知识。

**4. 加语音（想让它能说话时）**

MiMo TTS 合成语音 → PC 分块 → MQTT 传输 → ESP32 I2S 流式播放。后来又加了 MiMo ASR，让 "输入" 也变成语音。

**5. 加视觉和主动感知（想让它能看到人时）**

OpenCV 抓帧 + GLM-4.6V 视觉问答。HC-SR501 人体红外做边缘触发。PIR 触发 → 拍照 → VLM 描述 → 存记忆 → 主动打招呼。这一步是第一次 "机器人先开口"。

**6. 架构收敛（模块散乱之后）**

之前 LLM/VLM/TTS/ASR 的调用散落在各文件里，改一个模型要动 5 处。把它们统一到 `brain.py`。MQTT 通信封装到 `bridge.py`。学习型缓存拆到 `cerebellum.py`。加新硬件只改 `robot_config.json`，不动主循环。

---

## 我在这个过程里学到的

- **LLM 加物理世界，第一个问题不是"它够不够聪明"，是"它输出的错误如何被硬件挡住"。** 反思闭环比 Prompt 工程重要。
- **ChromaDB 缓存不是为了省钱，是为了让高频指令的响应变成毫秒级。** 用户说 "开红灯" 时的等待感是真实的。
- **MQTT 比 ROS2 轻太多，但你要自己实现持久订阅、消息去重、状态回执。** 一切"框架帮你做的事"都要你自己写一遍。
- **MicroPython 的 GC 会让音频播放卡顿。** 这是我决定往 C++/FreeRTOS 迁移的原因。

---

## 技术栈

| 层级 | 组件 |
|------|------|
| 大脑 | GLM-4.5-air, GLM-4.6V, MiMo v2.5 (TTS/ASR), 智谱 embedding-3 |
| 小脑 | Python 3.10+, paho-mqtt, OpenCV, pyaudio, ChromaDB |
| 躯干 | ESP32-WROOM/S3, MicroPython, umqtt, WS2812, SG90, MAX98357A, HC-SR501 |
| 通信 | MQTT (QoS 1), JSON, WAV Streaming |

---

## 项目结构

```
embodied-ai-robot/
├── pc_side/                 # PC 端（Python 小脑层）
│   ├── LLM.py               # 主循环
│   ├── brain.py             # 统一 LLM/VLM/TTS/ASR 调用入口
│   ├── bridge.py            # MQTT 消息总线
│   ├── cerebellum.py        # 学习型指令缓存
│   ├── memory_store.py      # 长期记忆 (RAG)
│   ├── tools.py             # Function Calling 工具注册表
│   ├── vision_store.py      # OpenCV + VLM
│   ├── tts_store.py         # MiMo TTS
│   ├── asr_store.py         # MiMo ASR
│   ├── config.py            # 配置加载
│   └── .env.example         # 配置模板
├── esp32_side/              # ESP32 端（MicroPython 躯干层）
│   ├── main.py              # 固件主程序
│   └── robot_config.json    # 硬件参数
├── docs/
│   └── ARCHITECTURE.md      # 完整架构文档
├── requirements.txt
├── LICENSE
└── README.md
```

---

## 快速开始

需要准备的东西：

- Python 3.10+
- ESP32 开发板一块（推荐 ESP32-S3-N16R8）
- 一圈 WS2812（GPIO 14）、一个 SG90 舵机（GPIO 16）、一个 HC-SR501 PIR（GPIO 17）、一个 MAX98357A I2S 功放（GPIO 22/25/26）
- [智谱 AI](https://open.bigmodel.cn/) 和 [MiMo](https://api.xiaomimimo.com/) 的 API Key
- 一个 MQTT Broker（可以用公网的，也可以自建 Mosquitto）

跑起来：

```bash
git clone https://github.com/kanglongh/embodied-ai-robot.git
cd embodied-ai-robot/pc_side

pip install -r ../requirements.txt
cp .env.example .env
# 编辑 .env，填 ZHIPU_API_KEY 和 MIMO_API_KEY
```

ESP32 端用 Thonny 或 ampy 把 `esp32_side/main.py` 和 `robot_config.json` 上传到板子，改一下 `robot_config.json` 里的 WiFi 和 MQTT broker 地址。

然后：

```bash
python LLM.py
```

看到 `bridge started` 就是消息总线通了。

---

## 下一步计划

正在做的：

- ESP32 换到 S3，用 FreeRTOS 双核隔离。Core 0 跑 WiFi/MQTT，Core 1 跑 PWM/传感器。看门狗 500ms 超时触发舵机回中。目标：拔网线也能安全降级。
- LLM 输出流式截断。用 `ijson` 增量解析，首个 action 字段凑齐立刻下发。目标：长指令响应从 5 秒压到 0.5 秒。
- 视频帧环形缓冲区。`time.monotonic()` + `deque`，VAD 检测语毕时回溯提取历史帧。目标：多模态对齐时不再"你说话的时候我拍的图已经晚了半秒"。

想做的（可能会做）：

- 摄像头云台，PIR 触发转头看人。
- 3-DOF 微型机械臂加夹爪。

---

## License

[MIT](LICENSE)

---

作者：康龙辉 · 燕山大学机械工程学院 · 2027 届硕士

有问题欢迎提 Issue，或者给我发邮件（见 GitHub Profile）。
