-- Publish the locally supported stable profiles for protocol 3.0.1.
-- This migration is idempotent and does not promote candidate registry entries.

INSERT INTO execution_profiles (
  profile_id, revision, display_name, description, framework, framework_version,
  mode, output_protocol_version, status, enabled, recommended, offline,
  quality_tier, speed_tier, input_types, output_types, features,
  hardware_requirements, limits_json, options_schema, default_options
) VALUES
('mineru-3.4.4-hybrid-high', 1, 'MinerU 3.4.4 · hybrid-high', 'Offline mixed PDF parser', 'mineru', '3.4.4', 'hybrid-high', '3.0.1', 'stable', 1, 1, 1, 'highest', 'slow', JSON_ARRAY('pdf','png','jpg','jpeg'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('ocr','formula','table','image-analysis','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT()),
('mineru-3.4.4-vlm-engine', 1, 'MinerU 3.4.4 · vlm-engine', 'Offline mixed PDF parser', 'mineru', '3.4.4', 'vlm-engine', '3.0.1', 'stable', 1, 0, 1, 'highest', 'slow', JSON_ARRAY('pdf','png','jpg','jpeg'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('ocr','formula','table','image-analysis','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT()),
('mineru-3.4.4-pipeline-ocr', 1, 'MinerU 3.4.4 · pipeline-ocr', 'Offline OCR-first PDF parser', 'mineru', '3.4.4', 'pipeline-ocr', '3.0.1', 'stable', 1, 0, 1, 'standard', 'balanced', JSON_ARRAY('pdf','png','jpg','jpeg'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('ocr','formula','table','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT()),
('docling-2.114.0-standard-accurate', 1, 'Docling 2.114.0 · standard-accurate', 'Offline structured document parser', 'docling', '2.114.0', 'standard-accurate', '3.0.1', 'stable', 1, 1, 1, 'highest', 'slow', JSON_ARRAY('pdf','png','jpg','jpeg','tiff'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('formula','table','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT()),
('docling-2.114.0-standard-fast', 1, 'Docling 2.114.0 · standard-fast', 'Offline structured document parser', 'docling', '2.114.0', 'standard-fast', '3.0.1', 'stable', 1, 0, 1, 'standard', 'fast', JSON_ARRAY('pdf','png','jpg','jpeg','tiff'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('formula','table','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT()),
('docling-2.114.0-standard-accurate-cpu', 1, 'Docling 2.114.0 · standard-accurate-cpu', 'Offline CPU structured document parser', 'docling', '2.114.0', 'standard-accurate-cpu', '3.0.1', 'stable', 1, 0, 1, 'standard', 'balanced', JSON_ARRAY('pdf','png','jpg','jpeg','tiff'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('formula','table','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT()),
('docling-2.114.0-standard-fast-cpu', 1, 'Docling 2.114.0 · standard-fast-cpu', 'Offline CPU structured document parser', 'docling', '2.114.0', 'standard-fast-cpu', '3.0.1', 'stable', 1, 0, 1, 'standard', 'fast', JSON_ARRAY('pdf','png','jpg','jpeg','tiff'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('formula','table','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT()),
('docling-2.114.0-standard-accurate-cuda', 1, 'Docling 2.114.0 · standard-accurate-cuda', 'Offline CUDA structured document parser', 'docling', '2.114.0', 'standard-accurate-cuda', '3.0.1', 'stable', 1, 0, 1, 'standard', 'slow', JSON_ARRAY('pdf','png','jpg','jpeg','tiff'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('formula','table','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT()),
('docling-2.114.0-standard-fast-cuda', 1, 'Docling 2.114.0 · standard-fast-cuda', 'Offline CUDA structured document parser', 'docling', '2.114.0', 'standard-fast-cuda', '3.0.1', 'stable', 1, 0, 1, 'standard', 'fast', JSON_ARRAY('pdf','png','jpg','jpeg','tiff'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('formula','table','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT()),
('paddleocr-vl-3.4.0-paddle-vl', 1, 'PaddleOCR-VL 3.4.0 · paddle-vl', 'Offline visual OCR/VLM parser', 'paddleocr-vl', '3.4.0', 'paddle-vl', '3.0.1', 'stable', 1, 1, 1, 'standard', 'balanced', JSON_ARRAY('pdf','png','jpg','jpeg'), JSON_ARRAY('document-json','markdown','html','raw'), JSON_ARRAY('ocr','formula','table','image-analysis','layout'), JSON_OBJECT(), JSON_OBJECT(), JSON_OBJECT('type','object','additionalProperties',false,'properties',JSON_OBJECT()), JSON_OBJECT())
ON DUPLICATE KEY UPDATE
  display_name=VALUES(display_name),
  description=VALUES(description),
  output_protocol_version=VALUES(output_protocol_version),
  status=VALUES(status),
  enabled=VALUES(enabled),
  recommended=VALUES(recommended),
  offline=VALUES(offline),
  quality_tier=VALUES(quality_tier),
  speed_tier=VALUES(speed_tier),
  input_types=VALUES(input_types),
  output_types=VALUES(output_types),
  features=VALUES(features),
  hardware_requirements=VALUES(hardware_requirements),
  limits_json=VALUES(limits_json),
  options_schema=VALUES(options_schema),
  default_options=VALUES(default_options);
