from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db, get_llm_manager
from app.core.exceptions import RAGIndexError, RAGRetrievalError
from app.rag.chunker import CodeChunker
from app.rag.indexer import RAGIndexer
from app.rag.retriever import RAGRetriever

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/rag")


class ChunkUploadRequest(BaseModel):
    source_file: str = Field(default="")
    content: str = Field(..., max_length=500_000)
    code_type: str = Field(default="python")


@router.post("/upload")
async def upload_doc(
    req: ChunkUploadRequest,
    db: AsyncSession = Depends(get_db),
):
    chunker = CodeChunker()
    indexer = RAGIndexer()  # reuses shared embedding provider
    # ast.parse() is CPU-intensive — run in thread to avoid blocking the event loop
    chunks = await asyncio.to_thread(chunker.chunk_file, req.source_file, req.content, req.code_type)
    chunk_dicts = [c.to_dict() for c in chunks]
    try:
        chunk_ids = await indexer.index_chunks(chunk_dicts, db)
        await db.commit()
    except Exception as e:
        await db.rollback()
        logger.exception("RAG upload failed")
        raise RAGIndexError(str(e))

    return {
        "code": 0,
        "msg": "success",
        "data": {
            "total": len(chunk_ids),
            "chunk_ids": chunk_ids,
        },
    }


@router.get("/search")
async def search(
    query: str = Query(...),
    top_n: int = Query(default=4),
    db: AsyncSession = Depends(get_db),
    llm=Depends(get_llm_manager),
):
    retriever = RAGRetriever(llm_manager=llm)
    try:
        results = await retriever.search(query, db, top_k=top_n)
    except Exception as e:
        logger.exception("RAG search failed")
        raise RAGRetrievalError(str(e))

    return {
        "code": 0,
        "msg": "success",
        "data": {
            "chunks": [
                {
                    "chunk_id": r["chunk_id"],
                    "source_file": r.get("source_file", ""),
                    "chunk_content": r["chunk_content"],
                    "code_type": r.get("code_type", ""),
                    "func_name": r.get("func_name", ""),
                    "relevance": r.get("relevance", 0),
                    "source": r.get("source", ""),
                }
                for r in results
            ],
            "total": len(results),
        },
    }
