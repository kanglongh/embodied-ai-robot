# Embodied AI Robot

一台桌面陪伴机器人。能听我说话、看我一眼、对我讲话、按我说的动。

> **现状声明（2026-08）**
> 项目本体已演进到 **V4.8**：多模态大脑全本地运行（llama.cpp + Qwen3-VL-4B + CosyVoice3 + Paraformer）、自研"顺风耳"个性化语音提取、意图层架构、ESP32-S3 双核 FreeRTOS。
> **本仓库保留的是 V1.x 云端版的完整可运行快照**；最新迭代**尚未定版开源**——组件最优不代表系统最优，组件之间的配合还需要打磨，定版后会分模块放出。语音信号处理子系统（SFE 训练管线）暂不开源。

---

## V1.x 快照 → 当前（V4.8）的核心变化

| 方向 | 本仓库快照 | 当前 |
|------|------|------|
| 大脑 | 云端 GLM-4.5-air / GLM-4.6V / MiMo TTS+ASR | **全本地**：llama.cpp + Qwen3-VL-4B（VLM）+ CosyVoice3（TTS）+ Paraformer（ASR），12GB 消费级显卡 11.2/12.2GB 常驻，云端仅兜底 |
| 固件 | MicroPython 单循环 | **ESP32-S3 双核 FreeRTOS**：Core0 网络/传感，Core1 执行/音频，4 任务隔离 + 看门狗 500ms 安全降级 |
| 语音前端 | 云 ASR 直收 | 自研**"顺风耳"个性化语音提取**（TseNet 声纹条件 + 联合 ASR 训练，v01–v05）：48/48 转写、陌生人 10/10 全拒、中文旁人误触发 0/6→6/6；强噪声 / 双讲失败案例如实归档 |
| 工具执行 | Function Calling 注册表 + 流式 JSON 截断 | **意图层**（关键词规则 + 小脑缓存）解耦角色 LLM 与工具执行，规则单测 15/15 |
| 说话判定 | 依赖 ASR | **语音路由键 = 能否看见嘴**（YuNet 人脸 + FaceMesh 嘴部状态 + PIR），视觉判据替代回声消除 |

项目整体规模：PC 端 Python 2.8 万+ 行 + ESP32-S3 固件 C/C++ 约 4000 行（含未开源部分）。

---

## 起因

看到 2024 年的 SayCan 和 2025 年的 SafeVLA，都在讨论 "LLM 如何驱动机器人"，但绝大多数论文的验证是仿真环境。我想知道，如果放到真实硬件上，会发生什么。

于是买了一块 ESP32、一个 SG90 舵机、一圈 WS2812 灯环，从 "让 LLM 说一句话就让 LED 亮红" 开始，一步步补齐语音、视觉、记忆、安全。V1 用了 3 天，做到 V4.5 大概花了 10 周。

现在这台机器人真的能听我说话、拍我一张、对我讲话、按我说的动。它不智能到能替我写代码，但它足够 "活" —— 足够让我相信 AI 落地物理世界的技术栈已经准备好了，缺的只是有人把它做出来。

---

## 它现在能做什么（V1.x 快照）

- 你说 "开红灯"，LED 亮红。指令用得多了会被写进本地缓存，之后不再调 LLM。
- 你说 "舵机转 360 度"，ESP32 硬件层拦截，回传 `clamped` 状态，PC 端触发反思让 LLM 自己改成 180 度。
- 你告诉它 "我不喜欢冷色调"，下次你说 "开个灯" 时它主动避开蓝光。
- 走近人体红外传感器，它会自动拍一张，让视觉大模型描述你，然后主动打招呼。
- 说 "听"，它启动麦克风录音，转文字，交给 LLM 决策，再合成语音回答你。

---

## 架构（V1.x 快照）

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

**7. 双核迁移（MicroPython 的 GC 让音频卡顿之后，V4.7–V4.8）**

ESP32 换到 S3，FreeRTOS 双核隔离：Core0 跑 WiFi/MQTT/传感，Core1 跑执行与音频，FreeRTOS Queue 通信，看门狗 500ms 超时触发舵机回中——拔网线也能安全降级。

**8. 音频链路重构（回声与打断问题）**

MQTT 传音频换 WebSocket 中继；前端引入半双工契约（嘴不可见且正在播放时关麦）；以 "能否看见嘴" 为语音路由键——用视觉判据替代回声消除判定 "谁在说话"。

**9. 本地化 + 意图层 + 顺风耳（隐私、延迟与误触发）**

llama.cpp + Qwen3-VL-4B + CosyVoice3 + Paraformer 全本地常驻；工具执行从 LLM Function Calling 迁移到意图层（规则 + 小脑缓存），角色 LLM 只负责对话；自研 "顺风耳" SFE 个性化语音提取（TseNet 声纹条件 + 联合 ASR）替代云 ASR 直收。

---

## 我在这个过程里学到的

- **LLM 加物理世界，第一个问题不是"它够不够聪明"，是"它输出的错误如何被硬件挡住"。** 反思闭环比 Prompt 工程重要。
- **ChromaDB 缓存不是为了省钱，是为了让高频指令的响应变成毫秒级。** 用户说 "开红灯" 时的等待感是真实的。
- **MQTT 比 ROS2 轻太多，但你要自己实现持久订阅、消息去重、状态回执。** 一切"框架帮你做的事"都要你自己写一遍。
- **MicroPython 的 GC 会让音频播放卡顿。** 这是我决定往 C++/FreeRTOS 迁移的原因。
- **组件最优 ≠ 系统最优。** 每次单点指标提升都可能破坏整体时序——把大模型、语音、视觉、固件四条线拼成一个稳定的系统，才是主要工作量。

---

## 技术栈

V1.x 快照（本仓库可运行）：

| 层级 | 组件 |
|------|------|
| 大脑 | GLM-4.5-air, GLM-4.6V, MiMo v2.5 (TTS/ASR), 智谱 embedding-3 |
| 小脑 | Python 3.10+, paho-mqtt, OpenCV, pyaudio, ChromaDB |
| 躯干 | ESP32-WROOM/S3, MicroPython, umqtt, WS2812, SG90, MAX98357A, HC-SR501 |
| 通信 | MQTT (QoS 1), JSON, WAV Streaming |

当前（V4.8，部分开源）：

| 层级 | 组件 |
|------|------|
| 大脑 | llama.cpp + Qwen3-VL-4B（本地 VLM）· CosyVoice3（TTS）· Paraformer（ASR）· 云端 GLM / MiMo 兜底 |
| 语音前端 | 自研 SFE（TseNet 声纹条件 + 联合 ASR）· VAD · 底噪门控 · 语音路由键 |
| 小脑 | Python · MQTT · WebSocket · ChromaDB · 意图层 · 后端自愈链 |
| 躯干 | ESP32-S3 · FreeRTOS 双核 4 任务 · 看门狗 500ms · 参数级安全校验 |

---

## 项目结构（V1.x 快照）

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

## 快速开始（V1.x 快照）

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

## 当前推进

- 强噪声（-10dB）与双讲场景下的说话人拒绝率打磨
- 系统级联调稳定性（各组件配合与时序）
- 视觉与语音的时间戳对齐

---

## License

[MIT](LICENSE)

---

作者：康龙辉 · 燕山大学机械工程学院 · 2027 届硕士

有问题欢迎提 Issue，或者给我发邮件（见 GitHub Profile）。
