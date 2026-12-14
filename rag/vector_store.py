"""显式建库。用来源和分块序号定位片段，不再维护外部 MD5 清单。"""
from pathlib import Path

from config import ROOT


def open_store(name, embedding, directory=ROOT / ".runtime" / "chroma"):
    """打开或创建一个持久化 Chroma 集合并返回操作对象。

    name 区分知识与偏好集合，embedding 负责嵌入和查询向量化，
    directory 指定本地数据库目录。相同目录内可以保存多个独立集合。
    """
    from chromadb.config import Settings
    from langchain_chroma import Chroma

    return Chroma(collection_name=name, embedding_function=embedding,
                  persist_directory=str(directory),
                  client_settings=Settings(anonymized_telemetry=False, is_persistent=True))


def read_text(path: Path):
    """读取文本型 PDF 或 UTF-8 文件，返回纯文本字符串。

    PDF 按页连接，无文本的页按空串处理，不进行 OCR。
    utf-8-sig 同时兼容带 BOM 与不带 BOM 的 UTF-8 文本。
    """
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    return path.read_text(encoding="utf-8-sig")


def index_documents(store, folder=ROOT / "data" / "knowledge"):
    """将目录中的 TXT、PDF 同步至知识集合，返回本次片段总数。

    先加载和分块，再用文件名加序号作为 ID 写入，最后删除本次不存在的旧片段。
    仅对专用知识集合调用，否则会清理其他用途的数据。
    操作不跨文件提供事务，途中失败可能留下部分已更新片段，可修复后重跑。
    """
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    splitter = RecursiveCharacterTextSplitter(chunk_size=200, chunk_overlap=20)
    # 这里按字符切分，重叠部分帮助保留分块边界附近的上下文。
    current = set()
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.suffix.lower() not in {".txt", ".pdf"}:
            continue
        chunks = splitter.split_text(read_text(path))
        if not chunks:
            raise ValueError(f"{path.name} 未提取到文本，请检查文件或先做 OCR")
        ids = [f"{path.name}:{i}" for i in range(len(chunks))]
        store.add_texts(chunks, ids=ids, metadatas=[{"source": path.name} for _ in ids])
        current.update(ids)
    if not current:
        raise ValueError("知识目录没有可用资料，未清空已有索引")
    stale = set(store.get()["ids"]) - current
    # 文件被删除、改名或内容缩短时，这些旧片段不应继续参与检索。
    if stale:
        store.delete(ids=list(stale))
    return len(current)
