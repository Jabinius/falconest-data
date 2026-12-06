from scripts.verify_residual_crop_compatibility import compare


def test_compare_allows_only_identical_common_crop_hashes() -> None:
    old_plan = {"region_jobs": [{"job_id": "old", "block_id": "b", "role": "residual-formula"}]}
    new_plan = {"region_jobs": [{"job_id": "new", "block_id": "b", "role": "residual-formula"}]}
    old_crops = {"rendered_regions": [{"job_id": "old", "sha256": "abc"}]}
    new_crops = {"rendered_regions": [{"job_id": "new", "sha256": "abc"}]}

    report = compare(old_plan, old_crops, new_plan, new_crops)

    assert report["status"] == "COMPATIBLE"
    assert report["identical_crop_sha256"] == 1
    assert report["reuse_allowed_for_common_blocks"] is True
