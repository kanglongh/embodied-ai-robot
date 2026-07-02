"""
cerebellum.py — 学习型命令缓存层
  查缓存→命中直发MQTT(不调LLM)
  未命中→调LLM→缓存结果→发MQTT
"""
import chromadb
from chromadb import EmbeddingFunction
from openai import OpenAI
import config
import json
import time

_emb = OpenAI(api_key=config.ZHIPU_API_KEY, base_url="https://open.bigmodel.cn/api/paas/v4/")

class ZhipuEmbed(EmbeddingFunction):
    def __call__(self, input):
        r = _emb.embeddings.create(model="embedding-3", input=input)
        return [d.embedding for d in r.data]

_client = chromadb.PersistentClient(path="./chroma_cache")
_collection = _client.get_or_create_collection(
    name="command_cache",
    embedding_function=ZhipuEmbed()
)

def recall_command(text, threshold=0.15):
    """查缓存。返回 (actions, confidence) 或 (None, 0)"""
    try:
        results = _collection.query(query_texts=[text], n_results=1)
        if not results["distances"] or not results["distances"][0]:
            print(f"  [cerebellum] miss: empty collection")
            return None, 0
        dist = results["distances"][0][0]
        count = results["metadatas"][0][0].get("count", 1)
        if dist >= threshold:
            print(f"  [cerebellum] miss: dist={dist:.3f} >= {threshold}")
        elif count < 3:
            print(f"  [cerebellum] miss: dist={dist:.3f} ok but count={count} < 3")
        else:
            data = json.loads(results["metadatas"][0][0].get("actions", "[]"))
            print(f"  [cerebellum] hit: dist={dist:.3f} count={count}")
            return data, 1 - dist
    except Exception as e:
        print(f"  [cerebellum] miss: {e}")
    return None, 0

def store_command(text, actions):
    """学一条映射。用 query 找最近条目，actions 相同则归并 count+1"""
    actions_str = json.dumps(actions, ensure_ascii=False, sort_keys=True)
    uid = str(time.time())

    # 用 query 找最近一条（和 recall 同路）
    try:
        results = _collection.query(query_texts=[text], n_results=1)
        if results["ids"] and results["ids"][0] and len(results["distances"][0]) > 0:
            dist = results["distances"][0][0]
            mid = results["ids"][0][0]
            old_actions = results["metadatas"][0][0].get("actions", "")
            old_count = results["metadatas"][0][0].get("count", 1)
            if dist < 0.30 and old_actions == actions_str:
                new_count = min(old_count + 1, 100)
                _collection.update(ids=[mid], metadatas=[{
                    "count": new_count, "last_used": uid,
                    "actions": actions_str, "aliases": text
                }])
                print(f"  [cerebellum] merged: count={new_count}")
                return
    except Exception as e:
        print(f"  [cerebellum] merge failed: {e}")

    # 没找到可归并的 → 新建
    _collection.add(documents=[text], ids=[uid], metadatas=[{
        "count": 1, "last_used": uid, "actions": actions_str, "aliases": text
    }])

if __name__ == "__main__":
    store_command("开红灯", [{"action": "turn_on_light", "params": {"r": 255, "g": 0, "b": 0}}])
    store_command("开红灯", [{"action": "turn_on_light", "params": {"r": 255, "g": 0, "b": 0}}])
    store_command("开红灯", [{"action": "turn_on_light", "params": {"r": 255, "g": 0, "b": 0}}])
    actions, conf = recall_command("开红灯")
    print(f"缓存命中: actions={actions}, confidence={conf:.3f}" if actions else "缓存未命中")
