import pyaudio, wave, base64
import config
from openai import OpenAI

_asr = OpenAI(
    api_key=config.MIMO_API_KEY,
    base_url="https://api.xiaomimimo.com/v1"
)

def listen(seconds=5, rate=16000):
    """录音 N 秒 → MiMo ASR → 返回文字"""
    # 录音
    p = pyaudio.PyAudio()
    stream = p.open(format=pyaudio.paInt16, channels=1, rate=rate,
                    input=True, frames_per_buffer=1024)
    frames = []
    for _ in range(int(rate / 1024 * seconds)):
        frames.append(stream.read(1024))
    stream.stop_stream(); stream.close(); p.terminate()

    # 存 WAV
    wav_bytes = bytearray()
    with wave.open("_asr_tmp.wav", "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(rate)
        wf.writeframes(b"".join(frames))

    # 读回 → Base64
    with open("_asr_tmp.wav", "rb") as f:
        audio_b64 = base64.b64encode(f.read()).decode()

    # MiMo ASR API
    resp = _asr.chat.completions.create(
        model="mimo-v2.5-asr",
        messages=[{
            "role": "user",
            "content": [{
                "type": "input_audio",
                "input_audio": {"data": f"data:audio/wav;base64,{audio_b64}"}
            }]
        }],
        extra_body={"asr_options": {"language": "auto"}}
    )

    # 解析结果
    return resp.choices[0].message.content or ""
