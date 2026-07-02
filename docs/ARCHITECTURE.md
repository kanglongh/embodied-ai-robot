# 全模态具身机器人 — 系统架构文档 V4.5

> 状态：2026-06-28，V4.5_Ears 已验收（PIR + 视觉 + ASR + TTS + 动作）
> 本版本冻结功能迭代，后续硬核优化均基于此架构。

---

## 0. 路线图：你在哪、去哪、怎么去

### 0.1 当前位置（V4.5 冻结态）

```
已完成（V1.0 → V4.5）
├── 极简闭环：LLM → MQTT → 舵机/LED ✅
├── 安全拦截：越界参数 clamp + 反思闭环 ✅
├── RAG 记忆：ChromaDB 偏好学习 ✅
├── 语音合成：MiMo TTS + ESP32 I2S 流式播放 ✅
├── 视觉感知：OpenCV + GLM-4.6V + PIR 主动触发 ✅
├── 语音识别：MiMo ASR 接入主循环 ✅
└── 架构重构：brain / cerebellum / bridge 三层解耦 ✅

冻结边界：
├── 功能不再新增（不加新传感器、不加新模态）
└── 只推进：深度优化 + 硬件扩展 + 求职产出
```

**关键事实**：
- ESP32 端是 **MicroPython**，不是 Arduino C++。整个系统栈统一为 Python 方言。
- Phase 6（三个硬核点）**全部还没开始**。代码库里没有任何 `stream=True`、没有任何 `deque` 环形缓冲区、没有任何 FreeRTOS 任务。
- 当前停在 **Day 44 MVP 版**，Day 45-48 是零进度。

### 0.2 技术债地图（按优先级排序）

| # | 问题 | 当前表现 | 影响 | 解决方向 | 投入 | 优先级 |
|---|------|----------|------|----------|------|--------|
| **①** | **ESP32 GC 抖动 + 单线程阻塞** | 音频播放期间指令队列阻塞，舵机 `sleep(1)` 卡死主循环 | 并发 + 实时性 | C++ 重写核心循环到 FreeRTOS，双核隔离 | 1-2 周 | **最高** |
| **②** | **无安全降级** | 拔网线/云端崩溃后舵机悬停 | 物理安全 | Core1 看门狗：500ms 无心跳 → 舵机回中 | 同①一起做 | **最高** |
| **③** | **LLM 全量返回延迟** | 复杂指令需等 3-5 秒才有动作 | 体感延迟 | 流式截断：`stream=True` + 手写 JSON 解析器，首个 action 字段凑齐即下发 | 1-2 天 | **中** |
| **④** | **无时间戳对齐** | 视觉帧和语音帧没有统一时基 | 多模态精度 | `monotonic()` + `deque` 环形缓冲区 | 2-3 天 | **中** |
| **⑤** | **硬件扩展槽位空闲** | 只有一个舵机，demo 缺少"动手"的冲击力 | 视觉说服力 | 云台（1×舵机）→ 3-DOF 臂（3×舵机 + 夹爪） | 3-7 天 | **中** |

> **面试弹药排序**：双核隔离（最硬核、最响） > 流式截断（体感最明显） > 时间戳对齐（架构深度） > 硬件扩展（视觉冲击）

### 0.3 行程表（8 周）

```
第 0 周  │ 搭环境：Arduino/PlatformIO 安装 + ESP32 C++ LED 闪烁验证
         │ （前置！没有这一步，后面全动不了）
         │
第 1-3 周│ RTOS 双核隔离 + 看门狗
         │ Core0：WiFi/MQTT/JSON 解析（软核，允许卡死）
         │ Core1：PWM 舵机 + I2S 音频 + PIR（硬核，挂看门狗）
         │ 验证：拔网线 → 500ms 内舵机回中、LED 熄灭
         │
第 4 周  │ 摄像头云台（1×舵机）
         │ PIR 触发 → 转头看人 → 交互感质变
         │ （插在这里：不阻塞后续软件优化，且给 demo 加视觉冲击）
         │
第 5-6 周│ 流式 JSON 截断 + 时间戳对齐
         │ stream=True 手写解析器 + deque 环形缓冲区
         │ 验证：说话同时舵机动、长指令 0.5s 内动作下发
         │
第 7 周  │ 3-DOF 臂 + 夹爪（可选，视时间）
         │ 多关节 SCA 验证 + 关节冲突检测
         │ 验证："把桌上的钥匙拿给我"
         │
第 8 周  │ 收网：录 demo / 画时序图 / 写简历 / README
         │ 产出：3 分钟项目逐字稿 + 演示视频 + 简历三版
```

### 0.4 扩展路线图（硬件加到哪一层）

```
当前躯干层（main.py）
├── LED（GPIO 14）
├── 舵机（GPIO 16）
├── PIR（GPIO 17）
└── I2S 音频（GPIO 22/25/26）

可扩展槽位（只改 robot_config.json + main.py EXEC 字典，小脑层不动）
├── 摄像头云台（新增 1×舵机 → PIR 触发转头）
├── 3-DOF 臂（新增 3×舵机 → validate 加关节冲突检测）
└── 蜂鸣器/其他（新增 1×PWM）
```

---

## 1. 架构总览（三层两总线）

```
┌─────────────────────────────────────────────────────────────────┐
│  ☁️ 大脑层 (Cloud) — 认知与生成                                  │
│  ├─ GLM-4.5-air      意图理解 + 工具选择 + 反思                  │
│  ├─ GLM-4.6V         视觉问答 (VLM)                              │
│  ├─ MiMo TTS V2.5    语音合成                                    │
│  └─ MiMo ASR V2.5    语音识别                                    │
└────────────────────────┬────────────────────────────────────────┘
                         │ MQTT (公网 Broker)
                         ▼
┌─────────────────────────────────────────────────────────────────┐
│  🧠 小脑层 (PC — Python) — 决策路由 + 记忆 + 缓存               │
│                                                                 │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐          │
│  │ 长期记忆     │  │ 指令缓存     │  │ 工具注册表   │          │
│  │ memory_store │  │ cerebellum   │  │ tools.py     │          │
│  │ ChromaDB     │  │ ChromaDB     │  │ FC schema    │          │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘          │
│         │                 │                  │                   │
│         └─────────────────┴──────────────────┘                   │
│                           │                                       │
│                    ┌──────▼──────┐                                │
│                    │   LLM.py    │ ← 主循环：查记忆→查缓存→      │
│                    │  (主入口)   │   调LLM→执行工具→反思闭环      │
│                    └──────┬──────┘                                │
│                           │                                       │
│                    ┌──────▼──────┐                                │
│                    │  bridge.py  │ ← MQTT 消息总线 V2.0           │
│                    │  send/recv  │   持久订阅 + 清保留 + 回执     │
│                    └──────┬──────┘                                │
└───────────────────────────┼─────────────────────────────────────┘
                            │ MQTT (多 Topic)
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│  🤖 躯干层 (ESP32 — MicroPython) — 执行 + 感知 + 安全           │
│                                                                 │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐          │
│  │ 执行器       │  │ 传感器       │  │ 音频 I2S     │          │
│  │ NeoPixel LED │  │ HC-SR501 PIR │  │ MAX98357A    │          │
│  │ SG90 舵机    │  │              │  │ 24kHz 单声道 │          │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘          │
│         │                 │                  │                   │
│         └─────────────────┴──────────────────┘                   │
│                           │                                       │
│                    ┌──────▼──────┐                                │
│                    │  main.py    │ ← 固件 V2.1                   │
│                    │ [guard]→    │   guard_connection            │
│                    │ [validate]→ │   越界拦截 + clamped 回传     │
│                    │ [dispatch]→ │   EXEC 字典分派               │
│                    │ [flush]     │   批量状态回传                │
│                    └─────────────┘                                │
└─────────────────────────────────────────────────────────────────┘
```

**关键事实**：
- 大脑和小脑之间走 **MQTT**（公网 Broker），延迟 ~30-100ms
- 小脑和躯干之间走 **MQTT**（同一 Broker），延迟 ~10-30ms
- **ESP32 端是 MicroPython，不是 Arduino C++**。整个系统栈统一为 Python 方言，没有跨语言序列化成本。

---

## 2. 三层职责边界

### 2.1 大脑层（Cloud）— 只负责"想什么"

| 模型 | 职责 | 输入 | 输出 |
|------|------|------|------|
| GLM-4.5-air | 意图理解、工具选择、反思重规划 | 用户文本 + System Prompt(含记忆) | tool_calls / 文本回复 |
| GLM-4.6V | 视觉问答 | JPEG 图像 + 问题 | 文字描述 |
| MiMo TTS | 语音合成 | 文本 | WAV 二进制 |
| MiMo ASR | 语音识别 | 麦克风 PCM | 文本 |

**设计原则**：大脑层无状态。每次调用都是独立请求，状态（记忆、缓存）全在小脑层维护。大脑可以替换为任意兼容 OpenAI API 的模型，不改小脑代码。

### 2.2 小脑层（PC）— 负责"怎么 routing"

| 模块 | 职责 | 数据存储 |
|------|------|----------|
| `LLM.py` | 主循环编排：查记忆→查缓存→调LLM→执行→反思 | — |
| `memory_store` | 长期偏好/事实记忆 | `chroma_db/` (智谱 embedding-3) |
| `cerebellum` | 高频指令缓存（学习型） | `chroma_cache/` (智谱 embedding-3) |
| `tools.py` | 工具定义 + 本地工具分派 | — |
| `bridge.py` | MQTT 消息总线：发送指令、接收状态、音频流分块 | — |
| `vision_store` | OpenCV 拍照 + VLM 调用 | — |
| `tts_store` | MiMo TTS 封装 | — |
| `asr_store` | 麦克风录音 + MiMo ASR 封装 | — |
| `brain.py` | 统一 LLM/VLM/TTS/ASR 调用入口，多 provider 注册表 | — |

**核心决策链路**（`LLM.py` 主循环）：

```
用户输入
  │
  ├─ PIR 触发？→ 拍照 + VLM 描述 → 存入记忆 → 构造主动问候
  │
  ├─ 输入="听"？→ ASR 录音 → 文本
  │
  ▼
recall_memory(demand) → Top-3 记忆注入 System Prompt
  │
  ▼
recall_command(demand) → 命中？→ 直发 MQTT，skip LLM
  │  (命中阈值: dist<0.15 + count≥3)
  │  miss
  ▼
brain.ask(LLM) → tool_calls / content
  │
  ├─ content → TTS → 音频下发
  │
  ├─ tool_calls → 本地工具(vision) / MQTT 工具(硬件)
  │
  └─ 工具调用结果 → store_command(学进缓存)
  │
  ▼
MQTT 下发硬件动作 → 等状态回传
  │
  ▼
状态含 clamped？→ 构造反思 Prompt → LLM 重规划 → 再次下发
```

### 2.3 躯干层（ESP32）— 负责"动起来 + 拦住错的"

| 组件 | 职责 | 关键参数 |
|------|------|----------|
| `guard_connection()` | WiFi/MQTT 断线自动重连 | 500ms 检测周期 |
| `validate(cmd)` | 参数越界拦截 | 舵机 0-180°，亮度 0-100% |
| `dispatch(cmd)` | EXEC 字典查表执行 | 加新执行器只加一行字典 |
| `flush_status()` | 批量回传状态，防 ECONNRESET | 50ms 间隔，200ms 包间隔 |
| I2S 音频流 | 预缓冲 4 块后播放，20s 超时自释放 | 24kHz/16bit/单声道 |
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

### 3.1 正常交互流（用户说→它动）

```
[用户] "开红灯"
   │
   ▼
[ASR] —— 如果语音输入 ——→ 文本 "开红灯"
   │
   ▼
[小脑] recall_command("开红灯")
   ├─ 命中(缓存) → 直发 MQTT → [躯干] 执行 → 状态回传 → 结束
   └─ miss → 继续
   │
   ▼
[小脑] recall_memory("开红灯") → 注入 System Prompt
   │
   ▼
[大脑] GLM-4.5-air → tool_calls: turn_on_light(r=255,g=0,b=0)
   │
   ▼
[小脑] tools.local_dispatch → "mqtt" 类型 → bridge.send_command
   │
   ▼
[MQTT] CMD_TOPIC → "embodied/test"
   │
   ▼
[躯干] on_msg → cmd_queue.append(...)
   │
   ▼
[躯干] validate(turn_on_light) → True
   │
   ▼
[躯干] dispatch → _exec_light → NeoPixel 亮红
   │
   ▼
[躯干] status_queue.append({"status":"ok", ...})
   │
   ▼
[躯干] flush_status → MQTT STATUS_TOPIC
   │
   ▼
[小脑] bridge 收到状态 → 匹配 ticket → 返回
   │
   ▼
[小脑] store_command("开红灯", actions) → 学进缓存
   │
   ▼
[小脑] 无 clamped → 不触发反思
   │
   ▼
[结束]
```

### 3.2 反思闭环流（用户说错→拦截→自省→修正）

```
[用户] "舵机转 360 度"
   │
   ▼
...（同上到躯干）
   │
   ▼
[躯干] validate(move_servo, 360) → 360 > 180 → False
   │
   ▼
[躯干] status_queue.append({"status":"clamped", "requested":360, "limit":180})
   │
   ▼
[小脑] 收到 clamped → 构造反思 Prompt
   │   "你之前的指令被硬件安全拦截了。拦截详情：{clamped}。请重新规划安全动作。"
   ▼
[大脑] 反思 Prompt → 新 tool_calls: move_servo(angle=180)
   │
   ▼
[小脑] 再次下发 → 躯干执行 → 状态回传 ok
   │
   ▼
[结束] 用户感知："我说 360，它只转了 180，但告诉我范围限制"
```

### 3.3 PIR 主动感知流（它看见你→主动说话）

```
[PIR] 边缘触发（人走近）
   │
   ▼
[躯干] status_queue.append({"status":"person_detected"})
   │
   ▼
[小脑] bridge 回调 _pir_handler → pir_triggered.set()
   │
   ▼
[小脑] LLM.py 主循环：pir_triggered.is_set() → True
   │
   ▼
[小脑] capture() → OpenCV 拍照
   │
   ▼
[大脑] GLM-4.6V(see) → "一个穿白 T 恤的年轻人在桌前"
   │
   ▼
[小脑] store_memory("[视觉记忆] 06-28 14:32 一个穿白 T 恤的年轻人在桌前")
   │
   ▼
[小脑] 构造 demand: "[自动感知] 检测到有人。画面：{desc}。请主动打招呼。"
   │
   ▼
[大脑] GLM-4.5-air → "你好！我看到你穿白 T 恤，需要我做什么吗？"
   │
   ▼
[小脑] TTS → 音频下发 → ESP32 I2S 播放
   │
   ▼
[结束] 用户感知："我没说话，它看到我主动打招呼了"
```

---

## 4. 关键设计决策与约束

### 4.1 为什么 MQTT 而不是 ROS2 / gRPC / WebSocket

| 维度 | MQTT | ROS2 | gRPC | WebSocket |
|------|------|------|------|-----------|
| ESP32 支持 | ✅ 原生库 5KB | ❌ 太重 | ❌ 无 | ⚠️ 需手写 |
| 公网穿透 | ✅ Broker 即可 | ❌ 需 VPN/DDS | ⚠️ 需端口 | ⚠️ 需端口 |
| 离线队列 | ✅ QoS 1/2 | ✅ DDS | ❌ | ❌ |
| 学习成本 | 低 | 高 | 中 | 中 |
| 面试话术 | "自研轻量消息总线" | "标准框架" | — | — |

**决策**：MQTT 是架构约束下的最优解，不是妥协。面试时主动讲"我的三层架构和 ROS2 的 Node/DDS 理念同构，但我从零搭建证明系统思维"。

### 4.2 为什么 MicroPython 而不是 Arduino C++ / FreeRTOS

| 维度 | MicroPython | Arduino C++ | FreeRTOS |
|------|-------------|-------------|----------|
| 开发速度 | ✅ 快（Python） | 中 | 慢 |
| 代码体积 | ⚠️ 大（需 4MB Flash） | ✅ 小 | 中 |
| 实时性 | ❌ GC 不可控 | 中 | ✅ 硬实时 |
| 调试 | ✅ REPL | ❌ 串口打印 | ⚠️ 调试器 |
| Phase 6 硬核 | 需 C++ 重写 | 可直接扩展 | 原生支持 |

**当前状态**：V4.5 用 MicroPython 是因为"快速验证全模态闭环"。Phase 6 的 RTOS 双核隔离需要把 `main.py` 的核心逻辑（validate/dispatch/guard）用 C++ 重写到 FreeRTOS 任务里——这是已知的技术债，已在路线图里。

### 4.3 为什么 cerebellum 和 memory_store 各用一个 ChromaDB

| 模块 | 数据 | 生命周期 | 查询目的 |
|------|------|----------|----------|
| `memory_store` | 用户偏好、事实、视觉记忆 | 永久 | "用户之前说过什么" |
| `cerebellum` | 指令→动作映射 | 永久，但 count 封顶 100 | "这条指令之前怎么执行的" |

**分离原因**：
1. 记忆和缓存的更新频率差 10-100 倍，分离避免互相污染
2. 缓存命中阈值（0.15）和记忆召回阈值未来可能不同
3. 缓存需要 `count` 计数和归并逻辑，记忆不需要

---

## 5. 扩展接口（加功能只改哪里）

### 5.1 加一个新硬件执行器（躯干层）

**修改点**：
1. `robot_config.json`：加新硬件的 pin/极限参数
2. `main.py`：
   - 硬件初始化（`Pin()`/`PWM()` 等）
   - `_exec_xxx()` 执行函数
   - `EXEC` 字典加一行 `"action_name": _exec_xxx`
   - `validate()` 加极限检查（可选，推荐加）

**示例**：加蜂鸣器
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

### 5.2 加一个新工具（小脑层）

**修改点**：`tools.py`（3 处）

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

**修改点**：`brain.py`（1 处）

```python
PROVIDERS["new_provider"] = OpenAI(api_key=key.xxx, base_url="...")
```

调用时指定：`brain.ask(..., provider="new_provider", model="xxx")`

---

## 6. 面试/论文术语映射

| 你的代码 | 学术/工业术语 | 一句话解释 |
|----------|--------------|-----------|
| `cerebellum` 缓存 | **Command Memoization** / **Semantic Cache** | 高频指令走向量相似度缓存，跳过 LLM 推理 |
| `validate()` | **Pre-execution Safety Gate** / **Runtime Constraint Enforcement** | 硬件执行前的参数合法性校验，越界即拦截 |
| `dispatch()` + `EXEC` | **Command Dispatcher** / **Strategy Pattern** | 查表分派，加执行器不改主循环 |
| `memory_store` + RAG | **Retrieval-Augmented Generation** / **Episodic Memory** | 向量检索历史偏好注入 Prompt，驱动个性化决策 |
| 反思闭环 | **Reflective Safety Alignment** / **Closed-loop Error Recovery** | 硬件拦截后 LLM 自省并生成修正指令 |
| PIR + VLM 主动感知 | **Proactive Perception** / **Ambient Intelligence Trigger** | 边缘传感器触发视觉采集，机器人主动发起交互 |
| `guard_connection()` | **Fault Recovery** / **Resilience Pattern** | 连接断线自动重连，上层无感知 |
| `flush_status()` | **Telemetry Batching** / **Observability Publisher** | 批量回传执行状态，缓解网络抖动 |

---

## 7. 文件索引

| 文件 | 层级 | 职责 | 修改频率 |
|------|------|------|----------|
| `pythonProject/LLM.py` | 小脑 | 主循环编排 | 低（架构稳定后） |
| `pythonProject/brain.py` | 小脑 | LLM 统一入口 | 低 |
| `pythonProject/tools.py` | 小脑 | 工具定义 + 本地分派 | 中（加工具时改） |
| `pythonProject/cerebellum.py` | 小脑 | 指令缓存 | 低 |
| `pythonProject/memory_store.py` | 小脑 | 长期记忆 | 低 |
| `pythonProject/bridge.py` | 小脑 | MQTT 总线 | 低 |
| `pythonProject/vision_store.py` | 小脑 | 拍照 + VLM | 低 |
| `pythonProject/tts_store.py` | 小脑 | 语音合成 | 低 |
| `pythonProject/asr_store.py` | 小脑 | 语音识别 | 低 |
| `pythonProject/robot_config.json` | 小脑/躯干共享 | 硬件参数配置 | 中（加硬件时改） |
| `pythonProject/main.py` | 躯干 | ESP32 固件 V2.1 | 高（Phase 6 重写） |

---

> 本文档是后续所有硬核优化的"地基"。任何新功能添加前，先确认它落在这张图的哪个位置、改哪几个文件、不碰哪几个文件。
