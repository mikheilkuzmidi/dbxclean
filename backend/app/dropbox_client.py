"""Dropbox API client wrapper"""

from threading import local

import dropbox
from dropbox.exceptions import ApiError, AuthError
from typing import List, Optional, Dict, Any
import io
from PIL import Image
import hashlib
from .config import settings


class DropboxRequestError(RuntimeError):
    """Safe to return to the UI and persist in job and recovery records."""


_worker = local()


class DropboxClient:
    """Wrapper for Dropbox API with file analysis capabilities"""

    def __init__(self, access_token: Optional[str] = None):
        self._credentials = settings.dropbox_credentials(access_token)

    @property
    def dbx(self) -> dropbox.Dropbox:
        """Reuse the SDK's token and session without sharing sessions across threads."""
        if getattr(_worker, "credentials", None) != self._credentials:
            _worker.client = dropbox.Dropbox(**self._credentials)
            _worker.credentials = self._credentials
        return _worker.client

    @staticmethod
    def _call(method, *args, **kwargs):
        # SDK failures can contain OAuth response bodies or request headers.
        # Preserve typed route errors for path checks, never echo transport data.
        try:
            return method(*args, **kwargs)
        except ApiError:
            raise
        except AuthError:
            raise DropboxRequestError(
                "Dropbox authentication failed. Check permissions or reauthorize the app."
            ) from None
        except Exception:
            raise DropboxRequestError(
                "Dropbox request failed. Check the connection and Dropbox credentials."
            ) from None

    def verify_connection(self) -> Dict[str, Any]:
        """Verify Dropbox connection and return account info"""
        try:
            account = self._call(self.dbx.users_get_current_account)
            return {
                "connected": True,
                "account_id": account.account_id,
                "name": account.name.display_name,
                "email": account.email,
            }
        except DropboxRequestError as exc:
            return {"connected": False, "error": str(exc)}
        except ApiError:
            return {"connected": False, "error": "Unable to read the Dropbox account."}

    def list_folder(self, path: str = "", recursive: bool = False) -> List[Dict[str, Any]]:
        """List files in a folder"""
        return list(self.iter_folder(path, recursive=recursive))

    def iter_folder(self, path: str = "", recursive: bool = False):
        """Yield Dropbox metadata page by page without retaining the listing."""
        try:
            result = self._call(self.dbx.files_list_folder, path, recursive=recursive)

            while True:
                for entry in result.entries:
                    yield self._parse_entry(entry)

                if not result.has_more:
                    break

                result = self._call(self.dbx.files_list_folder_continue, result.cursor)

        except ApiError:
            raise DropboxRequestError("Dropbox error listing folder.") from None

    def _parse_entry(self, entry) -> Dict[str, Any]:
        """Parse Dropbox metadata entry"""
        data = {
            "name": entry.name,
            "path": entry.path_display,
            "id": entry.id if hasattr(entry, 'id') else None,
        }

        if isinstance(entry, dropbox.files.FileMetadata):
            data.update({
                "type": "file",
                "size": entry.size,
                "modified": entry.client_modified.isoformat() if entry.client_modified else None,
                "content_hash": entry.content_hash,
                "rev": entry.rev,
                "is_downloadable": True,
            })
        elif isinstance(entry, dropbox.files.FolderMetadata):
            data.update({
                "type": "folder",
                "is_downloadable": False,
            })

        return data

    def download_file(self, path: str) -> bytes:
        """Download file content"""
        try:
            _, response = self._call(self.dbx.files_download, path)
            return response.content
        except ApiError:
            raise DropboxRequestError("Dropbox error downloading file.") from None

    def download_file_partial(self, path: str, start: int = 0, length: int = 1024 * 1024) -> bytes:
        """Download partial file content (for large files)"""
        try:
            headers = dropbox.build_range_headers((start, start + length - 1))
            _, response = self._call(self.dbx.files_download, path, extra_headers=headers)
            return response.content
        except ApiError:
            raise DropboxRequestError("Dropbox error downloading file.") from None

    def get_thumbnail(self, path: str, size: str = "w128h128") -> Optional[bytes]:
        """Get thumbnail for an image file"""
        try:
            # size options: w32h32, w64h64, w128h128, w256h256, w480h320, w640h480, w960h640, w1024h768, w2048h1536
            _, response = self._call(
                self.dbx.files_get_thumbnail_v2,
                dropbox.files.PathOrLink.path(path),
                format=dropbox.files.ThumbnailFormat.jpeg,
                size=getattr(dropbox.files.ThumbnailSize, size),
            )
            return response.content
        except ApiError:
            return None

    def is_image(self, filename: str) -> bool:
        """Check if file is an image based on extension"""
        image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tiff', '.webp', '.heic'}
        return any(filename.lower().endswith(ext) for ext in image_extensions)

    def get_file_metadata(self, path: str) -> Dict[str, Any]:
        """Get detailed file metadata"""
        try:
            metadata = self._call(self.dbx.files_get_metadata, path)
            return self._parse_entry(metadata)
        except ApiError:
            raise DropboxRequestError("Dropbox error getting metadata.") from None

    def path_exists(self, path: str) -> bool:
        try:
            self._call(self.dbx.files_get_metadata, path)
            return True
        except ApiError as exc:
            error = exc.error
            if error.is_path() and error.get_path().is_not_found():
                return False
            raise DropboxRequestError("Could not check the Dropbox path.") from None

    def delete_file(self, path: str, rev: str) -> bool:
        """Only move the reviewed revision into Dropbox Deleted files."""
        if not rev:
            raise ValueError("Missing Dropbox revision. Scan the file again.")
        try:
            self._call(self.dbx.files_delete_v2, path, parent_rev=rev)
            return True
        except ApiError:
            raise DropboxRequestError("Dropbox error deleting file.") from None

    def restore_file(self, path: str, rev: str) -> Dict[str, Any]:
        """Restore a recorded revision from Dropbox Deleted files."""
        try:
            return self._parse_entry(self._call(self.dbx.files_restore, path, rev))
        except ApiError:
            raise DropboxRequestError("Dropbox error restoring file.") from None

    def move_file(self, from_path: str, to_path: str) -> bool:
        """Move/rename a file in Dropbox"""
        try:
            self._call(self.dbx.files_move_v2, from_path, to_path, autorename=False)
            return True
        except ApiError:
            raise DropboxRequestError("Dropbox error moving file.") from None

    def get_image_for_analysis(self, path: str, max_size_mb: Optional[int] = None) -> Optional[Image.Image]:
        """Download and open image for analysis (with size limit)"""
        try:
            # First check file size
            metadata = self.get_file_metadata(path)
            if not metadata.get('is_downloadable'):
                return None

            file_size = metadata.get('size', 0)
            max_size = (max_size_mb or settings.max_file_size_mb) * 1024 * 1024

            if file_size > max_size:
                # For large files, try to get thumbnail instead
                thumb_data = self.get_thumbnail(path, "w2048h1536")
                if thumb_data:
                    return Image.open(io.BytesIO(thumb_data))
                return None

            # Download full file
            file_data = self.download_file(path)
            return Image.open(io.BytesIO(file_data))
        except Exception as e:
            print(f"Error loading image {path}: {str(e)}")
            return None

    def compute_local_hash(self, content: bytes) -> str:
        """Compute Dropbox-style content hash"""
        block_size = 4 * 1024 * 1024  # 4MB blocks
        hash_digest = hashlib.sha256()

        for i in range(0, len(content), block_size):
            block = content[i:i + block_size]
            hash_digest.update(hashlib.sha256(block).digest())

        return hash_digest.hexdigest()
