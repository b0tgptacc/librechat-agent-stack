from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def test_translation_workflow_has_explicit_safety_contract():
    skill = (ROOT / 'agents/skills/document-tools/SKILL.md').read_text()
    for term in ['text-only', 'ledger', 'XLSX', 'не пересчитывать', 'source hash', 'визуальн', 'QA']:
        assert term in skill, term
    assert 'Число страниц совпадает с оригиналом' not in skill
    assert 'head -60' not in skill
    assert 'фото (PNG, JPG, TIFF)' not in skill

def test_shared_skill_uses_available_channel_without_layout_guarantees():
    skill = (ROOT / 'librechat/skill/translate-business/SKILL.md').read_text()
    for term in ['translate-document', 'translate_document', 'XLSX', 'не пересчитывать', 'ledger']:
        assert term in skill, term
    assert 'Он переведёт документ с исходной вёрсткой' not in skill

def test_upstream_attributions_and_licenses_are_retained():
    notice = (ROOT / 'docs/translation-upstreams/NOTICE.md').read_text()
    for term in ['Anthropic', 'OpenAI', 'Rook', 'Apache-2.0', 'MIT', 'Modified']:
        assert term in notice, term
    for name in ['anthropic-docx-LICENSE.txt','anthropic-xlsx-LICENSE.txt','openai-pdf-LICENSE.txt','rook-LICENSE-MIT']:
        assert (ROOT / 'docs/translation-upstreams' / name).stat().st_size > 900


def test_durable_jobs_mount_and_git_exclusion():
    compose = (ROOT / 'docker-compose.yml').read_text()
    assert './doc-translate-data:/tmp/jobs' in compose
    assert 'doc-translate-data/' in (ROOT / '.gitignore').read_text()


def test_new_modules_are_in_image_build():
    dockerfile = (ROOT / 'doc-translate/Dockerfile').read_text()
    for module in ['ledger.py', 'validation.py', 'artifact_qa.py', 'xlsx_translate.py']:
        assert module in dockerfile
