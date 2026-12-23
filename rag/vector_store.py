"""显式建库。用来源和分块序号定位片段，不再维护外部 MD5 清单。"""
from pathlib import Path

from config import ROOT


def open_store(name, embedding, directory=ROOT / ".runtime" / "chroma"):
    """打开或创建一个持久化 Chroma 集合并返回操作对象。

    name 区分知识与偏好集合，embedding 负责嵌入和查询向量化，
    directory 指定本地数据库目录。不同 Embedding 身份会用独立物理集合，
    防止旧模型向量与新模型混用；旧集合保留不删除。
    """
    from chromadb.config import Settings
    from langchain_chroma import Chroma

    from rag.vector_index import resolve_collection_name

    persist_directory = str(directory)
    collection_name = resolve_collection_name(name, embedding, directory)
    client_settings = Settings(anonymized_telemetry=False, is_persistent=True)
    return Chroma(
        collection_name=collection_name,
        embedding_function=embedding,
        persist_directory=persist_directory,
        client_settings=client_settings,
    )


def read_text(path: Path):
    """读取文本型 PDF 或 UTF-8 文件，返回纯文本字符串。

    PDF 按页连接，无文本的页按空串处理，不进行 OCR。
    utf-8-sig 同时兼容带 BOM 与不带 BOM 的 UTF-8 文本。
    """
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(path)
        page_texts = []
        for page in reader.pages:
            page_text = page.extract_text()
            # 无文本的页保留为空串，连接时仍能体现原有页序。
            if not page_text:
                page_text = ""
            page_texts.append(page_text)
        return "\n".join(page_texts)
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
    current_ids = set()
    for path in sorted(folder.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".txt", ".pdf"}:
            continue

        text = read_text(path)
        chunks = splitter.split_text(text)
        if not chunks:
            raise ValueError(f"{path.name} 未提取到文本，请检查文件或先做 OCR")

        # 用文件名和分块序号组成稳定 ID，重复建库时可以覆盖同名片段。
        ids = []
        metadatas = []
        for index in range(len(chunks)):
            chunk_id = f"{path.name}:{index}"
            ids.append(chunk_id)
            metadatas.append({"source": path.name})
        store.add_texts(chunks, ids=ids, metadatas=metadatas)
        current_ids.update(ids)

    if not current_ids:
        raise ValueError("知识目录没有可用资料，未清空已有索引")

    stored = store.get()
    existing_ids = set(stored["ids"])
    stale_ids = existing_ids - current_ids
    # 文件被删除、改名或内容缩短时，这些旧片段不应继续参与检索。
    if stale_ids:
        store.delete(ids=list(stale_ids))
    return len(current_ids)