from openai import OpenAI
import base64
import config

_tts_client = OpenAI(
    api_key=config.MIMO_API_KEY,
    base_url="https://api.xiaomimimo.com/v1"
)

def speak(text, voice="mimo_default"):
    """文字转语音，返回 WAV 二进制数据"""
    response = _tts_client.chat.completions.create(
        model="mimo-v2.5-tts",
        messages=[
            {"role": "user", "content": "<style>温柔</style>"},
            {"role": "assistant", "content": text}
        ],
        audio={"format": "wav", "voice": voice}
    )
    return base64.b64decode(response.choices[0].message.audio.data)
