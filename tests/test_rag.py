import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
from docx import Document as DocxDocument

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import rag


def make_docx(path: Path, body: str) -> None:
    doc = DocxDocument()
    doc.add_paragraph(body)
    doc.save(path)


def test_docx_extraction_and_chunk_storage_without_external_model(tmp_path, monkeypatch):
    source = tmp_path / "clinic-guide.docx"
    make_docx(source, "Clinic visiting hours are Monday through Friday, 9 AM to 5 PM.")

    class FakeEmbeddings:
        def embed_documents(self, texts):
            return [[1.0, 0, 0, 0, 0, 0, 0, 0] for _ in texts]

    monkeypatch.setattr(rag.settings, "rag_data_dir", str(tmp_path / "vectors"))
    monkeypatch.setattr(rag, "_components", lambda: (FakeEmbeddings(), None))
    count = rag.index_document(source, "doc-abc", "clinic-guide.docx")

    assert count == 1
    with rag._connection() as connection:
        row = connection.execute("SELECT source,page,content FROM rag_chunks WHERE document_id='doc-abc'").fetchone()
    assert row[0] == "clinic-guide.docx"
    assert row[1] == 1
    assert "Monday through Friday" in row[2]


def test_rag_answer_returns_retrieved_source_and_uses_external_llm_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(rag.settings, "llm_api_key", "test-key")
    monkeypatch.setattr(rag.settings, "llm_model", "test-model")
    monkeypatch.setattr(rag.settings, "embedding_api_key", "test-embedding-key")

    monkeypatch.setattr(rag.settings, "rag_data_dir", str(tmp_path / "vectors"))

    class FakeEmbeddings:
        def embed_documents(self, texts):
            return [[1.0, 0, 0, 0, 0, 0, 0, 0] for _ in texts]
        def embed_query(self, text):
            return [1.0, 0, 0, 0, 0, 0, 0, 0]

    class FakeLLM:
        def invoke(self, messages):
            assert "Open 9 AM to 5 PM weekdays." in messages[1].content
            return SimpleNamespace(content="The clinic is open from 9 AM to 5 PM on weekdays.")

    source = tmp_path / "hours.docx"
    make_docx(source, "Open 9 AM to 5 PM weekdays.")
    monkeypatch.setattr(rag, "_components", lambda: (FakeEmbeddings(), FakeLLM()))
    rag.index_document(source, "hours-doc", "hours.pdf")
    result = rag.answer("When is the clinic open?")

    assert result == {"text":"The clinic is open from 9 AM to 5 PM on weekdays.", "sources":["hours.pdf · p. 1"]}


def test_rag_refuses_answer_when_retrieval_is_below_threshold(tmp_path, monkeypatch):
    monkeypatch.setattr(rag.settings, "llm_api_key", "test-key")
    monkeypatch.setattr(rag.settings, "llm_model", "test-model")
    monkeypatch.setattr(rag.settings, "embedding_api_key", "test-embedding-key")

    monkeypatch.setattr(rag.settings, "rag_data_dir", str(tmp_path / "vectors"))

    class FakeEmbeddings:
        def embed_documents(self, texts):
            return [[1.0, 0, 0, 0, 0, 0, 0, 0] for _ in texts]
        def embed_query(self, text):
            return [-1.0, 0, 0, 0, 0, 0, 0, 0]

    class NeverCalled:
        def invoke(self, messages):
            pytest.fail("The LLM must not be called without relevant retrieved context")

    source = tmp_path / "other.docx"
    make_docx(source, "Unrelated")
    monkeypatch.setattr(rag, "_components", lambda: (FakeEmbeddings(), NeverCalled()))
    rag.index_document(source, "unrelated", "other.docx")
    assert rag.answer("A question unrelated to clinic knowledge") is None


def test_rag_is_disabled_without_credentials(monkeypatch):
    monkeypatch.setattr(rag.settings, "llm_api_key", "")
    monkeypatch.setattr(rag.settings, "embedding_api_key", "")
    assert rag.answer("clinic hours") is None


def test_reprocess_preserves_existing_vectors_on_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(rag.settings, "llm_api_key", "test-key")
    monkeypatch.setattr(rag.settings, "llm_model", "test-model")
    monkeypatch.setattr(rag.settings, "embedding_api_key", "test-embedding-key")
    monkeypatch.setattr(rag.settings, "rag_data_dir", str(tmp_path / "vectors"))

    class GoodEmbeddings:
        def embed_documents(self, texts):
            return [[1.0, 0, 0, 0, 0, 0, 0, 0] for _ in texts]

    class FailingEmbeddings:
        def embed_documents(self, texts):
            raise RuntimeError("Upstream embedding provider unavailable")

    source = tmp_path / "policy.docx"
    make_docx(source, "Original clinic policy text.")
    monkeypatch.setattr(rag, "_components", lambda: (GoodEmbeddings(), None))
    assert rag.index_document(source, "doc-reprocess", "policy.docx", replace=True) == 1

    make_docx(source, "Updated clinic policy text.")
    monkeypatch.setattr(rag, "_components", lambda: (FailingEmbeddings(), None))
    with pytest.raises(RuntimeError):
        rag.index_document(source, "doc-reprocess", "policy.docx", replace=True)

    # Existing indexed chunk must still be intact.
    with rag._connection() as connection:
        rows = connection.execute("SELECT content FROM rag_chunks WHERE document_id='doc-reprocess'").fetchall()
        vec_count = connection.execute("SELECT COUNT(*) FROM rag_vectors").fetchone()[0]
    assert len(rows) == 1
    assert "Original clinic policy text." in rows[0][0]
    assert vec_count == 1

    # Once provider recovers, replace swaps in the new chunk cleanly.
    monkeypatch.setattr(rag, "_components", lambda: (GoodEmbeddings(), None))
    assert rag.index_document(source, "doc-reprocess", "policy.docx", replace=True) == 1
    with rag._connection() as connection:
        rows = connection.execute("SELECT content FROM rag_chunks WHERE document_id='doc-reprocess'").fetchall()
        vec_count = connection.execute("SELECT COUNT(*) FROM rag_vectors").fetchone()[0]
    assert len(rows) == 1
    assert "Updated clinic policy text." in rows[0][0]
    assert vec_count == 1
