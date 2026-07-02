"""
bridge.py — 消息总线 V2.0。持久订阅+清保留消息+订阅先于发送。
"""
import paho.mqtt.client as mqtt
import json
import time
import threading

BROKER = "8.145.56.32"
CMD_TOPIC = "embodied/test"
AUDIO_TOPIC = "embodied/test/audio"
STATUS_TOPIC = "embodied/test/status"

_client = None
_status_callbacks = []
_pending = {}  # {ticket: [statuses]}

def _get_client():
    global _client
    if _client is None:
        _client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        _client.on_message = _on_message
        _client.connect(BROKER, 1883)
        _client.subscribe(STATUS_TOPIC)
        _client.loop(timeout=0.5)  # 等订阅确认
    return _client

def _on_message(client, userdata, msg):
    payload = msg.payload
    # 分发给注册回调
    for cb in _status_callbacks:
        try:
            cb(msg.topic, payload)
        except:
            pass
    # 分发给等待中的 send_command
    for ticket, statuses in list(_pending.items()):
        try:
            statuses.append(json.loads(payload))
        except:
            pass

def on_status(callback):
    _status_callbacks.append(callback)
    _get_client()

def start():
    """启动——清保留消息 + 内置事件循环"""
    c = _get_client()
    for t in (CMD_TOPIC, AUDIO_TOPIC, STATUS_TOPIC):
        c.publish(t, b"", retain=True)
    c.loop(timeout=0.3)
    c.loop_start()  # paho 内置线程，不走手动 loop
    print("bridge started")

def send_fire_and_forget(action):
    _get_client().publish(CMD_TOPIC, json.dumps(action, ensure_ascii=False), qos=1)

def send_command(actions):
    """发指令 + 等回传。loop_start 后台处理 I/O，不手动调 loop()"""
    client = _get_client()
    ticket = id(actions)
    _pending[ticket] = []

    for a in actions:
        payload = json.dumps(a, ensure_ascii=False)
        print(f"MQTT send: {payload}")
        client.publish(CMD_TOPIC, payload, qos=1)
        time.sleep(0.05)

    start_t = time.time()
    while len(_pending[ticket]) < len(actions) and (time.time() - start_t) < 3:
        time.sleep(0.1)

    statuses = _pending.pop(ticket, [])
    print(f"  [status] got {len(statuses)}: {statuses}")
    return statuses

def send_audio(wav_bytes):
    client = _get_client()
    chunk_size = 2048
    total = len(wav_bytes)
    for i in range(0, total, chunk_size):
        client.publish(AUDIO_TOPIC, wav_bytes[i:i + chunk_size], qos=1)
        time.sleep(0.02)
    client.publish(AUDIO_TOPIC, b"END", qos=1)
    time.sleep(0.1)
    print(f"  [audio] sent: {total} bytes, {(total + chunk_size - 1) // chunk_size} chunks")
