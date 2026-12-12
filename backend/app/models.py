"""Database models"""

from sqlalchemy import Column, String, Integer, Float, DateTime, Boolean, Text, JSON, ForeignKey
from sqlalchemy.orm import declarative_base
from datetime import datetime, timezone

Base = declarative_base()


def utc_now() -> datetime:
    """Keep the SQLite schema's naive UTC timestamps."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class FileMetadata(Base):
    """File metadata cache"""
    __tablename__ = "file_metadata"

    id = Column(Integer, primary_key=True, index=True)
    path = Column(String, unique=True, index=True)
    name = Column(String, index=True)
    size = Column(Integer)
    content_hash = Column(String, index=True)
    perceptual_hash = Column(String, index=True, nullable=True)
    is_image = Column(Boolean, default=False)

    # Image-specific metadata
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)
    format = Column(String, nullable=True)
    quality_score = Column(Float, nullable=True)

    # Dropbox metadata
    dropbox_id = Column(String, unique=True, index=True)
    modified = Column(DateTime)
    rev = Column(String)

    # Analysis metadata
    last_analyzed = Column(DateTime, default=utc_now)
    suggested_name = Column(String, nullable=True)
    tags = Column(JSON, nullable=True)

    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class DuplicateGroup(Base):
    """Duplicate file groups"""
    __tablename__ = "duplicate_groups"

    id = Column(Integer, primary_key=True, index=True)
    group_hash = Column(String, index=True)
    file_paths = Column(JSON)  # List of file paths in this group
    total_size = Column(Integer)
    file_count = Column(Integer)
    recommended_keep = Column(String, nullable=True)  # Path of recommended file to keep

    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class SimilarGroup(Base):
    """Similar image groups"""
    __tablename__ = "similar_groups"

    id = Column(Integer, primary_key=True, index=True)
    representative_hash = Column(String, index=True)
    file_paths = Column(JSON)  # List of similar image paths
    similarity_scores = Column(JSON)  # Similarity scores for each pair
    best_quality_path = Column(String, nullable=True)  # Path of highest quality image

    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class AnalysisJob(Base):
    """Analysis job tracking"""
    __tablename__ = "analysis_jobs"

    id = Column(Integer, primary_key=True, index=True)
    job_type = Column(String)  # 'full_scan', 'duplicates', 'similar', 'naming'
    status = Column(String, default='pending')  # 'pending', 'running', 'completed', 'failed'
    progress = Column(Float, default=0.0)
    total_files = Column(Integer, default=0)
    processed_files = Column(Integer, default=0)

    # Results summary
    duplicates_found = Column(Integer, default=0)
    similar_groups_found = Column(Integer, default=0)
    # Reuse the original column so existing SQLite databases still open.
    extra_copy_bytes = Column("space_can_save", Integer, default=0)

    error_message = Column(Text, nullable=True)

    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)


class ScanSeen(Base):
    """Paths observed in one scan, stored on disk instead of in process memory."""
    __tablename__ = "scan_seen"

    job_id = Column(Integer, ForeignKey("analysis_jobs.id"), primary_key=True)
    path = Column(String, primary_key=True)


class RecoveryRecord(Base):
    """A file moved out of the active set and eligible for restoration."""
    __tablename__ = "recovery_records"

    id = Column(Integer, primary_key=True)
    backend = Column(String, nullable=False)
    original_path = Column(String, nullable=False)
    recovery_path = Column(String, nullable=True)
    revision = Column(String, nullable=True)
    content_hash = Column(String, nullable=True)
    size = Column(Integer, nullable=True)
    status = Column(String, nullable=False, default="pending")
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    restored_at = Column(DateTime, nullable=True)
