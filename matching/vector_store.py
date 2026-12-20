"""
Персистентное векторное хранилище в PostgreSQL (`ai_staffing.document_embeddings`).

Поддерживает расширение `pgvector` (`vector(1024)` + оператор `<=>`), а при его
отсутствии на сервере PostgreSQL автоматически использует нативный массив
`double precision[]` с расчётом косинусного сходства в памяти.
"""
import hashlib
import logging
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from django.conf import settings
from django.db import connection, transaction

logger = logging.getLogger(__name__)

_PGVECTOR_AVAILABLE: Optional[bool] = None
_TABLE_READY: bool = False


def is_pgvector_available() -> bool:
    """Проверяет, установлено ли расширение `vector` (pgvector) в PostgreSQL."""
    global _PGVECTOR_AVAILABLE
    if _PGVECTOR_AVAILABLE is not None:
        return _PGVECTOR_AVAILABLE
    if connection.vendor != 'postgresql':
        _PGVECTOR_AVAILABLE = False
        return False
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector';")
            _PGVECTOR_AVAILABLE = cursor.fetchone() is not None
    except Exception:
        _PGVECTOR_AVAILABLE = False
    return _PGVECTOR_AVAILABLE


def ensure_vector_table() -> bool:
    """Создаёт `ai_staffing.document_embeddings` при первом обращении (идемпотентно)."""
    global _TABLE_READY
    if _TABLE_READY:
        return True
    if connection.vendor != 'postgresql':
        return False
    try:
        use_pgvector = is_pgvector_available()
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("CREATE SCHEMA IF NOT EXISTS ai_staffing;")
                if use_pgvector:
                    cursor.execute("CREATE EXTENSION IF NOT EXISTS vector;")
                    col_type = "vector(1024)"
                else:
                    col_type = "double precision[]"
                cursor.execute(f"""
                    CREATE TABLE IF NOT EXISTS ai_staffing.document_embeddings (
                        entity_type VARCHAR(64) NOT NULL,
                        entity_id VARCHAR(64) NOT NULL,
                        model_name VARCHAR(128) NOT NULL,
                        content_hash VARCHAR(64) NOT NULL,
                        embedding {col_type} NOT NULL,
                        dimensions INTEGER NOT NULL DEFAULT 1024,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        PRIMARY KEY (entity_type, entity_id, model_name)
                    );
                """)
                if use_pgvector:
                    cursor.execute("""
                        CREATE INDEX IF NOT EXISTS idx_doc_embeddings_hnsw
                        ON ai_staffing.document_embeddings
                        USING hnsw (embedding vector_cosine_ops);
                    """)
        _TABLE_READY = True
        return True
    except Exception as exc:
        logger.warning("Не удалось инициализировать ai_staffing.document_embeddings: %s", exc)
        return False


def content_sha256(text: str) -> str:
    return hashlib.sha256((text or '').encode('utf-8')).hexdigest()


def _parse_pg_vector(val) -> Optional[List[float]]:
    if val is None:
        return None
    if isinstance(val, (list, tuple)):
        return [float(x) for x in val]
    if isinstance(val, str):
        stripped = val.strip().lstrip('[').rstrip(']')
        if not stripped:
            return []
        return [float(x) for x in stripped.split(',')]
    return None


def get_or_create_embeddings(
    items: Sequence[Tuple[str, str, str]],
    model_name: Optional[str] = None,
) -> Dict[str, List[float]]:
    """
    Возвращает эмбеддинги для списка `(entity_type, entity_id, text)`.
    Сначала читает актуальные (по `content_hash`) векторы из PostgreSQL,
    для недостающих вызывает `matching.ai.embedding_batch` и сохраняет в БД.
    """
    if not items:
        return {}
    model = model_name or getattr(settings, 'OLLAMA_EMBED_MODEL', 'qwen3-embedding:0.6b')
    result: Dict[str, List[float]] = {}
    table_ok = ensure_vector_table()

    hashed_items = [(etype, str(eid), text[:1500], content_sha256(text[:1500])) for etype, eid, text in items]

    if table_ok:
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    by_type: Dict[str, List[str]] = {}
                    for etype, eid, _, _ in hashed_items:
                        by_type.setdefault(etype, []).append(eid)
                    cached: Dict[Tuple[str, str], Tuple[str, List[float]]] = {}
                    for etype, eids in by_type.items():
                        cursor.execute(
                            """
                            SELECT entity_id, content_hash, embedding
                            FROM ai_staffing.document_embeddings
                            WHERE entity_type = %s AND model_name = %s AND entity_id = ANY(%s);
                            """,
                            [etype, model, eids],
                        )
                        for row_eid, row_hash, row_vec in cursor.fetchall():
                            parsed = _parse_pg_vector(row_vec)
                            if parsed:
                                cached[(etype, str(row_eid))] = (row_hash, parsed)
                    for etype, eid, _, chash in hashed_items:
                        hit = cached.get((etype, eid))
                        if hit and hit[0] == chash:
                            result[eid] = hit[1]
        except Exception as exc:
            logger.debug("Ошибка чтения кэша vector_store: %s", exc)

    missing = [item for item in hashed_items if item[1] not in result]
    if not missing:
        return result

    from matching.ai import embedding_batch
    vectors = embedding_batch([m[2] for m in missing])
    if not vectors or len(vectors) != len(missing):
        return result

    use_pgvector = is_pgvector_available()
    for (etype, eid, _, chash), vec in zip(missing, vectors):
        vec_list = [float(x) for x in vec]
        result[eid] = vec_list
        if table_ok:
            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        vec_param = f"[{','.join(str(x) for x in vec_list)}]" if use_pgvector else vec_list
                        cast_expr = "%s::vector" if use_pgvector else "%s::double precision[]"
                        cursor.execute(
                            f"""
                            INSERT INTO ai_staffing.document_embeddings
                                (entity_type, entity_id, model_name, content_hash, embedding, dimensions, updated_at)
                            VALUES (%s, %s, %s, %s, {cast_expr}, %s, NOW())
                            ON CONFLICT (entity_type, entity_id, model_name) DO UPDATE SET
                                content_hash = EXCLUDED.content_hash,
                                embedding = EXCLUDED.embedding,
                                dimensions = EXCLUDED.dimensions,
                                updated_at = NOW();
                            """,
                            [etype, eid, model, chash, vec_param, len(vec_list)],
                        )
            except Exception as exc:
                logger.debug("Ошибка записи в vector_store (%s/%s): %s", etype, eid, exc)

    return result
