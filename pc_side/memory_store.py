import chromadb
from chromadb import EmbeddingFunction
from openai import OpenAI
import config
import time

# 初始化 embedding
emb_client = OpenAI(
    api_key=config.ZHIPU_API_KEY,
    base_url="https://open.bigmodel.cn/api/paas/v4/"
)

class ZhipuEmbedding(EmbeddingFunction):
    def __init__(self):
        pass

    def __call__(self, input):
        response = emb_client.embeddings.create(
            model="embedding-3",
            input=input
        )
        return [d.embedding for d in response.data]

# 初始化 ChromaDB（get_or_create 避免第二次运行报"已存在"）
chroma_client = chromadb.PersistentClient(path="./chroma_db")
collection = chroma_client.get_or_create_collection(
    name="user_memory",
    embedding_function=ZhipuEmbedding()
)


def store_memory(text):
    #存记忆
    #加时间戳
    uid=str(time.time())
    collection.add(documents=[text],ids=[uid])

def recall_memory(query, n=3):
    query = query[:500]
    print(f"  [dbg] recall query({len(query)} chars): {repr(query[:100])}")
    results = collection.query(query_texts=[query], n_results=n)
    return results["documents"][0]

if __name__=="__main__":
    pass

