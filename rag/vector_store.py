"""显式建库。用来源和分块序号定位片段，不再维护外部 MD5 清单。"""
from pathlib import Path

from config import ROOT


def open_store(name, embedding, directory=ROOT / ".runtime" / "chroma"):
    from chromadb.config import Settings
    from langchain_chroma import Chroma

    return Chroma(collection_name=name, embedding_function=embedding,
                  persist_directory=str(directory),
                  client_settings=Settings(anonymized_telemetry=False, is_persistent=True))


def read_text(path: Path):
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    return path.read_text(encoding="utf-8-sig")


def index_documents(store, folder=ROOT / "data" / "knowledge"):
    """仅对知识集合调用。重复导入覆盖同一 ID，成功后清理过期片段。"""
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    splitter = RecursiveCharacterTextSplitter(chunk_size=200, chunk_overlap=20)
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
    if stale:
        store.delete(ids=list(stale))
    return len(current)
