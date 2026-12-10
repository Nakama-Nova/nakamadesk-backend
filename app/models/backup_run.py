from sqlalchemy import BigInteger, Column, DateTime, Integer, String

from app.db.base import Base


class BackupRun(Base):
    """
    One copy to Google Drive. The server's backup script writes these rows itself
    (deploy/aws/drive-backup.sh); the API only adds `requested` when the owner asks.
    status: requested, running, ok, failed, shrunk (much smaller: latest not replaced).
    """

    __tablename__ = "backup_runs"

    id = Column(Integer, primary_key=True)
    status = Column(String(10), nullable=False)
    requested_at = Column(DateTime(timezone=True))
    requested_by = Column(String(80))
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))
    db_bytes = Column(BigInteger)
    files_count = Column(Integer)
