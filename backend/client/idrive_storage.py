"""
iDrive e2 S3-compatible storage client for document management.

Provides simple interface for uploading and deleting proposal documents.
Thread-safe singleton pattern with RLock.
"""

import hashlib
import mimetypes
import os
import shutil
import tempfile
import time

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import ClientError
import threading
from typing import Optional
from app.settings import settings


# Every file over 64 KB is fetched in 64 KB pieces over up to 64 connections at once. The store
# gives each connection about 10 KB/s (measured 2027-01-01: 512 KB took 42 s on one connection,
# while the same machine pulled 6 MB/s from elsewhere), so speed comes only from the number of
# connections, and a small piece is what lets a 0.6 MB file use several of them: it took 134 s
# in one piece and about 10 s in pieces.
_DOWNLOAD = TransferConfig(multipart_threshold=64 * 1024, multipart_chunksize=64 * 1024,
                           max_concurrency=64, use_threads=True)
_KEEP_SECONDS = 24 * 3600


class IDriveStorage:
    """
    S3-compatible storage client for iDrive e2.

    Manages document uploads and deletions with organized folder structure:
    user_id/proposal_id/filename.pdf

    Thread-safe with internal locking for concurrent operations.
    """

    def __init__(self):
        """Initialize S3 client with iDrive e2 credentials and thread lock."""
        # Extract region from endpoint URL (e.g. "us-west-1" from
        # "https://s3.us-west-1.idrivee2.com") — required for SigV4.
        endpoint = settings.IDRIVE_E2_ENDPOINT
        region = endpoint.split("//")[-1].split(".")[1] if endpoint else "us-east-1"

        self.s3 = boto3.client(
            's3',
            endpoint_url=endpoint,
            aws_access_key_id=settings.IDRIVE_E2_ACCESS_KEY,
            aws_secret_access_key=settings.IDRIVE_E2_SECRET_KEY,
            region_name=region,
            # Timeouts are load-bearing: without them a dead socket
            # mid-transfer wedges the Celery worker indefinitely (observed:
            # download stalled at 82%, task silent for 10+ min). read_timeout
            # fires when NO bytes arrive for that window; retries reconnect.
            config=Config(
                signature_version="s3v4",
                connect_timeout=10,
                read_timeout=60,
                retries={"max_attempts": 3, "mode": "standard"},
                max_pool_connections=96,  # a file is fetched over many connections (_DOWNLOAD)
            ),
        )
        self.bucket = settings.IDRIVE_E2_BUCKET
        self._lock = threading.RLock()  # Thread lock for concurrent operations
        # Downloads kept for reuse (see download_document).
        # One fixed folder, not a new one per process: a worker that restarts (a deploy, a
        # crash) keeps what it had already fetched instead of paying the slow store again.
        self._cache_dir = os.path.join(tempfile.gettempdir(), "collecct_idrive_cache")
        os.makedirs(self._cache_dir, exist_ok=True)
        self._key_locks: dict[str, threading.Lock] = {}

    def upload_document(
        self,
        file_path: str,
        user_id: str,
        proposal_id: str,
        filename: str
    ) -> tuple[str, str]:
        """
        Upload a document to iDrive e2 storage (thread-safe).

        Args:
            file_path: Local path to the file to upload
            user_id: User's MongoDB ObjectId (as string)
            proposal_id: Proposal's MongoDB ObjectId (as string)
            filename: Original filename (e.g., "solicitation.pdf")

        Returns:
            Tuple of (presigned_url, object_key)
            - presigned_url: Pre-signed URL valid for 7 days
            - object_key: S3 object key for deletion (user_id/proposal_id/filename)

        Raises:
            ClientError: If upload fails
        """
        # Object key pattern: user_id/proposal_id/filename.pdf
        object_key = f"{user_id}/{proposal_id}/{filename}"

        with self._lock:
            try:
                # SET THE REAL CONTENT TYPE. Without ExtraArgs every object is served as
                # `binary/octet-stream`, and the inline preview silently dies: the Office
                # Online and Google Docs viewers sniff Content-Type to decide how to render,
                # see "unknown binary", and refuse — so the modal fell through both viewers
                # and showed "Preview isn't available for this document" for every .docx we
                # ever generated. The bytes were always fine; only the header was wrong.
                ctype, _ = mimetypes.guess_type(filename)
                extra = {"ContentType": ctype} if ctype else None
                self.s3.upload_file(file_path, self.bucket, object_key, ExtraArgs=extra)

                # Generate pre-signed URL (7 days expiration - maximum allowed)
                presigned_url = self.get_presigned_url(object_key)

                return presigned_url, object_key

            except ClientError as e:
                print(f"Error uploading {filename} to iDrive e2: {e}")
                raise

    def get_presigned_url(self, object_key: str, expiration: int = 604800) -> str:
        """
        Generate a pre-signed URL for secure access to a document.

        Args:
            object_key: S3 object key (e.g., "user_id/proposal_id/filename.pdf")
            expiration: URL expiration in seconds (default: 604800 = 7 days, max allowed)

        Returns:
            Pre-signed URL string valid for the specified duration

        Raises:
            ClientError: If URL generation fails
        """
        with self._lock:
            try:
                url = self.s3.generate_presigned_url(
                    'get_object',
                    Params={
                        'Bucket': self.bucket,
                        'Key': object_key
                    },
                    ExpiresIn=expiration  # 7 days maximum
                )
                return url
            except ClientError as e:
                print(f"Error generating pre-signed URL for {object_key}: {e}")
                raise

    def download_document(self, object_key: str, local_path: str) -> bool:
        """
        Download a document from iDrive e2 to local path.

        Three things here are load-bearing (2027-01-01: four writers of one bid all stopped for
        good while fetching the same 13 MB library file):
        - No shared lock. Every download used to hold the client's one lock, so a single slow
          file froze every other writer behind it. The S3 client is safe to share.
        - Many connections for a large file. The store can fall to ~15 KB/s on one connection
          (measured), which is 15 minutes for 13 MB; it serves each connection at that speed,
          so 24 at once take under a minute.
        - Fetched once, then reused. Several writers open the same company document, often more
          than once each; they now share one copy for two hours. The copy is tied to the
          object's ETag and size, so a replaced file is fetched again.
        """
        try:
            shutil.copyfile(self._fetched(object_key), local_path)
            return True
        except ClientError as e:
            print(f"Error downloading {object_key}: {e}")
            raise

    def _fetched(self, object_key: str) -> str:
        """Path of this object's cached copy, downloading it if no current copy is held."""
        with self._lock:  # only to pick the per-object lock: never held during a transfer
            lock = self._key_locks.setdefault(object_key, threading.Lock())
            self._forget_old()
        with lock:  # two writers wanting the same file: one fetches, the other waits for it
            head = self.s3.head_object(Bucket=self.bucket, Key=object_key)
            mark = f"{object_key}|{head.get('ETag')}|{head.get('ContentLength')}"
            path = os.path.join(self._cache_dir, hashlib.sha1(mark.encode()).hexdigest())
            if not os.path.exists(path):
                part = f"{path}.{threading.get_ident()}.part"
                try:
                    self.s3.download_file(self.bucket, object_key, part, Config=_DOWNLOAD)
                    os.replace(part, path)
                finally:
                    if os.path.exists(part):
                        os.remove(part)
            return path

    def _forget_old(self) -> None:
        cutoff = time.time() - _KEEP_SECONDS
        try:
            for name in os.listdir(self._cache_dir):
                full = os.path.join(self._cache_dir, name)
                if not name.endswith(".part") and os.path.getmtime(full) < cutoff:
                    os.remove(full)
        except OSError:
            pass

    def delete_document(self, object_key: str) -> bool:
        """
        Delete a document from iDrive e2 storage (thread-safe).

        Args:
            object_key: S3 object key (e.g., "user_id/proposal_id/filename.pdf")

        Returns:
            True if deletion succeeded

        Raises:
            ClientError: If deletion fails
        """
        with self._lock:
            try:
                self.s3.delete_object(Bucket=self.bucket, Key=object_key)
                return True

            except ClientError as e:
                print(f"Error deleting {object_key} from iDrive e2: {e}")
                raise

    def delete_proposal_documents(self, user_id: str, proposal_id: str) -> int:
        """
        Delete all documents for a proposal (thread-safe).

        Args:
            user_id: User's MongoDB ObjectId (as string)
            proposal_id: Proposal's MongoDB ObjectId (as string)

        Returns:
            Number of documents deleted

        Raises:
            ClientError: If deletion fails
        """
        prefix = f"{user_id}/{proposal_id}/"

        with self._lock:
            try:
                # List all objects with this prefix
                response = self.s3.list_objects_v2(
                    Bucket=self.bucket,
                    Prefix=prefix
                )

                if 'Contents' not in response:
                    return 0  # No documents found

                # Delete all objects
                objects_to_delete = [{'Key': obj['Key']} for obj in response['Contents']]

                if objects_to_delete:
                    self.s3.delete_objects(
                        Bucket=self.bucket,
                        Delete={'Objects': objects_to_delete}
                    )

                return len(objects_to_delete)

            except ClientError as e:
                print(f"Error deleting documents for proposal {proposal_id}: {e}")
                raise


# Global singleton instance with thread-safe lazy initialization
_idrive_storage_client: Optional[IDriveStorage] = None
_client_lock = threading.RLock()


def get_idrive_storage() -> IDriveStorage:
    """
    Get or create iDrive storage client (singleton pattern).

    Returns:
        IDriveStorage instance
    """
    global _idrive_storage_client
    with _client_lock:
        if _idrive_storage_client is None:
            _idrive_storage_client = IDriveStorage()
        return _idrive_storage_client
