"""Перевод документов с сохранением вёрстки: https://ai.<домен>/translate/ (nginx → doc-translate:8000).
Вход — та же сессия, что в LibreChat: cookie refreshToken, подпись JWT_REFRESH_SECRET. Свой пароль не нужен.
Файлы — только на ВМ, удаляются через сутки; скачать может только тот, кто загрузил. Текст — через шлюз маскирования.
/internal/* — для инструмента агента (mcp_server.py): не проксируется nginx, требует INTERNAL_KEY; файл берётся из загрузок
LibreChat этого пользователя (/uploads/<id пользователя>, только чтение)."""
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

import jwt
import pymupdf
from docx import Document
from docx.shared import RGBColor
from flask import Flask, abort, jsonify, request, send_file

from convert import is_scan, pdf_to_docx, to_docx, to_pdf
from docx_translate import translate_docx
from image_translate import translate_docx_images, translate_pdf_images
from llm import LANGS, make_translator
from pdf_translate import ocr_layer, translate_pdf

SECRET = os.getenv("JWT_REFRESH_SECRET", "")
JOBS_DIR = Path(os.getenv("JOBS_DIR", "/tmp/jobs"))
JOB_TTL = 24 * 3600
MAX_PARALLEL_JOBS = int(os.getenv("MAX_PARALLEL_JOBS", "2"))
ALLOWED = {".docx", ".pdf", ".doc", ".rtf", ".odt", ".xlsx"}
INTERNAL_KEY = os.getenv("INTERNAL_KEY", "")
UPLOADS = Path(os.getenv("LIBRECHAT_UPLOADS", "/uploads"))
UPLOAD_MAX_AGE = 24 * 3600                   # файл из чата ищем среди загруженных за последние сутки
ID_RE = re.compile(r"^[0-9a-f]{24}$")         # id пользователя LibreChat (ObjectId MongoDB)

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("doc-translate")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = int(os.getenv("MAX_MB", "50")) * 1024 * 1024
JOBS_DIR.mkdir(parents=True, exist_ok=True)
jobs: dict = {}
active_jobs = set()
state_lock = threading.RLock()

def _persist(job_id):
    with state_lock:
        path = JOBS_DIR / job_id / 'job.json'
        tmp = path.with_suffix('.tmp')
        with tmp.open('w', encoding='utf-8') as handle:
            json.dump(jobs[job_id], handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(path)

def _load_jobs():
    with state_lock:
        for path in JOBS_DIR.glob('*/job.json'):
            if not re.fullmatch(r'[0-9a-f]{32}', path.parent.name) or path.parent.name in jobs:
                continue
            try:
                job = json.loads(path.read_text(encoding='utf-8'))
                if time.time() - job['created'] > JOB_TTL:
                    shutil.rmtree(path.parent)
                    continue
                if job['status'] in ('queued','running'):
                    job.update(status='error', stage='прервано; можно возобновить')
                jobs[path.parent.name] = job
            except (ValueError, KeyError, OSError):
                log.warning('invalid persisted job metadata')

slots = threading.Semaphore(MAX_PARALLEL_JOBS)
PAGE = (Path(__file__).parent / "page.html").read_text(encoding="utf-8")


def current_user() -> str | None:
    token = request.cookies.get("refreshToken")
    if not token or not SECRET:
        return None
    try:
        return str(jwt.decode(token, SECRET, algorithms=["HS256"])["id"])
    except (jwt.PyJWTError, KeyError):
        return None


def require_user() -> str:
    user = current_user()
    if not user:
        abort(401)
    return user


def cleanup():
    _load_jobs()
    now = time.time()
    for job_id, job in list(jobs.items()):
        if now - job["created"] > JOB_TTL and job_id not in active_jobs:
            shutil.rmtree(JOBS_DIR / job_id, ignore_errors=True)
            jobs.pop(job_id, None)


WARNING_RU = "НЕПОЛНЫЙ / НЕОПРЕДЕЛЁННЫЙ ПЕРЕВОД — сверяйте с оригиналом; см. отчёт QA"
WARNING_PDF = "UNCERTAIN / INCOMPLETE TRANSLATION — CHECK AGAINST ORIGINAL; SEE QA REPORT"


def _mark_docx_warning(path: Path) -> None:
    """Put an unmistakable warning in every section header without discarding content."""
    from artifact_qa import docx_preflight
    docx_preflight(path)
    doc = Document(path)
    for section in doc.sections:
        for header in (section.header, section.first_page_header, section.even_page_header):
            paragraph = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
            if WARNING_RU in paragraph.text:
                continue
            run = paragraph.add_run((" | " if paragraph.text else "") + WARNING_RU)
            run.bold = True
            run.font.color.rgb = RGBColor(192, 0, 0)
    doc.save(path)


def _mark_pdf_warning(path: Path) -> None:
    """Add a diagnostic cover; never paint over original page content or annotations.

    Inserting a page preserves existing page objects, boxes and coordinate systems;
    PDF links/outlines retain their page-object destinations. Original page numbers
    printed on pages remain unchanged (viewer indices increase by one).
    """
    with pymupdf.open(path) as doc:
        if not len(doc):
            raise ValueError("empty PDF")
        page = doc.new_page(pno=0, width=595, height=842)
        box = pymupdf.Rect(36, 36, 559, 180)
        page.draw_rect(box, color=(0.75, 0, 0), fill=(1, 0.92, 0.92), width=0.8)
        text = (WARNING_PDF.replace("—", "-") + "\n\n"
                "DIAGNOSTIC COPY - HUMAN PIXEL AND CONTENT REVIEW REQUIRED.\n"
                "Original pages follow unchanged by this warning.\n"
                "Viewer page indices are offset by this one-page cover.")
        spare = page.insert_textbox(box + (12, 12, -12, -12), text, fontsize=12, fontname="hebo",
                                    color=(0.65, 0, 0), align=pymupdf.TEXT_ALIGN_CENTER)
        if spare < 0:
            raise ValueError("PDF warning does not fit")
        doc.save(path.with_suffix(".stamped.pdf"), garbage=3, deflate=True)
    path.with_suffix(".stamped.pdf").replace(path)


def _qa_report(source_text: str, translated_text: str, artifacts: dict[str, Path]) -> dict:
    """Numeric contract only; a PASS is not linguistic/visual approval."""
    from numeric_qa import compare_numeric
    report = compare_numeric(source_text, translated_text)
    report["missing_artifacts"] = [name for name, path in artifacts.items() if not path.is_file()]
    if report["missing_artifacts"]:
        report["status"] = "FAIL"
    return report


def _write_qa_report(workdir: Path, report: dict) -> Path:
    report_path = workdir / "translation-qa-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return report_path


def _warning_artifacts(src: Path, docx_in: Path | None, out_docx: Path, out_pdf: Path) -> dict[str, Path]:
    """Keep a usable translated artifact when present, otherwise a visibly marked original."""
    artifacts: dict[str, Path] = {}
    docx_source = out_docx if out_docx.is_file() else (src if src.suffix.lower() == ".docx" else docx_in)
    if docx_source and docx_source.is_file():
        marked = out_docx.with_name(out_docx.stem + ".uncertain.docx")
        if docx_source != marked:
            shutil.copyfile(docx_source, marked)
        try:
            _mark_docx_warning(marked)
            artifacts["docx"] = marked
        except Exception:
            log.warning("could not mark DOCX fallback", exc_info=True)
    pdf_source = out_pdf if out_pdf.is_file() else (src if src.suffix.lower() == ".pdf" else None)
    if pdf_source and pdf_source.is_file():
        marked = out_pdf.with_name(out_pdf.stem + ".uncertain.pdf")
        if pdf_source != marked:
            shutil.copyfile(pdf_source, marked)
        try:
            _mark_pdf_warning(marked)
            artifacts["pdf"] = marked
        except Exception:
            log.warning("could not stamp PDF fallback", exc_info=True)
    return artifacts


def _check_source_size(src):
    if src.stat().st_size > app.config['MAX_CONTENT_LENGTH']:
        abort(413)


def run_job(job_id: str, src: Path, target: str):
    import hashlib
    import fcntl
    from artifact_qa import docx_package_qa, pdf_artifact_qa, source_coverage_qa, docx_preflight
    from validation import validate_text
    job, workdir = jobs[job_id], JOBS_DIR / job_id
    lock = None
    try:
        with state_lock:
            try:
                lock = (workdir / '.run.lock').open('a')
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                job.update(status='error', stage='задание занято; повторите возобновление')
                _persist(job_id)
                return
        with slots:
            job.update(status='running', files={})
            _persist(job_id)
            docx_in = None
            out_docx, out_pdf = workdir / f'{src.stem}.{target}.docx', workdir / f'{src.stem}.{target}.pdf'
            report = {'status':'FAIL','visual_review':'pending','units':[]}
            try:
                _check_source_size(src)
                source_hash = hashlib.sha256(src.read_bytes()).hexdigest()
                if job.get('source_hash', source_hash) != source_hash:
                    raise ValueError('source hash mismatch; cannot resume')
                job['source_hash'] = source_hash
                def progress(done, total):
                    job.update(stage='перевод', done=done, total=total)
                    _persist(job_id)
                translator = make_translator(target, ledger_path=workdir/'ledger.sqlite3', source_hash=source_hash)
                image_notes = []
                package = None
                if src.suffix.lower() == '.xlsx':
                    from xlsx_translate import translate_xlsx
                    out_xlsx = workdir / f'{src.stem}.{target}.xlsx'
                    def xlsx_translator(units, callback):
                        # C02 stores shared-string cell provenance in notes. Bind
                        # it before checkpoint lookup, not only when building QA.
                        for unit in units:
                            locations = [n for n in unit.notes if re.fullmatch(r'xl/worksheets/[^!]+![A-Z]+[1-9][0-9]*', n)]
                            unit.coordinate = '|'.join(locations)
                        translator(units, callback)
                    segments = translate_xlsx(str(src), str(out_xlsx), xlsx_translator, progress)
                    artifacts = {'xlsx':out_xlsx}
                elif src.suffix.lower() == '.pdf' and not is_scan(src):
                    layered = ocr_layer(str(src))
                    segments = translate_pdf(str(src), str(out_pdf), translator, target, progress, scan=layered)
                    image_notes = translate_pdf_images(str(out_pdf), target, translator)
                    pdf_to_docx(out_pdf, out_docx)
                    artifacts = {'docx':out_docx,'pdf':out_pdf}
                    job['notes'].append('DOCX собран из PDF: вёрстка требует проверки')
                else:
                    docx_in, how = to_docx(src, workdir)
                    if how: job['notes'].append(how)
                    segments = translate_docx(str(docx_in), str(out_docx), translator, progress)
                    # Only the image translation stage may mutate raster parts.
                    from zipfile import ZipFile
                    docx_preflight(out_docx)
                    with ZipFile(out_docx) as z:
                        before = {n:z.read(n) for n in z.namelist() if n.startswith('word/media/')}
                    image_notes = translate_docx_images(str(out_docx), target, translator)
                    docx_preflight(out_docx)
                    with ZipFile(out_docx) as z:
                        allowed = [n for n,b in before.items() if n in z.namelist() and z.read(n) != b]
                    package = docx_package_qa(docx_in, out_docx, allowed_images=allowed)
                    out_pdf = to_pdf(out_docx, workdir)
                    artifacts = {'docx':out_docx,'pdf':out_pdf}
                job['notes'].extend(image_notes)
                units = []
                for s in segments:
                    try:
                        validate_text(s.source, s.result)
                        state = 'verified_structure'
                    except ValueError:
                        state = 'invalid'
                    failures = list(s.notes)
                    if src.suffix.lower() == '.xlsx':
                        failures = [n for n in failures if not re.fullmatch(r'xl/worksheets/[^!]+![A-Z]+[1-9][0-9]*', n)
                                    and n != 'Layout settings preserved; visual/print fit check required.']
                    units.append({'id':s.id,'coordinate':getattr(s,'coordinate',''),'status':state,'notes':s.notes,
                                  'failure_diagnostics':failures})
                report = _qa_report('\n'.join(s.source for s in segments), '\n'.join(s.result or '' for s in segments), artifacts)
                report.update(units=units, image_diagnostics=image_notes, visual_review='pending',
                              semantic_review='not_performed', render_checklist=['Compare every page/sheet against original; verify text, images, clipping, numbers and terminology'])
                if src.suffix.lower() == '.xlsx':
                    from xlsx_translate import xlsx_metadata
                    report['xlsx'] = xlsx_metadata(segments)
                    report['source_coverage'] = {
                        'status': 'NOT_PERFORMED', 'independent': False,
                        'method': 'translator-derived XLSX inventory; not independent source coverage',
                    }
                else:
                    report['source_coverage'] = source_coverage_qa(docx_in or src, segments)
                if package: report['ooxml'] = package
                if 'pdf' in artifacts:
                    report['pdf'] = pdf_artifact_qa(src if src.suffix.lower()=='.pdf' else None, out_pdf, [s.result or '' for s in segments])
                incomplete = (report['source_coverage']['status']=='FAIL' or not segments or any(u['status']=='invalid' or u['failure_diagnostics'] for u in units) or image_notes
                              or (package and package['status']=='FAIL') or report.get('pdf',{}).get('status')=='FAIL')
                if incomplete or report['status']=='FAIL':
                    report.update(status='FAIL',failure_type='artifact_incomplete')
                else:
                    report['status']='REVIEW_REQUIRED'
                # Optional static cell listing is not evidence of canonical print fit.
                if 'xlsx' in artifacts and report['status'] != 'FAIL' and job.get('print_review') is True:
                    review_pdf = out_xlsx.with_suffix('.printable-cell-review.pdf')
                    review_warning = ('Печатная проверочная копия включает скрытые данные; '
                                      'это не исходная вёрстка листов и не проверка печати XLSX.')
                    try:
                        from xlsx_review_pdf import generate_xlsx_review_pdf
                        review = generate_xlsx_review_pdf(out_xlsx, review_pdf)
                        if not review_pdf.is_file():
                            raise FileNotFoundError('review output missing')
                        report['print_review'] = dict(review, status='GENERATED_REQUIRES_REVIEW',
                                                      canonical_print_fit_verified=False)
                        artifacts['review_pdf'] = review_pdf
                        job['notes'].append(review_warning)
                    except Exception as exc:
                        # Never discard canonical output or expose exception text.
                        artifacts.pop('review_pdf', None)
                        try:
                            review_pdf.unlink(missing_ok=True)
                        except OSError:
                            pass  # Not in files: even an undeletable partial is not downloadable.
                        report['print_review'] = {'status':'UNAVAILABLE', 'error_class':type(exc).__name__,
                                                  'canonical_print_fit_verified':False}
                        job['notes'].append('Печатная проверочная копия недоступна; XLSX сохранён. ' + review_warning)
                report_path = _write_qa_report(workdir, report)
                # Passing structural checks is not semantic/visual approval. Keep valid
                # artifacts clean; only failed output is labelled diagnostic/uncertain.
                failed = report['status'] == 'FAIL'
                safe = ({} if 'xlsx' in artifacts else _warning_artifacts(src, docx_in, out_docx, out_pdf)) if failed else artifacts
                safe['qa_report'] = report_path
                job['notes'].append('Требуется ручная проверка; автоматическая QA не подтверждает полноту/качество перевода')
                job.update(status='error' if failed else 'done_with_warnings', stage='ошибка QA; диагностика' if failed else 'требуется проверка', files={k:p.name for k,p in safe.items()})
                if failed:
                    job['error'] = 'Проверка структуры/полноты не пройдена; доступны только диагностические файлы.'
            except Exception as exc:
                report.update(status='FAIL',failure_type='translation_error',error_class=type(exc).__name__)
                report_path = _write_qa_report(workdir, report)
                safe = _warning_artifacts(src, docx_in, out_docx, out_pdf)
                safe['qa_report'] = report_path
                job.update(status='error',stage='ошибка; доступна диагностика',files={k:p.name for k,p in safe.items()},
                           error='Перевод не завершён; можно возобновить с проверенных сегментов.')
                log.warning('job %s failed: %s',job_id,type(exc).__name__)
            finally:
                _persist(job_id)
    
    finally:
        with state_lock:
            try:
                if lock is not None:
                    lock.close()
            finally:
                active_jobs.discard(job_id)


@app.get("/translate/health")
def health():
    return "doc-translate is up"


@app.get("/translate/")
def page():
    return PAGE


@app.get("/translate/api/me")
def me():
    return jsonify(authenticated=current_user() is not None, languages=LANGS)


def start_job(user: str, name: str, target: str, save, *, print_review: bool = False) -> str:
    """Создать задание: save(path) кладёт исходный файл в каталог задания."""
    cleanup()
    job_id = uuid.uuid4().hex
    workdir = JOBS_DIR / job_id
    workdir.mkdir()
    src = workdir / f"{(Path(name).stem[:80] or 'document')}{Path(name).suffix.lower()}"
    save(src)
    _check_source_size(src)
    jobs[job_id] = {"user": user, "created": time.time(), "status": "queued", "stage": "в очереди",
                    "done": 0, "total": 0, "notes": [], "files": {}, "name": name, "target": target, "source":src.name,
                    "source_hash": __import__("hashlib").sha256(src.read_bytes()).hexdigest(), "print_review": print_review}
    _persist(job_id)
    active_jobs.add(job_id)
    threading.Thread(target=run_job, args=(job_id, src, target), daemon=True).start()
    return job_id


@app.post("/translate/api/jobs")
def create_job():
    user = require_user()
    f = request.files.get("file")
    target = request.form.get("target", "en")
    if f is None or not f.filename or target not in LANGS:
        abort(400)
    if Path(f.filename).suffix.lower() not in ALLOWED:
        return jsonify(error="Поддерживаются DOCX, PDF, DOC, RTF, ODT, XLSX"), 400
    print_review = request.form.get('print_review', 'false')
    if print_review not in ('true', 'false') or (print_review == 'true' and Path(f.filename).suffix.lower() != '.xlsx'):
        return jsonify(error='print_review: true/false; печатная проверочная копия доступна только для XLSX'), 400
    return jsonify(id=start_job(user, f.filename, target, f.save, print_review=print_review == 'true'))


@app.get("/translate/api/jobs")
def list_jobs():
    user = require_user()
    cleanup()
    mine = sorted(((k, j) for k, j in jobs.items() if j["user"] == user), key=lambda kv: -kv[1]["created"])
    return jsonify([{"id": k, "name": j["name"], "status": j["status"]} for k, j in mine[:20]])


# --- для инструмента агента (mcp_server.py) ---------------------------------------------------------

def _internal(user: str) -> None:
    if not INTERNAL_KEY or request.headers.get("X-Internal-Key") != INTERNAL_KEY or not ID_RE.match(user or ""):
        abort(403)


def _norm(name: str) -> str:
    """Имя без учёта регистра, пробелов и знаков — LibreChat «чистит» имя файла при сохранении."""
    return re.sub(r"[\W_]+", "", Path(name).stem.lower())


def find_upload(user: str, filename: str) -> Path | None:
    """Resolve one normalized exact name+extension; reject missing/ambiguous matches."""
    folder = UPLOADS / user
    if not folder.is_dir():
        return None
    now = time.time()
    docs = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED
            and now - p.stat().st_mtime < UPLOAD_MAX_AGE]
    docs.sort(key=lambda p: -p.stat().st_mtime)
    want = _norm(filename) if filename else ""
    named = [p for p in docs if want and want == _norm(p.name.split("__", 1)[-1])
             and p.suffix.lower() == Path(filename).suffix.lower()]
    return named[0] if len(named) == 1 else None


@app.post("/internal/jobs")
def internal_create():
    body = request.get_json(force=True) or {}
    user, target = body.get("user", ""), body.get("target", "ru")
    _internal(user)
    print_review = body.get('print_review', False)
    if type(print_review) is not bool:
        return jsonify(error='print_review должен быть JSON boolean'), 400
    if target not in LANGS:
        return jsonify(error=f"язык: {', '.join(LANGS)}"), 400
    src = find_upload(user, body.get("filename", ""))
    if src is None:
        return jsonify(error="Не нашёл прикреплённый документ (DOCX, PDF, DOC, RTF, ODT, XLSX) за последние сутки"), 404
    if print_review and src.suffix.lower() != '.xlsx':
        return jsonify(error='Печатная проверочная копия доступна только для XLSX'), 400
    _check_source_size(src)
    name = src.name.split("__", 1)[-1]
    job_id = start_job(user, name, target, lambda dst: shutil.copyfile(src, dst), print_review=print_review)
    return jsonify(id=job_id, name=name)


@app.get("/internal/jobs/<job_id>")
def internal_status(job_id):
    user = request.args.get("user", "")
    _internal(user)
    job = _job(job_id, user)
    return jsonify({k: job[k] for k in ("status", "stage", "done", "total", "notes", "files", "name")}
                   | ({"error": job["error"]} if "error" in job else {}))


def _job(job_id: str, user: str) -> dict:
    cleanup()
    job = jobs.get(job_id)
    if not job or job["user"] != user:
        abort(404)
    return job


@app.get("/translate/api/jobs/<job_id>")
def job_status(job_id):
    job = _job(job_id, require_user())
    return jsonify({k: job[k] for k in ("status", "stage", "done", "total", "notes", "files", "name", "target")}
                   | ({"error": job["error"]} if "error" in job else {}))


@app.get("/translate/api/jobs/<job_id>/<fmt>")
def download(job_id, fmt):
    job = _job(job_id, require_user())
    name = job["files"].get(fmt)
    if not name:
        abort(404)
    return send_file(JOBS_DIR / job_id / name, as_attachment=True, download_name=name)


def _resume(job_id, user):
    with state_lock:
        job = _job(job_id, user)
        if job_id in active_jobs:
            return jsonify(id=job_id, status=job['status']), 409
        src = JOBS_DIR / job_id / Path(job.get('source', '')).name
        if not src.is_file():
            abort(409)
        import hashlib
        _check_source_size(src)
        if hashlib.sha256(src.read_bytes()).hexdigest() != job.get('source_hash'):
            abort(409)
        job.update(status='queued',stage='возобновление',notes=[],files={})
        job.pop('error', None)
        _persist(job_id)
        active_jobs.add(job_id)
        threading.Thread(target=run_job,args=(job_id,src,job['target']),daemon=True).start()
        return jsonify(id=job_id,status=job['status'])

@app.post('/translate/api/jobs/<job_id>/resume')
def resume_job(job_id):
    return _resume(job_id, require_user())

@app.post('/internal/jobs/<job_id>/resume')
def internal_resume(job_id):
    user = (request.get_json(silent=True) or {}).get('user','')
    _internal(user)
    return _resume(job_id,user)
