# Benchmark data archive

Generated runs, holdout and validation corpora, reports, audit images and diagnostic outputs are kept in the external data archive, not in the source checkout. Restore them under their original project-relative paths with `recovery/restore-data.ps1` when needed. The archive manifest lists exact contents and excluded partial downloads.

The source tree retains benchmark code, schemas, policies and configuration. Keep new run outputs and downloaded corpora out of Git; `.gitignore` excludes the data directories.