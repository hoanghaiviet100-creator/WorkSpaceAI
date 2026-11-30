from typing import Any, Dict, List
from fastapi import APIRouter, File, HTTPException, UploadFile
from backend.core.schemas import DocumentImportUrlRequest, DocumentRenameRequest, DocumentSelectRequest
from backend.api.workspace import ScopedDocuments

router = APIRouter(prefix="/api/documents", tags=["Document Library"])


@router.get("", response_model=List[Dict[str, Any]])
@router.get("/", response_model=List[Dict[str, Any]], include_in_schema=False)
def get_documents(document_service: ScopedDocuments) -> List[Dict[str, Any]]:
    """
    GET /api/documents
    Retrieves the list of all documents with their metadata in the workspace.
    """
    return document_service.list_documents()


@router.post("/upload")
async def upload_document(document_service: ScopedDocuments, file: UploadFile = File(...)) -> Dict[str, Any]:
    """
    POST /api/documents/upload
    Uploads a PDF (with text layer) or TXT/MD file. Extracts paragraphs with line locators,
    computes SHA-256 hash, and performs automatic deduplication/versioning.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="Tên tệp không hợp lệ.")

    try:
        content_bytes = await file.read(10 * 1024 * 1024 + 1)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Không thể đọc tệp tải lên: {str(e)}")

    if len(content_bytes) > 10 * 1024 * 1024:
        raise HTTPException(413, "Upload limit is 10 MiB.")
    if not content_bytes:
        raise HTTPException(status_code=400, detail="Tệp tải lên rỗng.")

    try:
        result = document_service.ingest_file(file.filename, content_bytes)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi khi xử lý tài liệu: {str(e)}")


@router.delete("/{doc_id}")
def delete_document(document_service: ScopedDocuments, doc_id: str) -> Dict[str, Any]:
    """
    DELETE /api/documents/{doc_id}
    Deletes a document from the workspace repository and rebuilds search indices.
    """
    if doc_id not in document_service.repository.documents:
        raise HTTPException(404, "Source not found.")
    success = document_service.delete_document(doc_id)
    if not success:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy tài liệu '{doc_id}' để xóa.")

    return {
        "status": "DELETED",
        "doc_id": doc_id,
        "message": f"Tài liệu '{doc_id}' đã được xóa thành công khỏi thư viện.",
    }


@router.post("/select")
def select_documents(document_service: ScopedDocuments, req: DocumentSelectRequest) -> Dict[str, Any]:
    """
    POST /api/documents/select
    Sets the active/selected documents for subsequent queries.
    """
    try:
        document_service.set_selected_documents(req.selected_doc_ids)
    except KeyError as exc:
        raise HTTPException(404, "Source not found in this workspace.") from exc
    return {
        "status": "SELECTION_UPDATED",
        "selected_doc_ids": req.selected_doc_ids,
        "active_count": len(req.selected_doc_ids),
    }


@router.patch("/{doc_id}")
def rename_document(document_service: ScopedDocuments, doc_id: str, req: DocumentRenameRequest) -> Dict[str, Any]:
    """
    PATCH /api/documents/{doc_id}
    Renames an existing document in the workspace library.
    """
    if doc_id not in document_service.repository.documents:
        raise HTTPException(404, "Source not found.")
    updated = document_service.rename_document(doc_id, req.name)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy tài liệu '{doc_id}' để đổi tên.")
    return updated


@router.post("/import-url")
def import_document_url(document_service: ScopedDocuments, req: DocumentImportUrlRequest) -> Dict[str, Any]:
    """
    POST /api/documents/import-url
    Imports web reference link as a document in the library.
    """
    return document_service.import_url(req.url, req.title)


@router.get("/{doc_id}/pages/{page}")
def get_document_page(document_service: ScopedDocuments, doc_id: str, page: int) -> Dict[str, Any]:
    """
    GET /api/documents/{doc_id}/pages/{page}
    Retrieves full raw text and line count of a specific document page for citation highlighting.
    """
    if doc_id not in document_service.repository.documents:
        raise HTTPException(404, "Source not found.")
    page_data = document_service.get_document_page(doc_id, page)
    if not page_data:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy trang {page} của tài liệu '{doc_id}'.")
    return page_data
