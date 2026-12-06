from scripts.run_resource_profiled_pdf_conversion import _parse_nvidia_csv


def test_parse_nvidia_csv_ignores_malformed_rows() -> None:
    result = _parse_nvidia_csv(
        "NVIDIA RTX, 24564, 8123, 47, 61\n"
        "malformed\n"
        "Other GPU, 8192, unknown, 0, 40\n"
    )

    assert result == [
        {
            "index": 0,
            "name": "NVIDIA RTX",
            "memory_total_mib": 24564,
            "memory_used_mib": 8123,
            "gpu_utilization_percent": 47,
            "temperature_c": 61,
        }
    ]
