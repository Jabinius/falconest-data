from pipeline.cli import build_parser


def test_convert_exposes_explicit_review_only_image_candidate_bundle_option() -> None:
    parser = build_parser()
    args = parser.parse_args(
        [
            "convert",
            "--framework",
            "paddleocr-vl",
            "--input",
            "source.pdf",
            "--image-candidate-bundle",
            "candidates.json",
        ]
    )

    assert str(args.image_candidate_bundle) == "candidates.json"


def test_convert_exposes_nearby_caption_candidate_probe_option() -> None:
    parser = build_parser()
    args = parser.parse_args(
        [
            "convert",
            "--framework",
            "paddleocr-vl",
            "--input",
            "source.pdf",
            "--nearby-image-caption-candidates",
        ]
    )

    assert args.nearby_image_caption_candidates is True
