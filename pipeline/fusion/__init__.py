"""Auditable document-candidate fusion."""

from pipeline.fusion.document import fuse_documents
from pipeline.fusion.human_gold import apply_human_gold_writeback
from pipeline.fusion.image_candidates import attach_image_candidate_bundle
from pipeline.fusion.image_caption_candidates import (
    attach_nearby_caption_candidates,
    build_nearby_caption_bundle,
)

__all__ = [
    "apply_human_gold_writeback",
    "attach_image_candidate_bundle",
    "attach_nearby_caption_candidates",
    "build_nearby_caption_bundle",
    "fuse_documents",
]
