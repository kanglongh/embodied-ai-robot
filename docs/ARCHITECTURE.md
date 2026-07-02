# Architecture

这份文档说明项目的整体架构、每层的职责边界、数据如何在层间流动，以及关键设计决策的理由。

---

## 1. 三层架构

系统被切成三层，每层跑在不同的物理设备上，用 MQTT 串联：

```mermaid
%%{init: {'theme':'neutral'}}%%
flowchart TB
    subgraph Cloud["Cloud Layer — 认知与生成"]
        direction LR
        LLM["GLM-4.5-air<br/>意图理解 + 工具选择 + 反思"]
        VLM["GLM-4.6V<br/>视觉问答 VLM"]
        TTS["MiMo TTS V2.5<br/>语音合成"]
        ASR["MiMo ASR V2.5<br/>语音识别"]
    end

    subgraph PC["PC Layer — 决策路由 + 记忆缓存"]
        direction TB

        subgraph PCData["数据层"]
            direction LR
            MEM["memory_store<br/>长期记忆 (ChromaDB)"]
            CACHE["cerebellum<br/>指令缓存 (ChromaDB)"]
            TOOLS["tools.py<br/>工具注册表 (FC schema)"]
        end

        MAIN["LLM.py — 主循环编排<br/>memory → cache → LLM → tools → MQTT"]
        BRIDGE["bridge.py — MQTT 消息总线<br/>持久订阅 · 状态回执 · 音频分块"]

        PCData --> MAIN
        MAIN --> BRIDGE
    end

    subgraph ESP32["ESP32 Layer — 执行 + 感知 + 安全"]
        direction TB

        subgraph Hardware["硬件外设"]
            direction LR
            LED["NeoPixel LED"]
            SERVO["SG90 舵机"]
            PIR["HC-SR501 PIR"]
            I2S["MAX98357A I2S<br/>24kHz 单声道"]
        end

        FIRMWARE["main.py — 固件主循环<br/>guard_connection → validate → dispatch → flush_status"]

        Hardware --> FIRMWARE
    end

    Cloud -.->|"MQTT<br/>~30-100ms"| PC
    PC -.->|"MQTT<br/>~10-30ms"| ESP32
```

**关键事实**：

- 大脑和小脑之间走 MQTT（公网 Broker），延迟 ~30-100ms
- 小脑和躯干之间走 MQTT（同一 Broker），延迟 ~10-30ms
- ESP32 端目前是 MicroPython；C++/FreeRTOS 迁移在路线图里

---

## 2. 每层的职责

### 2.1 Cloud Layer — 只负责"想什么"

| 模型 | 职责 | 输入 | 输出 |
|------|------|------|------|
| GLM-4.5-air | 意图理解、工具选择、反思重规划 | 用户文本 + System Prompt（含记忆） | tool_calls / 文本回复 |
| GLM-4.6V | 视觉问答 | JPEG 图像 + 问题 | 文字描述 |
| MiMo TTS | 语音合成 | 文本 | WAV 二进制 |
| MiMo ASR | 语音识别 | 麦克风 PCM | 文本 |

**设计原则**：大脑层无状态。每次调用都是独立请求，所有状态（记忆、缓存）在小脑层维护。这意味着大脑可以替换成任意兼容 OpenAI API 的模型，不影响其他层。

### 2.2 PC Layer — 负责"怎么路由"

| 模块 | 职责 | 数据存储 |
|------|------|----------|
| `LLM.py` | 主循环编排：查记忆 → 查缓存 → 调 LLM → 执行工具 → 反思 | — |
| `memory_store.py` | 长期偏好 / 事实 / 视觉记忆 | `chroma_db/` |
| `cerebellum.py` | 高频指令缓存（学习型） | `chroma_cache/` |
| `tools.py` | Function Calling 工具定义 + 本地工具分派 | — |
| `bridge.py` | MQTT 消息总线：发送指令、接收状态、音频流分块 | — |
| `vision_store.py` | OpenCV 拍照 + VLM 调用 | — |
| `tts_store.py` | MiMo TTS 封装 | — |
| `asr_store.py` | 麦克风录音 + MiMo ASR 封装 | — |
| `brain.py` | 统一 LLM/VLM/TTS/ASR 调用入口，多 provider 注册表 | — |

**核心决策链路**（`LLM.py` 主循环）：

```mermaid
%%{init: {'theme':'neutral'}}%%
flowchart TD
    START([用户输入])
    START --> PIR{"PIR 触发?"}
    PIR -->|是| CAPTURE["拍照 + VLM 描述<br/>存入记忆<br/>构造主动问候"]
    PIR -->|否| LISTEN{"输入 = '听'?"}
    LISTEN -->|是| ASR["ASR 录音 → 文本"]
    LISTEN -->|否| TEXT["文本输入"]

    CAPTURE --> RECALL_MEM
    ASR --> RECALL_MEM
    TEXT --> RECALL_MEM

    RECALL_MEM["recall_memory(demand)<br/>Top-3 记忆注入 System Prompt"]
    RECALL_MEM --> RECALL_CMD{"recall_command<br/>命中?<br/>(dist<0.15 且 count≥3)"}

    RECALL_CMD -->|命中| SKIP["跳过 LLM<br/>直发 MQTT"]
    RECALL_CMD -->|未命中| LLM["brain.ask(LLM)"]

    LLM --> CONTENT{"输出类型"}
    CONTENT -->|content| TTS_OUT["TTS → 音频下发"]
    CONTENT -->|tool_calls| DISPATCH["本地工具 vision<br/>或 MQTT 工具 硬件"]

    DISPATCH --> STORE["store_command<br/>学进缓存"]
    STORE --> MQTT_SEND

    SKIP --> MQTT_SEND
    MQTT_SEND["MQTT 下发硬件动作<br/>等状态回传"]

    MQTT_SEND --> CHECK_CLAMPED{"状态含 clamped?"}
    CHECK_CLAMPED -->|是| REFLECT["构造反思 Prompt<br/>LLM 重规划"]
    REFLECT --> MQTT_SEND
    CHECK_CLAMPED -->|否| END([结束])

    TTS_OUT --> END
```

### 2.3 ESP32 Layer — 负责"动起来 + 拦住错的"

| 组件 | 职责 | 关键参数 |
|------|------|----------|
| `guard_connection()` | WiFi/MQTT 断线自动重连 | 500ms 检测周期 |
| `validate(cmd)` | 参数越界拦截 | 舵机 0-180°，亮度 0-100% |
| `dispatch(cmd)` | EXEC 字典查表执行 | 加新执行器只加一行字典 |
| `flush_status()` | 批量回传状态，防 ECONNRESET | 50ms 间隔，200ms 包间隔 |
| I2S 音频流 | 预缓冲 4 块后播放，20s 超时自释放 | 24kHz / 16bit / 单声道 |
| PIR 感知 | 边缘触发 + 30s 冷却 | GPIO 17，高电平有效 |

**主循环**（`main.py`，约 20 行有效逻辑）：

```python
while True:
    guard_connection()          # ① 连接守卫

    # 音频超时自解
    if playing_audio and timeout:
        release_i2s()

    # PIR 边缘触发
    if pir_edge_detected() and cooldown_ok:
        status_queue.append("person_detected")

    # 指令队列（音频播放期间阻塞）
    if cmd_queue and not playing_audio:
        cmd = cmd_queue.pop(0)
        if validate(cmd):        # ② 安全校验
            dispatch(cmd)        # ③ 执行分派

    flush_status()               # ④ 状态回传
    time.sleep_ms(100)
```

---

## 3. 三条数据流

### 3.1 正常交互流（用户说 → 它动）

```mermaid
%%{init: {'theme':'neutral'}}%%
sequenceDiagram
    actor U as 用户
    participant ASR as ASR
    participant PC as 小脑 (PC)
    participant Brain as 大脑 (LLM)
    participant MQ as MQTT Broker
    participant ESP as 躯干 (ESP32)
    participant HW as 硬件 (LED)

    U->>ASR: "开红灯" (语音)
    ASR-->>PC: 文本 "开红灯"

    Note over PC: recall_command("开红灯")
    alt 缓存命中
        PC->>MQ: 直发指令 (skip LLM)
    else 缓存未命中
        Note over PC: recall_memory<br/>Top-3 记忆注入
        PC->>Brain: user + system prompt
        Brain-->>PC: tool_calls:<br/>turn_on_light(255,0,0)
        Note over PC: tools.local_dispatch<br/>bridge.send_command
        PC->>MQ: CMD_TOPIC
    end

    MQ->>ESP: on_msg → cmd_queue
    Note over ESP: validate → True<br/>dispatch → _exec_light
    ESP->>HW: NeoPixel 亮红
    Note over ESP: status_queue<br/>{"status":"ok"}
    ESP->>MQ: STATUS_TOPIC
    MQ->>PC: 状态回传

    Note over PC: store_command<br/>学进缓存
```

### 3.2 反思闭环流（用户说错 → 拦截 → 自省 → 修正）

```mermaid
%%{init: {'theme':'neutral'}}%%
sequenceDiagram
    actor U as 用户
    participant PC as 小脑 (PC)
    participant Brain as 大脑 (LLM)
    participant ESP as 躯干 (ESP32)

    U->>PC: "舵机转 360 度"
    PC->>Brain: user + tools
    Brain-->>PC: tool_calls:<br/>move_servo(angle=360)
    PC->>ESP: MQTT 下发指令

    Note over ESP: validate(360)<br/>360 > 180 → False
    ESP-->>PC: {"status":"clamped",<br/>"requested":360, "limit":180}

    Note over PC: 构造反思 Prompt<br/>"指令被拦截,请重新规划"
    PC->>Brain: 反思 Prompt + 拦截详情
    Brain-->>PC: tool_calls:<br/>move_servo(angle=180)
    PC->>ESP: MQTT 再次下发
    Note over ESP: validate(180) → OK<br/>dispatch → 舵机转到 180°
    ESP-->>PC: {"status":"ok"}

    Note over U: 用户感知:<br/>"我说 360, 它只转了 180<br/>但告诉了我范围限制"
```

### 3.3 PIR 主动感知流（它看见你 → 主动说话）

```mermaid
%%{init: {'theme':'neutral'}}%%
sequenceDiagram
    actor U as 用户
    participant PIR as PIR 传感器
    participant ESP as 躯干 (ESP32)
    participant PC as 小脑 (PC)
    participant VLM as GLM-4.6V
    participant LLM as GLM-4.5-air
    participant TTS as MiMo TTS

    U->>PIR: 走近传感器
    PIR->>ESP: 边缘触发
    ESP-->>PC: {"status":"person_detected"}

    Note over PC: bridge 回调 _pir_handler<br/>pir_triggered.set()
    PC->>PC: capture() → OpenCV 拍照
    PC->>VLM: 图像 + "描述画面"
    VLM-->>PC: "一个穿白 T 恤的<br/>年轻人在桌前"

    Note over PC: store_memory<br/>写入视觉记忆
    Note over PC: 构造 demand:<br/>"检测到有人.<br/>画面:{desc}.<br/>请主动打招呼"

    PC->>LLM: demand
    LLM-->>PC: "你好! 我看到你穿白 T 恤,<br/>需要我做什么吗?"

    PC->>TTS: 文本
    TTS-->>PC: WAV 二进制
    PC->>ESP: MQTT 音频流分块
    ESP->>U: I2S 播放语音

    Note over U: 用户感知:<br/>"我没说话,<br/>它看到我主动打招呼了"
```

---

## 4. 关键设计决策

### 4.1 为什么用 MQTT，不用 ROS2 / gRPC / WebSocket

| 维度 | MQTT | ROS2 | gRPC | WebSocket |
|------|------|------|------|-----------|
| ESP32 支持 | 原生库 5KB | 太重 | 无 | 需手写 |
| 公网穿透 | Broker 即可 | 需 VPN/DDS | 需端口 | 需端口 |
| 离线队列 | QoS 1/2 | DDS | ❌ | ❌ |
| 学习成本 | 低 | 高 | 中 | 中 |

MQTT 在这个项目的约束里（ESP32 资源受限 + 公网通信 + 消息量小）是最合适的。三层架构和 ROS2 的 Node/DDS 理念本质上同构——大脑是云端 Node，小脑是 PC 决策 Node，躯干是嵌入式执行 Node，MQTT 替代 DDS 做消息传输。这个架构是**框架无关的**，如果需要迁移到 ROS2，只需要重写 `bridge.py` 那一层。

### 4.2 为什么用 MicroPython，不用 Arduino C++ / FreeRTOS

| 维度 | MicroPython | Arduino C++ | FreeRTOS |
|------|-------------|-------------|----------|
| 开发速度 | 快（Python） | 中 | 慢 |
| 代码体积 | 大（需 4MB Flash） | 小 | 中 |
| 实时性 | GC 不可控 | 中 | 硬实时 |
| 调试 | REPL | 串口打印 | 调试器 |

**当前用 MicroPython 是因为快速验证全模态闭环的优先级最高**。已经在路线图里的下一步是把核心逻辑（validate/dispatch/guard）用 C++ 重写到 FreeRTOS 任务里，解决 GC 抖动导致的音频播放卡顿问题。

### 4.3 为什么 cerebellum 和 memory_store 各用一个独立的 ChromaDB

| 模块 | 数据 | 生命周期 | 查询目的 |
|------|------|----------|----------|
| `memory_store` | 用户偏好、事实、视觉记忆 | 永久 | "用户之前说过什么" |
| `cerebellum` | 指令 → 动作映射 | 永久，但 count 封顶 100 | "这条指令之前怎么执行的" |

**分离的三个理由**：

1. 记忆和缓存的更新频率差 10-100 倍，分离避免互相污染 embedding 空间
2. 缓存命中阈值（0.15）和记忆召回阈值未来可能会分别调优
3. 缓存需要 `count` 计数和归并逻辑，记忆不需要

### 4.4 为什么参数拦截放在 ESP32 端，不放在 PC 端

**核心原则**：`不信任任何上游`。

- PC 端也可以做参数校验，但 PC 端的校验可以被绕过（比如直接向 MQTT topic 发消息）
- 只有 ESP32 端的校验是**物理层的最后一道防线**——就算 PC 全崩、就算有恶意消息，硬件也不会执行越界指令
- 反思闭环是 ESP32 拒绝后**主动通知 PC** "我拦截了什么"，让 PC 端 LLM 自己修正

这个设计的哲学：**LLM 可以胡说，但硬件绝不执行**。

---

## 5. 扩展接口

### 5.1 加一个新硬件执行器

修改点：

1. `robot_config.json`：加新硬件的 pin / 极限参数
2. `main.py`：
   - 硬件初始化（`Pin()` / `PWM()` 等）
   - `_exec_xxx()` 执行函数
   - `EXEC` 字典加一行 `"action_name": _exec_xxx`
   - `validate()` 加极限检查（可选，推荐加）

示例（加蜂鸣器）：

```python
# main.py 加：
buzzer = PWM(Pin(19), freq=2000)

def _exec_buzzer(params):
    duration = params.get("duration_ms", 200)
    buzzer.duty(512)
    time.sleep_ms(duration)
    buzzer.duty(0)

EXEC["buzzer"] = _exec_buzzer
```

**小脑层完全不用改**。这是"配置驱动"的价值——加一个硬件只在躯干层加代码。

### 5.2 加一个新工具（Function Calling）

修改点：`tools.py`（3 处）

```python
# ① FC schema
TOOL_DEFS.append({
    "type": "function",
    "function": {
        "name": "new_tool",
        "description": "...",
        "parameters": {"type": "object", "properties": {...}, "required": [...]}
    }
})

# ② 类型标注
TOOL_TYPE["new_tool"] = "mqtt"   # 或 "local"

# ③ 如果是 local，加 handler
if name == "new_tool":
    return _handle_new_tool(params, ...)
```

### 5.3 加一个新 LLM Provider

修改点：`brain.py`（1 处）

```python
PROVIDERS["new_provider"] = OpenAI(api_key=..., base_url="...")
```

调用时指定：`brain.ask(..., provider="new_provider", model="xxx")`

---

## 6. 术语映射

对应的工业/学术术语：

| 代码模块 | 学术/工业术语 | 一句话解释 |
|----------|--------------|-----------|
| `cerebellum` 缓存 | Command Memoization / Semantic Cache | 高频指令走向量相似度缓存，跳过 LLM 推理 |
| `validate()` | Pre-execution Safety Gate / Runtime Constraint Enforcement | 硬件执行前的参数合法性校验，越界即拦截 |
| `dispatch()` + `EXEC` | Command Dispatcher / Strategy Pattern | 查表分派，加执行器不改主循环 |
| `memory_store` + RAG | Retrieval-Augmented Generation / Episodic Memory | 向量检索历史偏好注入 Prompt，驱动个性化决策 |
| 反思闭环 | Reflective Safety Alignment / Closed-loop Error Recovery | 硬件拦截后 LLM 自省并生成修正指令 |
| PIR + VLM 主动感知 | Proactive Perception / Ambient Intelligence Trigger | 边缘传感器触发视觉采集，机器人主动发起交互 |
| `guard_connection()` | Fault Recovery / Resilience Pattern | 连接断线自动重连，上层无感知 |
| `flush_status()` | Telemetry Batching / Observability Publisher | 批量回传执行状态，缓解网络抖动 |

---

## 7. 已知限制

当前版本的架构上有几个已知的短板，都在路线图里：

### 7.1 音频播放期间指令队列阻塞

**表现**：ESP32 正在播 TTS 语音时，收到的舵机/LED 指令会被排队，等音频播完才执行。

**原因**：MicroPython 单线程 + I2S 播放占用主循环。

**解决方向**：ESP32-S3 双核 + FreeRTOS 任务隔离。Core 0 跑 WiFi/MQTT/JSON 解析，Core 1 跑 PWM 舵机 + I2S 音频 + PIR。任务间用 Queue 通信。

### 7.2 舵机 `sleep(1)` 卡死主循环

**表现**：`_exec_servo` 里的 `time.sleep(1)` 让主循环停顿 1 秒。

**原因**：单线程限制。

**解决方向**：改成非阻塞的软件定时器 + 状态机，或者迁移到 FreeRTOS 任务后交给 Core 1 独占处理。

### 7.3 无硬件级安全降级

**表现**：如果 PC 端崩溃或网络断开，ESP32 的最后一条指令会保持（舵机停在最后角度、LED 保持最后颜色）。

**原因**：没有心跳检测机制。

**解决方向**：Core 1 挂看门狗，500ms 收不到 PC 心跳就篡夺控制权，无视旧指令，舵机回中、LED 熄灭。

### 7.4 无多模态时间戳对齐

**表现**：视觉帧和语音帧没有统一时基。语音触发拍照时，实际抓到的可能是"你说话前 0.5 秒"或"你说话后 0.5 秒"的帧。

**原因**：拍照是 on-demand 的同步调用。

**解决方向**：PC 端后台线程持续抓帧存入 `deque` 环形缓冲区（`time.monotonic()` 打时间戳，2 秒容量）。VAD 检测到语毕时回溯提取最接近的帧。

### 7.5 LLM 全量返回延迟

**表现**：复杂指令要等 LLM 生成完整 JSON 才能下发动作，端到端 3-5 秒。

**原因**：`chat.completions.create()` 默认 `stream=False`。

**解决方向**：`stream=True` + 手写增量 JSON 解析（或用 `ijson`），首个 `action` 字段解析完立刻下发，剩余文本继续生成给 TTS。目标 0.5 秒内下发首个动作。

---

## 8. 未来方向

按优先级排序：

1. **RTOS 双核隔离 + 看门狗**（进行中）—— 解决 7.1 / 7.2 / 7.3
2. **LLM 流式截断** —— 解决 7.5
3. **多模态时间戳对齐** —— 解决 7.4
4. **摄像头云台** —— 加 1 个舵机，PIR 触发转头看人
5. **3-DOF 机械臂** —— 多关节冲突检测的架构验证

后面的方向都是**加深度**，不是**加广度**。这个项目不打算无限扩张功能，而是把现有架构推到"产品级"的稳定度。

---

## 9. 文件索引

| 文件 | 分类 | 职责 | 修改频率 |
|------|------|------|----------|
| `pc_side/LLM.py` | 编排层 | 主循环编排 | 低（架构稳定后） |
| `pc_side/brain.py` | 编排层 | LLM/VLM/TTS/ASR 统一入口 | 低 |
| `pc_side/tools.py` | 编排层 | 工具定义 + 本地分派 | 中（加工具时改） |
| `pc_side/cerebellum.py` | 数据层 | 指令缓存 | 低 |
| `pc_side/memory_store.py` | 数据层 | 长期记忆 | 低 |
| `pc_side/bridge.py` | 通信层 | MQTT 总线 | 低 |
| `pc_side/vision_store.py` | 感知层 | 拍照 + VLM | 低 |
| `pc_side/tts_store.py` | 感知层 | 语音合成 | 低 |
| `pc_side/asr_store.py` | 感知层 | 语音识别 | 低 |
| `pc_side/config.py` | 基础设施 | 环境变量加载 | 极低 |
| `esp32_side/main.py` | ESP32 固件 | 主程序（guard/validate/dispatch/flush） | 高（后续会 C++ 重写） |
| `esp32_side/robot_config.json` | ESP32 配置 | 硬件参数（pin/极限/WiFi/MQTT） | 中（加硬件时改） |

---

任何新功能添加前，先确认它落在这张架构里的哪一层，改哪几个文件，不碰哪几个文件。
