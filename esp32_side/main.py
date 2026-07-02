# ============================================================
# ESP32 接收端程序 V2.1
# 架构：connect_guard → [validate → dispatch → flush_status]
# ============================================================

from machine import Pin, PWM, I2S
from neopixel import NeoPixel
from umqtt.simple import MQTTClient
import json
import time
import network

# ========== 加载配置 ==========
CONFIG = None
try:
    with open("robot_config.json") as f:
        CONFIG = json.load(f)
    print("Config loaded OK")
except Exception as e:
    print("Config load failed:", e)
    CONFIG = {
        "servo": {"pin": 16, "min_angle": 0, "max_angle": 180, "freq": 50},
        "led": {"pin": 14, "num_leds": 10, "max_brightness": 100},
        "mqtt": {"broker": "8.145.56.32", "port": 1883, "topic": "embodied/test", "client_id": "esp32_01"},
        "wifi": {"ssid": "kanglonghui", "password": "123456789"}
    }

# ========== 硬件初始化 ==========
NLM_LEN = CONFIG["led"]["num_leds"]
np = NeoPixel(Pin(CONFIG["led"]["pin"]), NLM_LEN)
servo = PWM(Pin(CONFIG["servo"]["pin"]), freq=CONFIG["servo"]["freq"])
pir = Pin(17, Pin.IN)  # HC-SR501 人体红外。有人→高电平

# ========== 全局变量 ==========
cmd_queue = []
status_queue = []
state = {"servo": 90, "led_rgb": (0, 0, 0)}

# ========== WiFi + MQTT ==========
BROKER = CONFIG["mqtt"]["broker"]
TOPIC = CONFIG["mqtt"]["topic"]
STATUS_TOPIC = CONFIG["mqtt"]["topic"] + "/status"
AUDIO_TOPIC = CONFIG["mqtt"]["topic"] + "/audio"
audio_buf = bytearray()
audio_i2s = None
audio_header_skip = 0
audio_chunk_count = 0       # 预缓冲计数
playing_audio = False
audio_last_chunk = time.ticks_ms()  # 初始化为当前时间，避免误触发超时

wlan = network.WLAN(network.STA_IF)
wlan.active(True)
wlan.connect(CONFIG["wifi"]["ssid"], CONFIG["wifi"]["password"])
while not wlan.isconnected():
    time.sleep_ms(500)
print("IP:", wlan.ifconfig()[0])

def on_msg(topic, msg):
    global cmd_queue, audio_buf

    # 音频消息——流式播放，不收完再播
    if topic == AUDIO_TOPIC.encode():
        global audio_i2s, audio_header_skip, playing_audio, audio_chunk_count
        if msg == b"END":
            if audio_i2s:
                audio_i2s.deinit()
                audio_i2s = None
            playing_audio = False
            time.sleep_ms(500)
            print("  audio done")
        else:
            if audio_i2s is None:
                playing_audio = True
                audio_i2s = I2S(0, sck=Pin(26), ws=Pin(25), sd=Pin(22),
                                mode=I2S.TX, bits=16, format=I2S.MONO,
                                rate=24000, ibuf=16384)
                audio_buf = bytearray()
                audio_header_skip = 44
                audio_chunk_count = 0
            audio_last_chunk = time.ticks_ms()
            audio_buf.extend(msg)
            audio_chunk_count += 1
            if audio_chunk_count >= 4 and len(audio_buf) > audio_header_skip:
                start = max(0, audio_header_skip)
                audio_i2s.write(audio_buf[start:])
                audio_buf = bytearray()
                audio_header_skip = 0
                audio_chunk_count = 0
        return

    # 普通指令消息
    payload = msg.decode("utf-8")
    if not payload:
        return
    data = json.loads(payload)
    if isinstance(data, list):
        cmd_queue.extend(data)
    else:
        cmd_queue.append(data)
    print("Received:", data)

def _mk_mqtt():
    c = MQTTClient(CONFIG["mqtt"]["client_id"].encode(), BROKER)
    c.set_callback(on_msg)
    c.connect()
    c.subscribe(TOPIC)
    c.subscribe(AUDIO_TOPIC)
    return c

def safe_publish(topic, msg, retain=False):
    try:
        client.publish(topic, msg, retain=retain)
    except Exception as e:
        print(f"  publish failed: {e}")

client = _mk_mqtt()
print("MQTT OK waiting...")

# ========== ① 连接守卫 ==========
def guard_connection():
    """WiFi或MQTT断开时自动恢复。调用方只管调，不用管连接状态。"""
    global client
    if not wlan.isconnected():
        print("WiFi reconnecting...")
        wlan.connect(CONFIG["wifi"]["ssid"], CONFIG["wifi"]["password"])
        while not wlan.isconnected():
            time.sleep_ms(500)
        print("WiFi OK")
        client = _mk_mqtt()
        return
    try:
        client.check_msg()
    except OSError:
        print("MQTT reconnecting...")
        client = _mk_mqtt()

# ========== ② 安全校验 ==========
def validate(cmd):
    """越界→False+回传clamped，通过→True"""
    action = cmd["action"]
    params = cmd["params"]

    if action == "move_servo":
        angle = params["angle"]
        max_ang = CONFIG["servo"]["max_angle"]
        min_ang = CONFIG["servo"]["min_angle"]
        if angle > max_ang:
            print(f"  REJECTED: {angle} > {max_ang}")
            status_queue.append(json.dumps(
                {"status": "clamped", "action": "move_servo",
                 "requested": angle, "limit": max_ang}))
            return False
        if angle < min_ang:
            print(f"  REJECTED: {angle} < {min_ang}")
            status_queue.append(json.dumps(
                {"status": "clamped", "action": "move_servo",
                 "requested": angle, "limit": min_ang}))
            return False
    return True

# ========== ③ 执行器分派表（加新部件只加一个entry）==========
def _exec_light(params):
    r = params.get("r", 255)
    g = params.get("g", 0)
    b = params.get("b", 0)
    brightness = params.get("brightness", 100)
    # 亮度缩放
    r = int(r * brightness / 100)
    g = int(g * brightness / 100)
    b = int(b * brightness / 100)
    print(f"Action: turn_on_light, RGB=({r},{g},{b}), brightness={brightness}%")
    for i in range(NLM_LEN):
        np[i] = (r, g, b)
    np.write()
    state["led_rgb"] = (r, g, b)
    status_queue.append(json.dumps(
        {"status": "ok", "action": "turn_on_light", "r": r, "g": g, "b": b, "brightness": brightness}))

def _exec_servo(params):
    angle = params["angle"]
    max_ang = CONFIG["servo"]["max_angle"]
    prev = state["servo"]
    if angle == prev:
        print(f"  Already at {angle}, skip")
        status_queue.append(json.dumps(
            {"status": "skipped", "action": "move_servo", "angle": angle}))
    else:
        duty = int(26 + angle * 102 / max_ang)
        print(f"Action: move_servo, Angle: {angle}, Duty: {duty}")
        servo.duty(duty)
        print(f"  servo: {prev} -> {angle}")
        status_queue.append(json.dumps(
            {"status": "ok", "action": "move_servo", "angle": angle}))
        state["servo"] = angle
    time.sleep(1)

# 分派表——以后加执行器只加一行
EXEC = {
    "turn_on_light": _exec_light,
    "move_servo":    _exec_servo,
}

def dispatch(cmd):
    """查表执行——不用if/elif链"""
    fn = EXEC.get(cmd["action"])
    if fn:
        fn(cmd["params"])

# ========== ④ 状态回传 ==========
def flush_status():
    if not status_queue:
        return
    time.sleep_ms(100)
    for msg in status_queue:
        try:
            time.sleep_ms(50)  # socket 复位，缓解 ECONNRESET
            client.publish(STATUS_TOPIC, msg)
            print(f"  status sent: {msg}")
            time.sleep_ms(200)
        except Exception as e:
            print(f"  status failed: {e}")
            break
    status_queue.clear()

# ========== 主循环 ==========
try:
    while True:
        guard_connection()

        # 音频超时自解：20 秒无新块→强制释放
        if playing_audio and time.ticks_diff(time.ticks_ms(), audio_last_chunk) > 20000:
            playing_audio = False
            if audio_i2s:
                audio_i2s.deinit()
                audio_i2s = None
            print("  [audio] timeout, released")

        # PIR 边缘触发 + 30 秒冷却
        global _pir_last, _pir_cooldown
        try:
            _pir_last, _pir_cooldown
        except:
            _pir_last = 0
            _pir_cooldown = time.ticks_ms()
        cur = pir.value()
        if cur == 1 and _pir_last == 0 and time.ticks_diff(time.ticks_ms(), _pir_cooldown) > 30000:
            _pir_cooldown = time.ticks_ms()
            print("  [pir] person detected!")
            status_queue.append(json.dumps({"status": "person_detected"}))  # 走队列，不直发
        _pir_last = cur

        if cmd_queue:
            if playing_audio:
                print(f"  [dbg] {len(cmd_queue)} cmds queued, audio blocking")
            else:
                cmd = cmd_queue.pop(0)
                print(f"  [dbg] exec: {cmd['action']}")

                if validate(cmd):
                    dispatch(cmd)

                if not cmd_queue:
                    safe_publish(TOPIC, b"", retain=True)

        # 状态回传不受指令队列限制——PIR 事件也不丢
        flush_status()

        time.sleep_ms(100)

except KeyboardInterrupt:
    client.disconnect()
    print("Bye")
