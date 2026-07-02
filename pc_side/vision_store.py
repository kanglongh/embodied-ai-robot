import cv2
import time
import base64
from brain import ask

def capture():
    """拍照，返回 JPEG 字节。失败重试3次"""
    for attempt in range(3):
        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            print(f"  [cam] attempt {attempt+1}: cannot open camera")
            time.sleep(0.5)
            continue
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
        for _ in range(5):
            cap.read()
        time.sleep(0.5)
        ret, frame = cap.read()
        cap.release()
        if ret:
            _, buf = cv2.imencode(".jpg", frame)
            return buf.tobytes()
        print(f"  [cam] attempt {attempt+1}: read failed (ret={ret})")
        time.sleep(0.5)
    print("  [cam] all 3 attempts failed")
    return None

def see(img_bytes, question="这张图片里有什么？请简要描述。"):
    """送图片给 VLM，返回文字描述。失败重试2次"""
    img_b64 = base64.b64encode(img_bytes).decode()
    for attempt in range(2):
        try:
            msg = ask(
                model="glm-4.6v",
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": question},
                        {"type": "image_url",
                         "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}}
                    ]
                }]
            )
            return msg.content
        except Exception as e:
            print(f"  [vlm] attempt {attempt+1} failed: {e}")
            time.sleep(1)
    return "VLM unavailable"

if __name__ == "__main__":
    img = capture()
    if img:
        print(f"captured: {len(img)} bytes")
        desc = see(img)
        print(f"VLM: {desc}")
