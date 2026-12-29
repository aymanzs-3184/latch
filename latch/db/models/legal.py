"""Partition `legal`: the temporal corpus of the Act. Owner: legal (bundle B).

**Versions are keyed by label, not by number.** The Victorian legislation site numbers the
Act's versions 010-114 with 17 numbers missing and one lettered version, `079A`, so a
version number is an identifier rather than a counter and does not fit an integer key:
`079` and `079A` are different consolidations four months apart. `version_label` is the
site's own string and is part of every primary key; `version_no` is kept alongside it as
the numeric part, for ordering and for `Citation.act_version`, which the frozen contract
types as `int`. See `latch/legal/versions.py` and `docs/DATA.md`.
"""

from datetime import date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, Computed, Identity, Index, text
from sqlalchemy.dialects.postgresql import TSVECTOR, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from latch.db.base import Base, partition


class ActVersion(Base):
    __tablename__ = "act_versions"
    __table_args__ = partition("legal")
    act_id: Mapped[str] = mapped_column(primary_key=True)
    version_label: Mapped[str] = mapped_column(primary_key=True)  # "098", "079A"
    version_no: Mapped[int]  # numeric part, for ordering and citations
    effective_from: Mapped[date]
    effective_to: Mapped[date | None]  # exclusive
    source_url: Mapped[str]
    document_url: Mapped[str]
    retrieved_at: Mapped[datetime]
    sha256: Mapped[str]  # of the downloaded DOCX or PDF


class ActSection(Base):
    __tablename__ = "act_sections"
    __table_args__ = partition("legal")
    act_id: Mapped[str] = mapped_column(primary_key=True)
    version_label: Mapped[str] = mapped_column(primary_key=True)
    section_id: Mapped[str] = mapped_column(primary_key=True)
    heading: Mapped[str]
    body: Mapped[str]
    text_sha: Mapped[str]  # sha256 of NORMALISED heading+body


class SectionInterval(Base):  # DERIVED by latch.legal.diff — never hand-written
    __tablename__ = "section_intervals"
    __table_args__ = partition(
        "legal",
        Index("ix_section_intervals_lookup", "act_id", "section_id", "valid_from"),
        ExcludeConstraint(
            ("act_id", "="),
            ("section_id", "="),
            (text("daterange(valid_from, valid_to, '[)')"), "&&"),
            name="no_overlap",
            using="gist",
        ),  # needs btree_gist extension
    )
    act_id: Mapped[str] = mapped_column(primary_key=True)
    section_id: Mapped[str] = mapped_column(primary_key=True)
    valid_from: Mapped[date] = mapped_column(primary_key=True)
    valid_to: Mapped[date | None]  # exclusive; NULL = current
    text_sha: Mapped[str]
    first_ver: Mapped[str]  # version LABEL where this wording first appeared
    last_ver: Mapped[str]  # version LABEL where it was last seen


class LegalChunk(Base):  # DERIVED by latch.retrieval.index from section_intervals
    """A searchable piece of one section over one interval (retrieval.md "Table").

    Versioned exactly like `section_intervals`: `valid_from` inclusive, `valid_to` exclusive
    (NULL = in force). `text_sha` is the section's, so a hit joins back to `act_sections`.
    """

    __tablename__ = "legal_chunks"
    __table_args__ = partition(
        "legal",
        Index("ix_legal_chunks_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_legal_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_legal_chunks_validity", "valid_from", "valid_to"),
        Index(
            "ix_legal_chunks_identity",
            "act_id",
            "section_id",
            "valid_from",
            "chunk_ix",
            unique=True,
        ),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    act_id: Mapped[str]
    section_id: Mapped[str]
    text_sha: Mapped[str]
    valid_from: Mapped[date]
    valid_to: Mapped[date | None]  # copied from the interval; exclusive
    chunk_ix: Mapped[int]
    heading: Mapped[str]
    body: Mapped[str]
    content_sha: Mapped[str]  # sha256 of the embedded text (heading, newline, body)
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english', heading), 'A') || to_tsvector('english', body)",
            persisted=True,
        ),
        nullable=True,  # generated; matches legal_0003
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(384))
