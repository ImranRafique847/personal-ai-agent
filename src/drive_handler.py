"""Google Drive API handler — upload, search, delete, summarize files."""

import io
import logging
from typing import Optional, List, Dict, Any

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload, MediaIoBaseDownload

logger = logging.getLogger(__name__)

# MIME types we can extract text from for summarization
_TEXT_MIME_TYPES = {
    "text/plain",
    "application/vnd.google-apps.document",  # Google Docs
}


class DriveHandler:
    """Handle Google Drive API operations."""

    def __init__(self, credentials):
        self.service = build("drive", "v3", credentials=credentials, cache_discovery=False)

    def upload_file(
        self,
        file_data: bytes,
        filename: str,
        folder_id: Optional[str] = None,
        mime_type: str = "application/octet-stream",
    ) -> Optional[str]:
        """Upload a file to Google Drive.

        Args:
            file_data: File bytes
            filename: Name to give the file in Drive
            folder_id: Optional parent folder ID
            mime_type: MIME type of the file

        Returns:
            File ID if successful, None otherwise
        """
        try:
            metadata: Dict[str, Any] = {"name": filename}
            if folder_id:
                metadata["parents"] = [folder_id]

            media = MediaIoBaseUpload(io.BytesIO(file_data), mimetype=mime_type, resumable=True)
            file = self.service.files().create(
                body=metadata, media_body=media, fields="id, name, webViewLink"
            ).execute()

            logger.info(f"Uploaded '{filename}' → ID: {file['id']}")
            return file.get("id")

        except HttpError as e:
            logger.error(f"Drive upload error: {e}")
            return None

    def search_files(self, keyword: str, max_results: int = 10) -> List[Dict[str, Any]]:
        """Search Drive files where the title contains a keyword.

        Args:
            keyword: Search term to match against file names
            max_results: Max results to return

        Returns:
            List of file dicts: id, name, mimeType, createdTime, webViewLink
        """
        try:
            # 'name contains' is case-insensitive in Drive API
            query = f"name contains '{keyword}' and trashed=false"
            results = self.service.files().list(
                q=query,
                spaces="drive",
                fields="files(id, name, mimeType, createdTime, webViewLink)",
                pageSize=max_results,
                orderBy="createdTime desc",
            ).execute()

            files = results.get("files", [])
            logger.info(f"Found {len(files)} files matching '{keyword}'")
            return files

        except HttpError as e:
            logger.error(f"Drive search error: {e}")
            return []

    def search_files_by_query(self, drive_query: str, max_results: int = 20) -> List[Dict[str, Any]]:
        """Search Drive files using a raw Drive API query string.

        Supports any valid Drive API query:
        - sharedWithMe=true
        - mimeType contains 'image/'
        - mimeType='application/pdf'
        - starred=true
        - modifiedTime > '2026-01-01T00:00:00'

        Args:
            drive_query: Valid Drive API query string
            max_results: Max results to return

        Returns:
            List of file dicts
        """
        try:
            # Always exclude trash
            if "trashed" not in drive_query:
                drive_query += " and trashed=false"

            results = self.service.files().list(
                q=drive_query,
                spaces="drive",
                fields="files(id, name, mimeType, createdTime, webViewLink, sharingUser)",
                pageSize=max_results,
                orderBy="createdTime desc",
            ).execute()

            files = results.get("files", [])
            logger.info(f"Found {len(files)} files for query: {drive_query}")
            return files

        except HttpError as e:
            logger.error(f"Drive query error: {e}")
            return []

    def delete_file_by_name(self, filename: str, folder_id: Optional[str] = None) -> Dict[str, Any]:
        """Find and permanently delete a file by name.

        Args:
            filename: Exact file name to delete
            folder_id: Optional folder to narrow the search

        Returns:
            Result dict with success status
        """
        try:
            query = f"name='{filename}' and trashed=false"
            if folder_id:
                query += f" and '{folder_id}' in parents"

            results = self.service.files().list(
                q=query, spaces="drive", fields="files(id, name)", pageSize=5
            ).execute()

            files = results.get("files", [])
            if not files:
                return {"success": False, "message": f"No file named '{filename}' found in Drive."}

            # Delete the first match
            file_id = files[0]["id"]
            self.service.files().delete(fileId=file_id).execute()
            logger.info(f"Deleted file '{filename}' (ID: {file_id})")
            return {"success": True, "message": f"File '{filename}' deleted from Drive."}

        except HttpError as e:
            logger.error(f"Drive delete error: {e}")
            return {"success": False, "error": str(e)}

    def get_last_added_file(self) -> Optional[Dict[str, Any]]:
        """Get the most recently added file in Drive.

        Returns:
            File dict with id, name, mimeType, createdTime, webViewLink
        """
        try:
            results = self.service.files().list(
                q="trashed=false",
                spaces="drive",
                fields="files(id, name, mimeType, createdTime, webViewLink)",
                pageSize=1,
                orderBy="createdTime desc",
            ).execute()

            files = results.get("files", [])
            return files[0] if files else None

        except HttpError as e:
            logger.error(f"Drive list error: {e}")
            return None

    def get_file_text_content(self, file_id: str, mime_type: str) -> Optional[str]:
        """Download and return text content of a Drive file.

        Supports plain text, Google Docs, and PDF files.

        Args:
            file_id: Drive file ID
            mime_type: MIME type of the file

        Returns:
            Text content string or None
        """
        try:
            buffer = io.BytesIO()

            if mime_type == "application/vnd.google-apps.document":
                # Export Google Doc as plain text
                request = self.service.files().export_media(
                    fileId=file_id, mimeType="text/plain"
                )
                downloader = MediaIoBaseDownload(buffer, request)
                done = False
                while not done:
                    _, done = downloader.next_chunk()
                return buffer.getvalue().decode("utf-8", errors="replace")

            elif mime_type == "application/pdf":
                # Download PDF then extract text with pypdf
                request = self.service.files().get_media(fileId=file_id)
                downloader = MediaIoBaseDownload(buffer, request)
                done = False
                while not done:
                    _, done = downloader.next_chunk()
                buffer.seek(0)
                try:
                    from pypdf import PdfReader
                    reader = PdfReader(buffer)
                    pages = []
                    for page in reader.pages:
                        text = page.extract_text()
                        if text:
                            pages.append(text)
                    return "\n\n".join(pages) if pages else None
                except Exception as e:
                    logger.error(f"PDF extraction error: {e}")
                    return None

            elif mime_type in ("application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                               "application/msword"):
                # Download DOCX and extract text with python-docx
                request = self.service.files().get_media(fileId=file_id)
                downloader = MediaIoBaseDownload(buffer, request)
                done = False
                while not done:
                    _, done = downloader.next_chunk()
                buffer.seek(0)
                try:
                    from docx import Document
                    doc = Document(buffer)
                    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
                    return "\n\n".join(paragraphs) if paragraphs else None
                except Exception as e:
                    logger.error(f"DOCX extraction error: {e}")
                    return None

            elif mime_type in _TEXT_MIME_TYPES or mime_type.startswith("text/"):
                request = self.service.files().get_media(fileId=file_id)
                downloader = MediaIoBaseDownload(buffer, request)
                done = False
                while not done:
                    _, done = downloader.next_chunk()
                return buffer.getvalue().decode("utf-8", errors="replace")

            else:
                return None

        except HttpError as e:
            logger.error(f"Drive download error: {e}")
            return None

    def get_pdf_text_batch(self, file_ids: list, max_chars_per_file: int = 3000) -> list:
        """Extract text from multiple PDF/text files in batch.

        Args:
            file_ids: List of Drive file IDs
            max_chars_per_file: Max characters to extract per file (for speed)

        Returns:
            List of dicts: {id, name, mime_type, text, error}
        """
        results = []
        for fid in file_ids:
            try:
                # Get file metadata
                meta = self.service.files().get(
                    fileId=fid,
                    fields="id, name, mimeType"
                ).execute()
                mime = meta.get("mimeType", "")
                name = meta.get("name", "")

                content = self.get_file_text_content(fid, mime)
                results.append({
                    "id": fid,
                    "name": name,
                    "mime_type": mime,
                    "text": (content or "")[:max_chars_per_file],
                    "readable": bool(content),
                    "error": None if content else "Could not extract text"
                })
            except Exception as e:
                results.append({
                    "id": fid, "name": "", "mime_type": "",
                    "text": "", "readable": False, "error": str(e)
                })
        return results

    def make_file_public(self, file_id: str) -> Optional[str]:
        """Make a Drive file publicly accessible and return shareable link.

        Args:
            file_id: Drive file ID

        Returns:
            Public shareable link or None
        """
        try:
            # Set permission to anyone with link can view
            self.service.permissions().create(
                fileId=file_id,
                body={"type": "anyone", "role": "reader"},
                fields="id"
            ).execute()

            # Get the shareable link
            file = self.service.files().get(
                fileId=file_id,
                fields="webViewLink, name"
            ).execute()

            link = file.get("webViewLink", "").split("?")[0]
            logger.info(f"Made file {file_id} public: {link}")
            return link, file.get("name", "")

        except HttpError as e:
            logger.error(f"Make public error: {e}")
            return None, None

    def list_folders(self, parent_id: Optional[str] = None, max_results: int = 50) -> List[Dict[str, Any]]:
        """List all folders in Drive or inside a specific folder.

        Args:
            parent_id: Optional parent folder ID (None = root level)
            max_results: Max folders to return

        Returns:
            List of folder dicts: id, name, createdTime, webViewLink
        """
        try:
            query = "mimeType='application/vnd.google-apps.folder' and trashed=false"
            if parent_id:
                query += f" and '{parent_id}' in parents"

            results = self.service.files().list(
                q=query,
                spaces="drive",
                fields="files(id, name, createdTime, webViewLink)",
                pageSize=max_results,
                orderBy="name"
            ).execute()

            return results.get("files", [])

        except HttpError as e:
            logger.error(f"Drive list folders error: {e}")
            return []

    def find_folder_by_name(self, folder_name: str) -> Optional[Dict]:
        """Find a folder by name (case-insensitive) and return its metadata."""
        try:
            # Try exact match first
            query = f"name = '{folder_name}' and mimeType = 'application/vnd.google-apps.folder' and trashed=false"
            results = self.service.files().list(
                q=query,
                spaces="drive",
                fields="files(id, name, webViewLink)",
                pageSize=5
            ).execute()
            files = results.get("files", [])
            if files:
                return files[0]

            # Try case-insensitive contains search
            query2 = f"name contains '{folder_name}' and mimeType = 'application/vnd.google-apps.folder' and trashed=false"
            results2 = self.service.files().list(
                q=query2,
                spaces="drive",
                fields="files(id, name, webViewLink)",
                pageSize=10
            ).execute()
            files2 = results2.get("files", [])
            if files2:
                # Find best match — prefer exact case-insensitive match
                for f in files2:
                    if f["name"].lower() == folder_name.lower():
                        return f
                # Return first result if no exact match
                return files2[0]

            return None
        except HttpError as e:
            logger.error(f"Drive find folder error: {e}")
            return None

    def list_files(self, folder_id: Optional[str] = None, max_results: int = 10) -> List[Dict[str, Any]]:
        """List files in Drive or a specific folder.

        Args:
            folder_id: Optional folder ID to list from
            max_results: Max files to return

        Returns:
            List of file dicts
        """
        try:
            query = "trashed=false"
            if folder_id:
                query += f" and '{folder_id}' in parents"

            results = self.service.files().list(
                q=query,
                spaces="drive",
                fields="files(id, name, mimeType, createdTime, webViewLink)",
                pageSize=max_results,
                orderBy="createdTime desc",
            ).execute()

            return results.get("files", [])

        except HttpError as e:
            logger.error(f"Drive list error: {e}")
            return []

    def create_folder(self, folder_name: str, parent_id: Optional[str] = None) -> Optional[str]:
        """Create a folder in Drive."""
        try:
            metadata: Dict[str, Any] = {
                "name": folder_name,
                "mimeType": "application/vnd.google-apps.folder",
            }
            if parent_id:
                metadata["parents"] = [parent_id]

            folder = self.service.files().create(body=metadata, fields="id").execute()
            return folder.get("id")

        except HttpError as e:
            logger.error(f"Drive create folder error: {e}")
            return None
